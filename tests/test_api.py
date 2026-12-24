"""The internal API calmcp calls, in-process (no socket is opened)."""
import hashlib
import json
import logging
import os
from urllib.parse import unquote

import pytest

pytest.importorskip("starlette")
from starlette.testclient import TestClient  # noqa: E402

import synth  # noqa: E402
from mailarchive import api_server  # noqa: E402
from mailarchive.config import Config  # noqa: E402

SECRET = "s3cret-" + "x" * 40
CALLER = ("10.20.30.1", 40000)
AUTH = {"Authorization": "Bearer " + SECRET}


def make(built, tmp_path_factory, client=CALLER, **server):
    a, ids, cfg0 = built
    setdir = str(tmp_path_factory.mktemp("api"))
    d = dict(a.config_dict(), index=cfg0.index,
             server=dict(dict(allowed_clients=["10.20.30.1"], max_attachment_bytes=600), **server))
    cfg = Config(d, setdir)
    c = TestClient(api_server.build(cfg, secret=SECRET), client=client)
    c.ids, c.cfg = ids, cfg
    return c


@pytest.fixture(scope="module")
def api(built, tmp_path_factory):
    return make(built, tmp_path_factory)


def call(c, name, headers=AUTH, **args):
    return c.post("/v1/" + name, json=args, headers=headers)


def ok(r):
    assert r.status_code == 200, r.text
    return r.json()["result"]


