import email
import email.policy
import json
import os

import pytest

import synth
from mailarchive import cli
from mailarchive.config import Config
from mailarchive.query import ArchiveSet, NotFound


@pytest.fixture(scope="module")
def arc(built):
    return ArchiveSet(built[2])


def ids_of(res):
    return [h["mail_id"] for h in res["hits"]]


def test_search_scopes(arc, built):
    ids = built[1]
    r = arc.search("marmalade")
    assert ids_of(r) == [ids["plain"]] and r["hits"][0]["matched"] == ["body"]
    assert "\u00abmarmalade\u00bb" in r["hits"][0]["snippet"]
    h = arc.search("zeppelin")["hits"][0]
    assert h["matched"] == ["subject"] and h["account"] == "alice" and h["folder"] == "Inbox"
    assert h["from"] == "Bob Builder <bob@example.com>"
    assert ids_of(arc.search("zeppelin", scope="body")) == []
    assert ids_of(arc.search("marmalade", scope=("subject", "attachment"))) == []
    r = arc.search("gyroscope")
    assert set(ids_of(r)) == {ids["atts"], ids["dup"]}
    assert all(h["matched"] == ["attachment"] for h in r["hits"])
    assert {h["attachment_name"] for h in r["hits"]} == {"report.pdf", "copy-of-report.pdf"}
    assert ids_of(arc.search("gyroscope", scope="body")) == []
    one = arc.search("gyroscope", limit=1)          # paging counts messages, not attachment rows
    two = arc.search("gyroscope", limit=1, offset=1)
    assert one["has_more"] and not two["has_more"]
    assert set(ids_of(one) + ids_of(two)) == {ids["atts"], ids["dup"]}


def test_search_filters(arc, built):
    ids = built[1]
    assert ids_of(arc.search("heliport", account="work")) == [ids["rawcte"]]
    assert ids_of(arc.search("heliport", account="alice")) == []
    assert ids_of(arc.search("heliport", folder="building")) == [ids["rawcte"]]
    assert ids_of(arc.search("pineapple", sender="alice@")) == [ids["alt"]]
    assert ids_of(arc.search("pineapple", recipient="Carol")) == [ids["alt"]]
    assert ids_of(arc.search("pineapple", recipient="dave@example.com")) == [ids["alt"]]
    assert ids_of(arc.search("pineapple", sender="bob")) == []
    assert ids_of(arc.search("documents OR marmalade", has_attachment=True)) == [ids["atts"]]
    assert ids_of(arc.search("documents OR marmalade", has_attachment=False)) == [ids["plain"]]
    assert ids_of(arc.search("marmalade", date_from="2019-03-01", date_to="2019-03-01")) == [ids["plain"]]
    assert ids_of(arc.search("marmalade", date_from="2019-03-02")) == []
    assert ids_of(arc.search("marmalade", date_to="2019-02-28")) == []


def test_search_paging_sort_and_bad_syntax(arc, built):
    ids = built[1]
    p1 = arc.search("filler", limit=25)
    p2 = arc.search("filler", limit=25, offset=25)
    p3 = arc.search("filler", limit=25, offset=50)
    assert p1["has_more"] and p2["has_more"] and not p3["has_more"]
    allids = ids_of(p1) + ids_of(p2) + ids_of(p3)
    assert len(allids) == 60 and len(set(allids)) == 60
    d = arc.search("filler", sort="date", limit=60)["hits"]
    assert [h["date"] for h in d] == sorted((h["date"] for h in d), reverse=True)
    # not valid FTS5: falls back to plain words
    assert ids_of(arc.search("bob@example.com zeppelin")) == [ids["plain"]]
    assert ids_of(arc.search('heliport (')) == [ids["rawcte"]]
    assert arc.search("carol")["hits"][0]["matched"] == ["address"]
    assert ids_of(arc.search("carol", scope="body")) == []
    # no query: newest first with filters only
    r = arc.search(None, account="work")
    assert set(ids_of(r)) == {ids["rawcte"], ids["rawqp"]}
    # excluded and unmapped folders are never returned
    assert ids_of(arc.search("excludedsyncword")) == [] and ids_of(arc.search("unmappedword")) == []


def test_get_message(arc, built):
    ids = built[1]
    m = arc.get_message(ids["alt"], "text")
    assert m["text"] == "plain flavour pineapple" and m["to"] == "carol@example.com"
    assert "onlyhtmlword" in arc.get_message(ids["alt"], "html")["html"]
    assert "kumquat" in arc.get_message(ids["html"], "text")["text"]       # html-only falls back
    h = arc.get_message(ids["plain"], "headers")["headers"]
    assert "Subject: Quarterly zeppelin budget" in h
    allp = arc.get_message(ids["atts"], "all")
    assert "See attached documents." in allp["text"] and len(allp["attachments"]) == 10
    cut = arc.get_message(ids["plain"], "text", max_chars=10)
    assert cut["truncated"] and len(cut["text"]) == 10 and cut["total_chars"] > 10
    assert "na\u00efve caf\u00e9" in arc.get_message(ids["rawcte"], "text")["text"]
    with pytest.raises(NotFound):
        arc.get_message(ids["sync"])
    with pytest.raises(NotFound):
        arc.get_message(999999)


