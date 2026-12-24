"""Historic-archive MCP server: streamable HTTP, OAuth 2.1, read-only tools.

  python -m mailarchive.mcp_server set-password <set>      (prompts; nothing is echoed)
  python -m mailarchive.mcp_server serve <set>             (listens where [server] says)

`[server]` in the set's config.toml:
  host = "127.0.0.1"                 address to listen on (default loopback only)
  port = 8765
  public_url = "https://host:8765"   the URL clients use; must be https unless loopback
  certfile / keyfile                 TLS certificate and key, when serving https directly
  allowed_hosts / allowed_origins    extra Host / Origin header values to accept
  max_attachment_bytes = 5000000     largest attachment returned inline
  redirect_prefixes = [...]          OAuth redirect URIs clients may register

Every MCP request needs a bearer token; there is no unauthenticated endpoint
that returns archive data (the only open routes are the OAuth metadata,
registration, token and login pages). The request log has tool names, ids,
counts and timings, never message content or search text.
"""
import argparse
import base64
import functools
import getpass
import json
import logging
import os
import sys
import time
from urllib.parse import urlparse

import anyio
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import (BlobResourceContents, EmbeddedResource, ImageContent, TextContent,
                       ToolAnnotations)

from .config import Config
from .oauth import DEFAULT_REDIRECT_PREFIXES, SCOPE, SingleUserProvider, Store
from .query import ArchiveSet, NotFound
from .tools import make_tools

log = logging.getLogger("mailarchive.server")

INSTRUCTIONS = ("Read-only search over an archive of old email (message text and attachment text). "
                "Start with mail_search; open a hit with mail_get_message; use "
                "mail_get_attachment_text to read an attachment and mail_get_attachment for the file.")
_IMAGES = ("image/png", "image/jpeg", "image/gif", "image/webp")


def server_settings(cfg):
    s = dict(host="127.0.0.1", port=8765, public_url=None, certfile=None, keyfile=None,
             allowed_hosts=[], allowed_origins=[], max_attachment_bytes=5_000_000,
             redirect_prefixes=list(DEFAULT_REDIRECT_PREFIXES))
    s.update(cfg.raw.get("server", {}))
    if not s["public_url"]:
        s["public_url"] = "http://%s:%d" % (s["host"], s["port"])
    s["public_url"] = s["public_url"].rstrip("/")
    return s


def _summarise(name, kwargs, result):
    bits = []
    if "mail_id" in kwargs:
        bits.append("mail_id=%s" % kwargs["mail_id"])
    if "attachment_id" in kwargs:
        bits.append("attachment_id=%s" % kwargs["attachment_id"])
    if name == "mail_search" and isinstance(result, dict):
        bits.append("hits=%d" % len(result.get("hits", [])))
    return " ".join(bits)


