"""Phase 3: the HTTP MCP server and its OAuth flow, in-process (no socket is opened)."""
import base64
import hashlib
import json
import os
import secrets
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("mcp")
from starlette.testclient import TestClient  # noqa: E402

import synth  # noqa: E402
from mailarchive import mcp_server  # noqa: E402
from mailarchive.config import Config  # noqa: E402
from mailarchive.oauth import Store  # noqa: E402

PW = "correct horse battery staple"
BASE = "http://127.0.0.1:8765"
REDIRECT = "http://localhost:53535/callback"


@pytest.fixture(scope="module")
def client(built, tmp_path_factory):
    a, ids, cfg0 = built
    setdir = str(tmp_path_factory.mktemp("srv"))
    d = dict(a.config_dict(), index=cfg0.index, server=dict(max_attachment_bytes=600))
    cfg = Config(d, setdir)
    Store(os.path.join(setdir, "auth.json")).set_password(PW)
    _mcp, app, prov = mcp_server.build(cfg)
    with TestClient(app, base_url=BASE, follow_redirects=False) as c:
        c.prov, c.setdir, c.ids = prov, setdir, ids
        yield c


def register(c, redirect=REDIRECT):
    return c.post("/register", json=dict(redirect_uris=[redirect], client_name="Test client",
                                         grant_types=["authorization_code", "refresh_token"],
                                         response_types=["code"], token_endpoint_auth_method="none"))


def sign_in(c, password=PW):
    reg = register(c)
    assert reg.status_code == 201, reg.text
    cid = reg.json()["client_id"]
    verifier = secrets.token_urlsafe(40)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    r = c.get("/authorize", params=dict(response_type="code", client_id=cid, redirect_uri=REDIRECT,
                                        code_challenge=challenge, code_challenge_method="S256",
                                        state="xyz", scope="mail.read"))
    assert r.status_code == 302 and r.headers["location"].startswith(BASE + "/login?rid=")
    rid = parse_qs(urlparse(r.headers["location"]).query)["rid"][0]
    page = c.get("/login", params=dict(rid=rid))
    assert page.status_code == 200 and "Test client" in page.text and "localhost:53535" in page.text
    r = c.post("/login", data=dict(rid=rid, password=password))
    return cid, verifier, r


def token(c):
    cid, verifier, r = sign_in(c)
    assert r.status_code == 302, r.text
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert r.headers["location"].startswith(REDIRECT) and q["state"] == ["xyz"]
    t = c.post("/token", data=dict(grant_type="authorization_code", code=q["code"][0],
                                   redirect_uri=REDIRECT, client_id=cid, code_verifier=verifier))
    assert t.status_code == 200, t.text
    return cid, q["code"][0], verifier, t.json()


def rpc(c, access, method, params=None, rid=1):
    h = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
    if access:
        h["Authorization"] = "Bearer " + access
    return c.post("/mcp", headers=h, json=dict(jsonrpc="2.0", id=rid, method=method, params=params or {}))


def call(c, access, name, **args):
    r = rpc(c, access, "tools/call", dict(name=name, arguments=args))
    assert r.status_code == 200, r.text
    return r.json()["result"]


INIT = dict(protocolVersion="2025-06-18", capabilities={}, clientInfo=dict(name="t", version="0"))


def test_unauthenticated_gets_401_everywhere(client):
    r = rpc(client, None, "initialize", INIT)
    assert r.status_code == 401 and "www-authenticate" in r.headers
    assert "marmalade" not in r.text
    assert rpc(client, "not-a-real-token", "tools/list").status_code == 401
    assert client.get("/mcp").status_code == 401
    for path in ("/health", "/", "/stats", "/search"):
        assert client.get(path).status_code == 404


def test_metadata(client):
    m = client.get("/.well-known/oauth-authorization-server").json()
    assert m["issuer"] == BASE and m["registration_endpoint"] == BASE + "/register"
    assert "S256" in m["code_challenge_methods_supported"]
    pr = client.get("/.well-known/oauth-protected-resource/mcp").json()
    assert pr["resource"] == BASE + "/mcp" and pr["authorization_servers"] == [BASE]


def test_registration_rejects_foreign_redirects(client):
    assert register(client, "https://evil.example/cb").status_code == 400


def test_wrong_password_and_lockout(client):
    client.prov.fails.clear()
    _cid, _v, r = sign_in(client, "wrong password")
    assert r.status_code == 401 and "location" not in r.headers
    for _ in range(4):
        sign_in(client, "wrong password")
    _cid, _v, r = sign_in(client, PW)             # locked out even with the right password
    assert r.status_code == 429
    client.prov.fails.clear()


