"""OAuth 2.1 authorization server for one authorised user.

Implements the MCP SDK's provider interface: dynamic client registration,
authorization code with PKCE (checked by the SDK), refresh-token rotation.
The single user proves who they are with a password on the /login page.

State lives in ``auth.json`` in the archive-set directory (mode 0600): the
password as an scrypt hash, registered clients, and SHA-256 hashes of issued
tokens. No token or password is stored or logged in clear.
"""
import hashlib
import hmac
import html
import json
import os
import secrets
import threading
import time

from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams,
                                      RefreshToken, RegistrationError, TokenError,
                                      construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

SCOPE = "mail.read"
ACCESS_TTL = 3600
REFRESH_TTL = 60 * 86400
CODE_TTL = 300
PENDING_TTL = 600
MAX_CLIENTS = 100
LOCK_FAILS, LOCK_WINDOW = 5, 900
DEFAULT_REDIRECT_PREFIXES = ("https://claude.ai/", "https://claude.com/",
                             "http://localhost:", "http://localhost/",
                             "http://127.0.0.1:", "http://127.0.0.1/")


def _h(token):
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=128 << 20, dklen=32)
    return dict(alg="scrypt", n=2 ** 15, r=8, p=1, salt=salt.hex(), hash=dk.hex())


def check_password(password, rec):
    if not rec or rec.get("alg") != "scrypt":
        return False
    dk = hashlib.scrypt(password.encode(), salt=bytes.fromhex(rec["salt"]), n=rec["n"], r=rec["r"],
                        p=rec["p"], maxmem=128 << 20, dklen=32)
    return hmac.compare_digest(dk.hex(), rec["hash"])


class Store:
    """auth.json, rewritten atomically with owner-only permissions."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.d = dict(password=None, clients={}, access={}, refresh={})
        if os.path.exists(path):
            with open(path, encoding="utf-8") as fh:
                self.d.update(json.load(fh))

    def save(self):
        with self.lock:
            tmp = self.path + ".tmp"
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self.d, fh)
            os.replace(tmp, self.path)

    def set_password(self, password):
        with self.lock:
            self.d["password"] = hash_password(password)
            self.d["access"], self.d["refresh"] = {}, {}     # sign everything out
            self.save()


class SingleUserProvider:
    def __init__(self, store, issuer, redirect_prefixes=DEFAULT_REDIRECT_PREFIXES, log=None):
        self.store = store
        self.issuer = issuer.rstrip("/")
        self.prefixes = tuple(redirect_prefixes)
        self.pending = {}       # rid -> (client_id, client_name, AuthorizationParams, expires)
        self.codes = {}         # code -> AuthorizationCode
        self.fails = []         # times of recent failed logins
        self.log = log or (lambda *a: None)

    # ---- clients ----
    async def get_client(self, client_id):
        c = self.store.d["clients"].get(client_id)
        return OAuthClientInformationFull.model_validate(c) if c else None

    async def register_client(self, client_info):
        uris = [str(u) for u in (client_info.redirect_uris or [])]
        if not uris or not all(u.startswith(self.prefixes) for u in uris):
            raise RegistrationError("invalid_redirect_uri", "redirect URI not allowed by this server")
        with self.store.lock:
            clients = self.store.d["clients"]
            if len(clients) >= MAX_CLIENTS:
                live = {v["client_id"] for v in self.store.d["refresh"].values()}
                for cid in sorted(clients, key=lambda c: clients[c].get("client_id_issued_at") or 0):
                    if cid not in live:
                        del clients[cid]
                        break
                else:
                    raise RegistrationError("invalid_client_metadata", "too many registered clients")
            clients[client_info.client_id] = client_info.model_dump(mode="json", exclude_none=True)
            self.store.save()
        self.log("oauth: client registered")

    # ---- authorization ----
    def _sweep(self):
        now = time.time()
        for d, idx in ((self.pending, 3),):
            for k in [k for k, v in d.items() if v[idx] < now]:
                del d[k]
        for k in [k for k, v in self.codes.items() if v.expires_at < now]:
            del self.codes[k]

    async def authorize(self, client, params: AuthorizationParams):
        self._sweep()
        rid = secrets.token_urlsafe(24)
        self.pending[rid] = (client.client_id, client.client_name or "an MCP client", params,
                             time.time() + PENDING_TTL)
        return "%s/login?rid=%s" % (self.issuer, rid)

    def _locked(self):
        now = time.time()
        self.fails = [t for t in self.fails if now - t < LOCK_WINDOW]
        return len(self.fails) >= LOCK_FAILS

    def _page(self, rid, client_name, redirect_host, error=None, status=200):
        body = """<!doctype html><html><head><meta charset="utf-8"><title>Mail archive sign-in</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{font:16px system-ui,sans-serif;max-width:26em;margin:4em auto;padding:0 1em}