def test_no_secret_gets_401_everywhere(built, tmp_path_factory):
    api = make(built, tmp_path_factory)       # own clients: each refusal counts towards the lockout
    for name in ("ping", "mail_search", "mail_stats", "mail_get_attachment", "nope"):
        r = call(api, name, headers={})
        assert r.status_code == 401 and r.content == b""
    assert call(api, "mail_stats", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert call(api, "mail_stats", headers={"Authorization": SECRET}).status_code == 401
    assert ok(call(api, "ping"))["ok"]        # seven refusals have not locked the real caller out
    api = make(built, tmp_path_factory)
    for path in ("/", "/health", "/v1/ping", "/v1/mail_stats", "/docs", "/openapi.json"):
        assert api.get(path).status_code == 401


def test_other_sources_get_403_even_with_the_secret(built, tmp_path_factory):
    for src in (("10.20.30.2", 1), ("192.168.1.10", 1), ("203.0.113.5", 1), ("testclient", 1)):
        c = make(built, tmp_path_factory, client=src)
        r = call(c, "mail_search", query="marmalade")
        assert r.status_code == 403 and r.content == b""
        # a forged forwarding header changes nothing
        r = call(c, "ping", headers=dict(AUTH, **{"X-Forwarded-For": "10.20.30.1", "X-Real-IP": "10.20.30.1"}))
        assert r.status_code == 403


def test_bad_secrets_lock_the_api(built, tmp_path_factory):
    c = make(built, tmp_path_factory)
    for _ in range(api_server.MAX_FAILS):
        assert call(c, "ping", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert call(c, "ping").status_code == 429        # even the right secret, for a while


def test_search_read_attachment(api):
    ids = api.ids
    p = ok(call(api, "ping"))
    assert p["set"] == api.cfg.name and "mail_search" in p["tools"] and len(p["tools"]) == 9
    hits = ok(call(api, "mail_search", query="marmalade"))["hits"]
    assert [h["mail_id"] for h in hits] == [ids["plain"]]
    msg = ok(call(api, "mail_get_message", mail_id=ids["atts"], part="all"))
    assert "See attached documents." in msg["text"]
    by = {x["filename"]: x["attachment_id"] for x in msg["attachments"]}
    assert ok(call(api, "mail_list_attachments", mail_id=ids["atts"]))
    r = call(api, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["logo.png"])
    assert r.status_code == 200 and r.content == synth.PNG
    assert r.headers["content-type"] == "image/png" and unquote(r.headers["x-mail-filename"]) == "logo.png"
    assert r.headers["x-mail-sha256"] == hashlib.sha256(synth.PNG).hexdigest()
    t = ok(call(api, "mail_get_attachment_text", mail_id=ids["atts"], attachment_id=by["report.pdf"]))
    assert "Gyroscope" in t["text"]
    r = call(api, "mail_export_eml", mail_id=ids["plain"])
    assert r.status_code == 200 and b"marmalade" in r.content
    assert r.headers["content-type"] == "message/rfc822"
    assert unquote(r.headers["x-mail-filename"]) == "mail_%d.eml" % ids["plain"]
    assert ok(call(api, "mail_stats"))["messages"] > 0
    assert ok(call(api, "mail_list_accounts")) and ok(call(api, "mail_list_folders", account=None))


def test_size_limits(api):
    ids = api.ids
    by = {x["filename"]: x["attachment_id"]
          for x in ok(call(api, "mail_list_attachments", mail_id=ids["atts"]))}
    big = call(api, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["report.pdf"])
    j = big.json()
    assert big.status_code == 413 and j["error"] == "too_large" and j["size"] > 600 and j["limit"] == 600
    assert j["filename"] == "report.pdf"
    small = call(api, "mail_get_attachment", mail_id=ids["atts"], attachment_id=by["logo.png"], max_bytes=10)
    assert small.status_code == 413 and small.json()["limit"] == 10
    assert call(api, "mail_export_eml", mail_id=ids["plain"], max_bytes=5).status_code == 413
    assert call(api, "mail_stats", max_bytes=5).status_code == 400      # only the file tools take it


def test_errors(api):
    ids = api.ids
    r = call(api, "mail_get_message", mail_id=ids["sync"])              # excluded folder
    assert r.status_code == 404 and r.json()["error"] == "not_found"
    assert call(api, "mail_get_message", mail_id=10 ** 9).status_code == 404
    assert call(api, "mail_nope").json()["error"] == "unknown_tool"
    for args in (dict(mail_id="1"), dict(mail_id=True), dict(), dict(mail_id=1, extra=1),
                 dict(mail_id=1, part="nonsense")):
        r = call(api, "mail_get_message", **args)
        assert r.status_code == 400 and r.json()["error"] == "bad_arguments", args
    assert call(api, "mail_search", limit="5").status_code == 400
    assert api.post("/v1/mail_stats", content=b"not json", headers=AUTH).status_code == 400
    assert api.post("/v1/mail_stats", content=b"[1]", headers=AUTH).status_code == 400
    assert api.post("/v1/mail_stats", content=b"x" * 70000, headers=AUTH).status_code == 400
    assert ok(api.post("/v1/mail_stats", headers=AUTH))["messages"] > 0   # empty body = no arguments
    assert api.get("/v1/mail_stats", headers=AUTH).status_code in (404, 405)
    assert api.post("/elsewhere", headers=AUTH).status_code == 404


def test_log_has_no_content(api, caplog):
    with caplog.at_level(logging.INFO, logger="mailarchive.api"):
        ok(call(api, "mail_search", query="marmalade zeppelin"))
        ok(call(api, "mail_get_message", mail_id=api.ids["plain"]))
        call(api, "ping", headers={"Authorization": "Bearer guess-1234567"})
    text = caplog.text
    assert "tool mail_search ok" in text and "hits=" in text and "mail_id=" in text
    assert "marmalade" not in text and "zeppelin" not in text
    assert SECRET not in text and "guess-1234567" not in text


def test_settings_are_strict(built, tmp_path):
    a, _ids, cfg0 = built

    def settings(**server):
        return api_server.server_settings(Config(dict(a.config_dict(), index=cfg0.index, server=server),
                                                 str(tmp_path)))

    assert settings()["host"] == "127.0.0.1" and settings()["port"] == 8770
    assert settings(host="192.168.50.7", allowed_clients=["10.20.30.1", "10.20.30.0/24"])
    for bad in (dict(host="0.0.0.0"), dict(host="8.8.4.4"), dict(host="example.org"),
                dict(allowed_clients=["0.0.0.0/0"]), dict(allowed_clients=["8.8.8.8"]),
                dict(allowed_clients=["nonsense"]), dict(certfile="/x.pem")):
        with pytest.raises(api_server.SettingsError):
            settings(**bad)


def test_secret_file(built, tmp_path):
    a, _ids, cfg0 = built
    cfg = Config(dict(a.config_dict(), index=cfg0.index), str(tmp_path))
    with pytest.raises(api_server.SettingsError):
        api_server.load_secret(cfg)                                     # none yet
    path = api_server.new_secret(cfg)
    assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    first = api_server.load_secret(cfg)
    assert len(first) >= 48
    with pytest.raises(api_server.SettingsError):
        api_server.new_secret(cfg)                                      # no silent overwrite
    api_server.new_secret(cfg, replace=True)
    assert api_server.load_secret(cfg) != first
    os.chmod(path, 0o644)
    with pytest.raises(api_server.SettingsError):
        api_server.load_secret(cfg)                                     # readable by others: refused
    os.chmod(path, 0o600)
    c = TestClient(api_server.build(cfg, api_server.server_settings(cfg)), client=("127.0.0.1", 1))
    assert c.post("/v1/ping", headers={"Authorization": "Bearer " + api_server.load_secret(cfg)}).status_code == 200


def test_check_command_prints_no_secret(built, tmp_path, capsys):
    a, _ids, cfg0 = built
    with open(os.path.join(str(tmp_path), "config.toml"), "w") as fh:
        fh.write("name = \"t\"\ndata_dir = %s\nindex = %s\n" % (json.dumps(a.data_dir), json.dumps(cfg0.index)))
    assert api_server.main(["new-secret", str(tmp_path)]) == 0
    assert api_server.main(["check", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "secret: present" in out and api_server.load_secret(Config.load(str(tmp_path))) not in out
