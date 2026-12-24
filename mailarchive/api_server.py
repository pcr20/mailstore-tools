"""Historic-archive internal API: the read-only tools over HTTP, for calmcp.

  python -m mailarchive.api_server new-secret <set>   (writes <set>/api.secret; prints nothing secret)
  python -m mailarchive.api_server check <set>        (settings and what is in place)
  python -m mailarchive.api_server serve <set>        (listens where [server] says)

This is not an MCP server and it is not for the public internet. Claude reaches
the archive through Paul's calendar-mcp server (calmcp) on the Vultr box, which
signs Claude in and forwards each tool call here over the VPN. This service
therefore only has to recognise one caller.

Every request must
  1. come from an address in `allowed_clients` (anything else gets 403), and
  2. carry `Authorization: Bearer <the contents of api.secret>` (else 401).
There is no route that answers without both, health checks included. The
forwarded-for headers are never read: the peer address of the TCP connection
is what counts.

`[server]` in the set's config.toml (nothing secret):
  host = "127.0.0.1"               address to listen on: loopback or a private address
  port = 8770
  allowed_clients = ["127.0.0.1"]  addresses or networks allowed to call
  certfile / keyfile               serve https with this certificate (the caller pins it)
  max_attachment_bytes = 104857600 largest file an attachment or .eml request returns

Protocol (docs/internal-api.md has the full contract):
  POST /v1/<tool>  with a JSON object of arguments  ->  200 JSON {"result": ...}
  mail_get_attachment and mail_export_eml return the file's bytes instead, with
  X-Mail-Filename (percent-encoded UTF-8), X-Mail-Sha256 and Content-Type.
  Errors are JSON {"error": code, "message": text} with 400, 404, 413 or 500.

The log has tool names, ids, counts and timings, never message content,
search text or the secret.
"""
import argparse
import hashlib
import hmac
import inspect
import ipaddress
import json
import logging
import os
import secrets
import stat
import sys
import time
import typing
from urllib.parse import quote

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from . import __version__
from .config import Config
from .query import ArchiveSet, NotFound
from .tools import make_tools

log = logging.getLogger("mailarchive.api")

BINARY = ("mail_get_attachment", "mail_export_eml")
MAX_BODY = 64 * 1024
MAX_FAILS, FAIL_WINDOW = 10, 15 * 60
SECRET_FILE = "api.secret"


class SettingsError(Exception):
    pass


class BadArgs(Exception):
    pass


def server_settings(cfg):
    s = dict(host="127.0.0.1", port=8770, allowed_clients=["127.0.0.1"], certfile=None, keyfile=None,
             max_attachment_bytes=100 * 1024 * 1024)
    s.update(cfg.raw.get("server", {}))
    try:
        ip = ipaddress.ip_address(s["host"])
    except ValueError:
        raise SettingsError("host must be an IP address, not a name")
    if ip.is_unspecified or not (ip.is_loopback or ip.is_private):
        raise SettingsError("host must be a loopback or private address (never 0.0.0.0 or a public one)")
    try:
        s["networks"] = [ipaddress.ip_network(x, strict=False) for x in s["allowed_clients"]]
    except ValueError as ex:
        raise SettingsError("allowed_clients: %s" % ex)
    for n in s["networks"]:
        if not (n.is_private or n.is_loopback):
            raise SettingsError("allowed_clients must be private or loopback addresses: %s" % n)
    if bool(s["certfile"]) != bool(s["keyfile"]):
        raise SettingsError("certfile and keyfile go together")
    return s


def secret_path(cfg):
    return os.path.join(cfg.base_dir, SECRET_FILE)


def load_secret(cfg):
    """The shared secret, refused if the file is readable by anyone but its owner."""
    path = secret_path(cfg)
    try:
        st = os.stat(path)
    except FileNotFoundError:
        raise SettingsError("no %s: create it with new-secret" % path)
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise SettingsError("%s must be mode 0600" % path)
    with open(path) as fh:
        secret = fh.read().strip()
    if len(secret) < 32:
        raise SettingsError("%s is too short to be a secret" % path)
    return secret


def new_secret(cfg, replace=False):
    path = secret_path(cfg)
    if os.path.exists(path) and not replace:
        raise SettingsError("%s exists; use --replace to make a new one (calmcp then needs it too)" % path)
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        fh.write(secrets.token_urlsafe(48) + "\n")
    os.replace(path + ".new", path)
    return path