def test_full_flow_search_read_attachment(client):
    ids = client.ids
    cid, code, verifier, tok = token(client)
    access = tok["access_token"]
    assert tok["token_type"].lower() == "bearer" and tok["refresh_token"] and tok["scope"] == "mail.read"
    assert rpc(client, access, "initialize", INIT).status_code == 200
    tools = {t["name"]: t for t in rpc(client, access, "tools/list").json()["result"]["tools"]}
    assert set(tools) == {"mail_search", "mail_get_message", "mail_list_attachments", "mail_get_attachment",
                          "mail_get_attachment_text", "mail_export_eml", "mail_list_accounts",
                          "mail_list_folders", "mail_stats"}
    assert all(t["annotations"]["readOnlyHint"] for t in tools.values())
    assert "query" in tools["mail_search"]["inputSchema"]["properties"]

    def data(res):
        assert not res.get("isError"), res
        return json.loads(res["content"][0]["text"])

    hits = data(call(client, access, "mail_search", query="marmalade"))["hits"]
    assert [h["mail_id"] for h in hits] == [ids["plain"]]
    msg = data(call(client, access, "mail_get_message", mail_id=ids["atts"], part="all"))
    assert "See attached documents." in msg["text"]
    by = {x["filename"]: x["attachment_id"] for x in msg["attachments"]}
    res = call(client, access, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["logo.png"])
    assert res["content"][1]["type"] == "image"
    assert base64.b64decode(res["content"][1]["data"]) == synth.PNG
    res = call(client, access, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["letter.rtf"])
    assert base64.b64decode(res["content"][1]["resource"]["blob"]).startswith(b"{\\rtf1")
    big = call(client, access, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["report.pdf"])
    assert json.loads(big["content"][0]["text"])["too_large"] and len(big["content"]) == 1
    t = data(call(client, access, "mail_get_attachment_text", mail_id=ids["atts"], attachment_id=by["report.pdf"]))
    assert "Gyroscope" in t["text"]
    eml = call(client, access, "mail_export_eml", mail_id=ids["plain"])
    assert b"marmalade" in base64.b64decode(eml["content"][1]["resource"]["blob"])
    assert call(client, access, "mail_get_message", mail_id=ids["sync"])["isError"]
    assert data(call(client, access, "mail_stats"))["messages"] > 0

    # the code cannot be replayed; the refresh token rotates
    again = client.post("/token", data=dict(grant_type="authorization_code", code=code,
                                            redirect_uri=REDIRECT, client_id=cid, code_verifier=verifier))
    assert again.status_code == 400
    r2 = client.post("/token", data=dict(grant_type="refresh_token", refresh_token=tok["refresh_token"],
                                         client_id=cid))
    assert r2.status_code == 200
    assert rpc(client, access, "tools/list").status_code == 401            # old access token is dead
    assert rpc(client, r2.json()["access_token"], "tools/list").status_code == 200
    r3 = client.post("/token", data=dict(grant_type="refresh_token", refresh_token=tok["refresh_token"],
                                         client_id=cid))
    assert r3.status_code == 400

    # nothing secret is stored in clear
    raw = open(os.path.join(client.setdir, "auth.json")).read()
    assert PW not in raw and r2.json()["access_token"] not in raw and r2.json()["refresh_token"] not in raw
    assert oct(os.stat(os.path.join(client.setdir, "auth.json")).st_mode & 0o777) == "0o600"


def test_pkce_is_enforced(client):
    cid, verifier, r = sign_in(client)
    code = parse_qs(urlparse(r.headers["location"]).query)["code"][0]
    bad = client.post("/token", data=dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT,
                                          client_id=cid, code_verifier="x" * 50))
    assert bad.status_code == 400


def test_host_header_is_checked(client):
    r = client.post("/mcp", headers={"Host": "evil.example", "Content-Type": "application/json",
                                     "Accept": "application/json"}, json={})
    assert r.status_code in (400, 401, 403, 421) and r.status_code != 200


def test_log_has_no_content(client, caplog):
    import logging
    _cid, _code, _v, tok = token(client)
    with caplog.at_level(logging.INFO, logger="mailarchive.server"):
        call(client, tok["access_token"], "mail_search", query="marmalade zeppelin")
        call(client, tok["access_token"], "mail_get_message", mail_id=client.ids["plain"])
    text = caplog.text
    assert "tool mail_search ok" in text and "hits=" in text and "mail_id=" in text
    assert "marmalade" not in text and "zeppelin" not in text and tok["access_token"] not in text