def build(cfg, settings=None):
    """-> (MCPServer, Starlette app, provider)."""
    s = settings or server_settings(cfg)
    arc = ArchiveSet(cfg)
    store = Store(os.path.join(cfg.base_dir, "auth.json"))
    provider = SingleUserProvider(store, s["public_url"], s["redirect_prefixes"], log=log.info)
    cap = int(s["max_attachment_bytes"])
    mcp = MCPServer(
        "mail-archive-%s" % cfg.name, instructions=INSTRUCTIONS, auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=s["public_url"], resource_server_url=s["public_url"] + "/mcp",
            required_scopes=[SCOPE], validate_token_resource=False,
            client_registration_options=ClientRegistrationOptions(
                enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]),
            revocation_options=RevocationOptions(enabled=True)))
    tools = make_tools(arc)

    def call(name, fn, kwargs):
        t = time.time()
        try:
            res = fn(**kwargs)
            log.info("tool %s ok %.0f ms %s", name, (time.time() - t) * 1000, _summarise(name, kwargs, res))
            return res
        except NotFound as ex:
            log.info("tool %s not-found %.0f ms %s", name, (time.time() - t) * 1000,
                     _summarise(name, kwargs, None))
            raise ValueError(str(ex))
        except Exception as ex:
            log.warning("tool %s error %s %.0f ms", name, type(ex).__name__, (time.time() - t) * 1000)
            raise

    def blob_reply(meta, data, mime, uri):
        meta = dict(meta, size=len(data))
        if len(data) > cap:
            meta["too_large"] = True
            meta["note"] = ("File is larger than this server returns inline (%d bytes). "
                            "Use mail_get_attachment_text for its text." % cap)
            return [TextContent(type="text", text=json.dumps(meta, ensure_ascii=False))]
        b64 = base64.b64encode(data).decode()
        out = [TextContent(type="text", text=json.dumps(meta, ensure_ascii=False))]
        if mime in _IMAGES:
            out.append(ImageContent(type="image", data=b64, mime_type=mime))
        else:
            out.append(EmbeddedResource(type="resource", resource=BlobResourceContents(
                uri=uri, mime_type=mime, blob=b64)))
        return out

    def deliver(name, res, kwargs):
        if name == "mail_get_attachment":
            return blob_reply(dict(filename=res["filename"], mime_type=res["mime_type"]), res["data"],
                              res["mime_type"], "mailarchive://%s/%d/%d" % (
                                  cfg.name, kwargs["mail_id"], kwargs["attachment_id"]))
        if name == "mail_export_eml":
            return blob_reply(dict(filename="mail_%d.eml" % kwargs["mail_id"], mime_type="message/rfc822"),
                              res, "message/rfc822", "mailarchive://%s/%d.eml" % (cfg.name, kwargs["mail_id"]))
        return res

    for name, fn in tools.items():
        def make(name=name, fn=fn):
            @functools.wraps(fn)
            async def tool(**kwargs):
                res = await anyio.to_thread.run_sync(lambda: call(name, fn, kwargs))
                return deliver(name, res, kwargs)
            return tool
        binary = name in ("mail_get_attachment", "mail_export_eml")
        wrapped = make()
        if binary:
            wrapped.__annotations__ = dict(fn.__annotations__, **{"return": list})
        mcp.add_tool(wrapped, name=name, description=fn.__doc__,
                     annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False,
                                                 idempotent_hint=True, open_world_hint=False),
                     structured_output=False if binary else None)

    mcp.custom_route("/login", methods=["GET", "POST"])(provider.login)

    pu = urlparse(s["public_url"])
    hosts = {pu.netloc, "%s:%s" % (s["host"], s["port"]), "127.0.0.1:%s" % s["port"],
             "localhost:%s" % s["port"], *s["allowed_hosts"]}
    origins = {"%s://%s" % (pu.scheme, pu.netloc), "https://claude.ai", *s["allowed_origins"]}
    app = mcp.streamable_http_app(
        stateless_http=True, json_response=True, host=s["host"],
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True, allowed_hosts=sorted(hosts),
            allowed_origins=sorted(origins)))
    return mcp, _AccessLog(app), provider


class _AccessLog:
    """Method, path and status only: no query strings, no bodies."""

    def __init__(self, app):
        self.app = app

    def __getattr__(self, name):
        return getattr(self.app, name)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        status = {}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
            await send(message)

        t = time.time()
        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            log.info("http %s %s %s %.0f ms", scope.get("method"), scope.get("path"),
                     status.get("code", "-"), (time.time() - t) * 1000)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mailarchive.mcp_server", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "set-password", "show"):
        sub.add_parser(name).add_argument("set")
    a = ap.parse_args(argv)
    cfg = Config.load(a.set)
    s = server_settings(cfg)
    if a.cmd == "set-password":
        p1 = getpass.getpass("New password for the mail archive: ")
        if len(p1) < 12:
            print("Use at least 12 characters.", file=sys.stderr)
            return 1
        if p1 != getpass.getpass("Again: "):
            print("They differ.", file=sys.stderr)
            return 1
        Store(os.path.join(cfg.base_dir, "auth.json")).set_password(p1)
        print("Password set. Existing sign-ins were ended.")
        return 0
    if a.cmd == "show":
        print(json.dumps({k: v for k, v in s.items() if k not in ("keyfile",)}, indent=1))
        return 0
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    if not os.path.exists(cfg.index):
        print("no index at %s: build it first" % cfg.index, file=sys.stderr)
        return 1
    _mcp, app, _prov = build(cfg, s)
    log.info("serving archive set %r on %s:%s as %s", cfg.name, s["host"], s["port"], s["public_url"])
    uvicorn.run(app, host=s["host"], port=int(s["port"]), ssl_certfile=s["certfile"],
                ssl_keyfile=s["keyfile"], access_log=False, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