def _spec(fn):
    """{param: (types, required)} from a tool function's signature."""
    hints = typing.get_type_hints(fn)
    out = {}
    for name, p in inspect.signature(fn).parameters.items():
        t = hints.get(name, str)
        types = tuple(a for a in typing.get_args(t)) if typing.get_origin(t) is typing.Union else (t,)
        out[name] = (types, p.default is inspect.Parameter.empty)
    return out


def check_args(spec, args):
    if not isinstance(args, dict):
        raise BadArgs("arguments must be a JSON object")
    unknown = sorted(set(args) - set(spec))
    if unknown:
        raise BadArgs("unknown argument: %s" % ", ".join(unknown))
    for name, (types, required) in spec.items():
        if name not in args:
            if required:
                raise BadArgs("missing argument: %s" % name)
            continue
        v = args[name]
        ok = (v is None and type(None) in types) or any(
            t is not type(None) and type(v) is t for t in types)   # exact: True is not an int here
        if not ok:
            raise BadArgs("argument %s has the wrong type" % name)
    return args


def _summarise(name, args, result):
    bits = []
    if "mail_id" in args:
        bits.append("mail_id=%s" % args["mail_id"])
    if "attachment_id" in args:
        bits.append("attachment_id=%s" % args["attachment_id"])
    if name == "mail_search" and isinstance(result, dict):
        bits.append("hits=%d" % len(result.get("hits", [])))
    if isinstance(result, (bytes, bytearray)):
        bits.append("bytes=%d" % len(result))
    return " ".join(bits)


def err(status, code, message, **extra):
    return JSONResponse(dict(error=code, message=message, **extra), status_code=status)