input,button{font:inherit;padding:.5em;width:100%%;box-sizing:border-box;margin:.4em 0}
.e{color:#b00020}</style></head><body><h1>Mail archive</h1>
<p><b>%s</b> is asking to search and read the mail archive. It will return to <code>%s</code>.</p>
%s<form method="post" action="login"><input type="hidden" name="rid" value="%s">
<label>Password<input type="password" name="password" autofocus autocomplete="current-password"></label>
<button type="submit">Allow</button></form></body></html>""" % (
            html.escape(client_name), html.escape(redirect_host),
            '<p class="e">%s</p>' % html.escape(error) if error else "", html.escape(rid))
        return HTMLResponse(body, status_code=status, headers={
            "Cache-Control": "no-store", "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'",
            "Referrer-Policy": "no-referrer"})

    async def login(self, request: Request) -> Response:
        """GET shows the form; POST checks the password and returns to the client."""
        self._sweep()
        if request.method == "GET":
            rid = request.query_params.get("rid", "")
        else:
            form = await request.form()
            rid = str(form.get("rid", ""))
        p = self.pending.get(rid)
        if p is None:
            return HTMLResponse("<p>This sign-in request has expired. Start again from the client.</p>",
                                status_code=400, headers={"Cache-Control": "no-store"})
        client_id, client_name, params, _exp = p
        host = str(params.redirect_uri).split("/")[2] if "//" in str(params.redirect_uri) else "?"
        if request.method == "GET":
            return self._page(rid, client_name, host)
        if self.store.d["password"] is None:
            return self._page(rid, client_name, host, "No password is set on the server yet.", 503)
        if self._locked():
            self.log("oauth: login refused, too many failures")
            return self._page(rid, client_name, host, "Too many failed attempts. Try again later.", 429)
        if not check_password(str(form.get("password", "")), self.store.d["password"]):
            self.fails.append(time.time())
            self.log("oauth: login failed")
            return self._page(rid, client_name, host, "Wrong password.", 401)
        del self.pending[rid]
        code = secrets.token_urlsafe(32)
        self.codes[code] = AuthorizationCode(
            code=code, scopes=params.scopes or [SCOPE], expires_at=time.time() + CODE_TTL,
            client_id=client_id, code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource, subject="owner")
        self.log("oauth: login ok")
        return RedirectResponse(construct_redirect_uri(str(params.redirect_uri), code=code,
                                                       state=params.state),
                                status_code=302, headers={"Cache-Control": "no-store"})

    async def load_authorization_code(self, client, authorization_code):
        c = self.codes.get(authorization_code)
        if c is None or c.client_id != client.client_id or c.expires_at < time.time():
            return None
        return c

    # ---- tokens ----
    def _issue(self, client_id, scopes, resource):
        access, refresh = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        with self.store.lock:
            d = self.store.d
            for table in ("access", "refresh"):
                for k in [k for k, v in d[table].items() if v["expires_at"] < now]:
                    del d[table][k]
            d["access"][_h(access)] = dict(client_id=client_id, scopes=scopes, resource=resource,
                                           expires_at=now + ACCESS_TTL, refresh=_h(refresh))
            d["refresh"][_h(refresh)] = dict(client_id=client_id, scopes=scopes, resource=resource,
                                             expires_at=now + REFRESH_TTL)
            self.store.save()
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          scope=" ".join(scopes), refresh_token=refresh)

    async def exchange_authorization_code(self, client, authorization_code):
        if self.codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "authorization code already used")
        return self._issue(client.client_id, authorization_code.scopes, authorization_code.resource)

    async def load_refresh_token(self, client, refresh_token):
        r = self.store.d["refresh"].get(_h(refresh_token))
        if r is None or r["client_id"] != client.client_id or r["expires_at"] < time.time():
            return None
        return RefreshToken(token=refresh_token, client_id=r["client_id"], scopes=r["scopes"],
                            expires_at=r["expires_at"], resource=r.get("resource"), subject="owner")

    async def exchange_refresh_token(self, client, refresh_token, scopes):
        with self.store.lock:
            if self.store.d["refresh"].pop(_h(refresh_token.token), None) is None:
                raise TokenError("invalid_grant", "refresh token already used")
            for k in [k for k, v in self.store.d["access"].items()
                      if v.get("refresh") == _h(refresh_token.token)]:
                del self.store.d["access"][k]
        return self._issue(client.client_id, scopes or refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token):
        a = self.store.d["access"].get(_h(token))
        if a is None or a["expires_at"] < time.time():
            return None
        return AccessToken(token=token, client_id=a["client_id"], scopes=a["scopes"],
                           expires_at=a["expires_at"], resource=a.get("resource"), subject="owner")

    async def revoke_token(self, token):
        with self.store.lock:
            d = self.store.d
            h = _h(token.token)
            rh = d["access"].get(h, {}).get("refresh") if h in d["access"] else h
            d["access"].pop(h, None)
            d["refresh"].pop(rh, None)
            for k in [k for k, v in d["access"].items() if v.get("refresh") == rh]:
                del d["access"][k]
            self.store.save()