def test_attachments(arc, built):
    a, ids, cfg = built
    atts = arc.list_attachments(ids["atts"])
    by = {x["filename"]: x for x in atts}
    assert by["report.pdf"]["text_status"] == "ok" and by["logo.png"]["text_status"] == "needs-ocr"
    assert by["blob.bin"]["text_status"] == "unsupported-type"
    got = arc.get_attachment(ids["atts"], by["report.pdf"]["attachment_id"])
    assert got["data"] == synth.pdf_bytes("Gyroscope calibration results")
    assert got["mime_type"] == "application/pdf" and by["report.pdf"]["size"] == len(got["data"])
    assert arc.get_attachment(ids["atts"], by["logo.png"]["attachment_id"])["data"] == synth.PNG
    t = arc.get_attachment_text(ids["atts"], by["notes.docx"]["attachment_id"])
    assert "platypus committee" in t["text"] and t["status"] == "ok"
    t = arc.get_attachment_text(ids["atts"], by["notes.docx"]["attachment_id"], max_chars=5)
    assert t["truncated"] and len(t["text"]) == 5
    assert arc.get_attachment_text(ids["atts"], by["logo.png"]["attachment_id"])["status"] == "needs-ocr"
    with pytest.raises(NotFound):
        arc.get_attachment(ids["plain"], by["report.pdf"]["attachment_id"])


def test_export_eml_roundtrip(arc, built):
    ids = built[1]
    msg = email.message_from_bytes(arc.export_eml(ids["atts"]), policy=email.policy.default)
    assert msg["subject"] == "Files for you" and msg.is_multipart()
    files = {p.get_filename(): p.get_payload(decode=True) for p in msg.walk() if p.get_filename()}
    assert files["report.pdf"] == synth.pdf_bytes("Gyroscope calibration results")
    assert files["logo.png"] == synth.PNG and len(files) == 10
    body = [p for p in msg.walk() if p.get_content_type() == "text/plain" and not p.get_filename()][0]
    assert body.get_content().strip() == "See attached documents."
    # stored undecoded (base64 / quoted-printable kept as sent)
    for key, word in (("rawcte", "na\u00efve"), ("rawqp", "fa\u00e7ade")):
        m2 = email.message_from_bytes(arc.export_eml(ids[key]), policy=email.policy.default)
        assert word in m2.get_content()


def test_accounts_stats_and_serve_restriction(arc, built):
    a, ids, cfg = built
    acc = {r["account"]: r for r in arc.list_accounts()}
    assert set(acc) == {"alice", "work"} and acc["work"]["messages"] == 2
    assert all(f["folder"] != "Sync Issues/Conflicts" for f in arc.list_folders())
    st = arc.stats()
    assert st["messages"] == len(a.mails) - 2 and st["distinct_files_without_text"] == 2
    d = dict(a.config_dict(), serve_accounts=["alice"], index=cfg.index)
    only = ArchiveSet(Config(d, os.path.dirname(cfg.index)))
    assert ids_of(only.search("heliport")) == []
    with pytest.raises(NotFound):
        only.get_message(ids["rawcte"])
    assert [r["account"] for r in only.list_accounts()] == ["alice"]


def test_read_only(arc, built):
    a, ids, cfg = built
    before = {f: os.stat(os.path.join(a.data_dir, f)).st_mtime_ns for f in os.listdir(a.data_dir)}
    idx = os.stat(cfg.index).st_mtime_ns
    arc.search("gyroscope"); arc.get_message(ids["atts"], "all"); arc.export_eml(ids["atts"])
    assert before == {f: os.stat(os.path.join(a.data_dir, f)).st_mtime_ns for f in os.listdir(a.data_dir)}
    assert idx == os.stat(cfg.index).st_mtime_ns
    db = arc._db()
    with pytest.raises(Exception):
        db.execute("delete from mail")
    db.close()


def test_cli(built, tmp_path, capsys):
    a, ids, cfg = built
    setdir = os.path.dirname(cfg.index)
    assert cli.main([setdir, "search", "marmalade"]) == 0
    assert "[%d]" % ids["plain"] in capsys.readouterr().out
    assert cli.main([setdir, "--json", "search", "gyroscope", "--scope", "attachment"]) == 0
    assert len(json.loads(capsys.readouterr().out)["hits"]) == 2
    assert cli.main([setdir, "text", str(ids["plain"])]) == 0
    out = capsys.readouterr().out
    assert "Subject: Quarterly zeppelin budget" in out and "marmalade forecast" in out
    eml = str(tmp_path / "x.eml")
    assert cli.main([setdir, "eml", str(ids["plain"]), eml]) == 0
    assert b"marmalade" in open(eml, "rb").read()
    capsys.readouterr()
    assert cli.main([setdir, "attachments", str(ids["atts"])]) == 0
    assert "report.pdf" in capsys.readouterr().out
    assert cli.main([setdir, "accounts"]) == 0 and cli.main([setdir, "stats"]) == 0
    assert cli.main([setdir, "text", "999999"]) == 2