def build(cfg, settings=None, secret=None, clock=time.time):
    """-> Starlette app. `secret` is given by tests; otherwise it is read from api.secret."""
    s = settings or server_settings(cfg)
    want = hashlib.sha256((secret or load_secret(cfg)).encode()).digest()
    arc = ArchiveSet(cfg)
    tools = make_tools(arc)
    specs = {name: _spec(fn) for name, fn in tools.items()}
    cap = int(s["max_attachment_bytes"])
    fails = []

    def gate(request):
        """None when the caller is allowed, else the refusal. Source first, then the secret."""
        peer = request.client.host if request.client else ""
        try:
            ip = ipaddress.ip_address(peer)
        except ValueError:
            ip = None
        if ip is None or not any(ip in n for n in s["networks"]):
            log.warning("refused: source %s is not an allowed client", peer or "?")
            return Response(status_code=403)
        now = clock()
        fails[:] = [t for t in fails if now - t < FAIL_WINDOW]
        if len(fails) >= MAX_FAILS:
            log.warning("refused: too many bad secrets, locked for a while")
            return Response(status_code=429)
        h = request.headers.get("authorization", "")
        given = h[7:] if h[:7].lower() == "bearer " else ""
        if not hmac.compare_digest(hashlib.sha256(given.encode()).digest(), want):
            fails.append(now)
            log.warning("refused: bad or missing secret from %s", peer)
            return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return None

    async def read_args(request):
        try:
            if int(request.headers.get("content-length") or 0) > MAX_BODY:
                raise BadArgs("request body too large")
        except ValueError:
            raise BadArgs("bad Content-Length")
        body = b""
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_BODY:
                raise BadArgs("request body too large")
        if not body.strip():
            return {}
        try:
            return json.loads(body)
        except ValueError:
            raise BadArgs("request body is not JSON")

    async def ping(request):
        refusal = gate(request)
        if refusal is not None:
            return refusal
        return JSONResponse(dict(result=dict(ok=True, set=cfg.name, version=__version__,
                                             tools=sorted(tools))))

    async def tool(request):
        refusal = gate(request)
        if refusal is not None:
            return refusal
        name = request.path_params["name"]
        fn = tools.get(name)
        if fn is None:
            return err(404, "unknown_tool", "no such tool")
        t = clock()

        def ms():
            return (clock() - t) * 1000

        try:
            args = await read_args(request)
            if not isinstance(args, dict):
                raise BadArgs("arguments must be a JSON object")
            args = dict(args)
            max_bytes = args.pop("max_bytes", None) if name in BINARY else None
            if max_bytes is not None and (type(max_bytes) is not int or max_bytes < 0):
                raise BadArgs("argument max_bytes has the wrong type")
            check_args(specs[name], args)
            res = await run_in_threadpool(lambda: fn(**args))
        except BadArgs as ex:
            log.info("tool %s bad-args %.0f ms", name, ms())
            return err(400, "bad_arguments", str(ex))
        except NotFound as ex:
            log.info("tool %s not-found %.0f ms %s", name, ms(), _summarise(name, args, None))
            return err(404, "not_found", str(ex))
        except ValueError as ex:
            log.info("tool %s bad-value %.0f ms", name, ms())
            return err(400, "bad_arguments", str(ex))
        except Exception as ex:
            log.warning("tool %s error %s %.0f ms", name, type(ex).__name__, ms())
            return err(500, "internal", "the archive server could not do that (%s)" % type(ex).__name__)
        if name not in BINARY:
            log.info("tool %s ok %.0f ms %s", name, ms(), _summarise(name, args, res))
            return JSONResponse(dict(result=res))
        if name == "mail_get_attachment":
            data, filename, mime = res["data"], res["filename"], res["mime_type"]
        else:
            data, filename, mime = res, "mail_%d.eml" % args["mail_id"], "message/rfc822"
        limit = cap if max_bytes is None else min(cap, max_bytes)
        if len(data) > limit:
            log.info("tool %s too-large %.0f ms %s", name, ms(), _summarise(name, args, data))
            return err(413, "too_large", "the file is larger than the limit for this request",
                       size=len(data), limit=limit, filename=filename, mime_type=mime)
        log.info("tool %s ok %.0f ms %s", name, ms(), _summarise(name, args, data))
        try:
            mime.encode("latin-1")
            ctype = mime if "/" in mime and "\r" not in mime and "\n" not in mime else None
        except UnicodeError:
            ctype = None
        return Response(data, media_type=ctype or "application/octet-stream", headers={
            "X-Mail-Filename": quote(filename, safe=""),
            "X-Mail-Sha256": hashlib.sha256(data).hexdigest(),
            "X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})

    async def nothing(request):
        refusal = gate(request)           # strangers learn nothing about which paths exist
        return refusal if refusal is not None else err(404, "not_found", "no such route")

    return Starlette(routes=[Route("/v1/ping", ping, methods=["POST"]),
                             Route("/v1/{name}", tool, methods=["POST"]),
                             Route("/{rest:path}", nothing,
                                   methods=["GET", "POST", "PUT", "DELETE", "HEAD", "OPTIONS", "PATCH"])])


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mailarchive.api_server", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("serve", "check", "new-secret"):
        p = sub.add_parser(name)
        p.add_argument("set")
        if name == "new-secret":
            p.add_argument("--replace", action="store_true")
    a = ap.parse_args(argv)
    cfg = Config.load(a.set)
    try:
        if a.cmd == "new-secret":
            print("wrote %s (mode 0600). Copy its contents to calmcp's settings; do not paste it "
                  "anywhere else." % new_secret(cfg, a.replace))
            return 0
        s = server_settings(cfg)
        if a.cmd == "check":
            print(json.dumps({k: v for k, v in s.items() if k not in ("networks", "keyfile")}, indent=1))
            try:
                load_secret(cfg)
                print("secret: present")
            except SettingsError as ex:
                print("secret: %s" % ex)
            print("index: %s" % ("present" if os.path.exists(cfg.index) else "MISSING"))
            print("scheme: %s" % ("https" if s["certfile"] else "http (plain; fine on loopback, "
                                  "set certfile/keyfile before listening on the LAN)"))
            return 0
        if not os.path.exists(cfg.index):
            raise SettingsError("no index at %s: build it first" % cfg.index)
        app = build(cfg, s)
    except SettingsError as ex:
        print("mailarchive.api_server: %s" % ex, file=sys.stderr)
        return 1
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    log.info("serving archive set %r on %s://%s:%s for %s", cfg.name, "https" if s["certfile"] else "http",
             s["host"], s["port"], ", ".join(str(n) for n in s["networks"]))
    uvicorn.run(app, host=s["host"], port=int(s["port"]), ssl_certfile=s["certfile"],
                ssl_keyfile=s["keyfile"], access_log=False, log_level="warning",
                proxy_headers=False, server_header=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
