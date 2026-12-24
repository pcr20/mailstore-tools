import os
import sqlite3

import pytest

import synth
from mailarchive import indexer
from mailarchive.config import Config, split_folder
from mailarchive.container import Container, Archive
from mailarchive.crypto import content_key_from_keyfile
from mailarchive.extract import ExtractFailure, extract


def q(cfg, sql, *args):
    db = sqlite3.connect("file:%s?mode=ro" % cfg.index, uri=True)
    try:
        return db.execute(sql, args).fetchall()
    finally:
        db.close()


def test_key_and_container_roundtrip(tmp_path):
    key = synth.make_keyfile(str(tmp_path / "k.key"))
    assert content_key_from_keyfile(str(tmp_path / "k.key")) == key
    entries = {0: b"first", 5: b"x" * 70000, 1022: b"last slot"}
    p = str(tmp_path / "1.dat")
    synth.write_container(p, key, entries)
    for c in (Container(key, path=p), Container(key, data=open(p, "rb").read())):
        assert c.decode(0) == b"first"
        assert c.decode(5) == b"x" * 70000
        assert c.decode(1022) == b"last slot"      # the slot the old reader failed on
        assert c.decode(3) is None and c.decode(5000) is None
        assert c.info(5)[4] == 70000
    assert Archive(str(tmp_path), key).get(1, 1022) == b"last slot"


def test_split_folder():
    assert split_folder("default/a@b.c/Inbox/IT \\/ Web/Sub") == ("a@b.c", "Inbox/IT \\/ Web/Sub")
    assert split_folder("default/Top") == ("Top", "")


def test_counts_and_exclusions(built):
    a, ids, cfg = built
    folders = {r[0]: r[1:] for r in q(cfg, "select name, account, included from folder")}
    assert folders["default/alice@example.org/Inbox"] == ("alice", 1)
    assert folders["default/Archive2019work/Sync Issues/Conflicts"] == ("work", 0)
    assert folders["default/stranger@example.com/Inbox"] == (None, 0)
    n_mail = q(cfg, "select count(*) from mail")[0][0]
    assert n_mail == len(a.mails) - 2
    assert not q(cfg, "select 1 from mail where mailid in (?,?)", ids["sync"], ids["other"])
    kept = {m[0] for m in a.mails} - {ids["sync"], ids["other"]}
    assert q(cfg, "select count(*) from part")[0][0] == sum(1 for p in a.parts if p[1] in kept)
    assert q(cfg, "select count(*) from mail_fts")[0][0] == n_mail
    assert q(cfg, "select count(*) from part_text")[0][0] == 0


def test_addresses_and_flags(built):
    a, ids, cfg = built
    r = q(cfg, "select from_addr, to_addrs, cc_addrs, has_attachments from mail where mailid=?", ids["alt"])[0]
    assert r == ("alice@example.org", "carol@example.com", "dave@example.com", 0)
    assert q(cfg, "select has_attachments from mail where mailid=?", ids["atts"])[0][0] == 1


def fts(cfg, expr):
    return {r[0] for r in q(cfg, "select rowid from mail_fts where mail_fts match ?", expr)}


def test_body_text(built):
    a, ids, cfg = built
    assert fts(cfg, "marmalade") == {ids["plain"]}
    assert fts(cfg, "subject:zeppelin") == {ids["plain"]}
    assert fts(cfg, "kumquat") == {ids["html"]}
    assert not fts(cfg, "hiddenword")               # script content is dropped
    assert fts(cfg, "pineapple") == {ids["alt"]}
    assert not fts(cfg, "onlyhtmlword")             # plain alternative wins
    assert fts(cfg, "heliport AND naive") == {ids["rawcte"]}    # undecoded part, diacritics folded
    assert fts(cfg, "facade AND elevator") == {ids["rawqp"]}
    assert not fts(cfg, "excludedsyncword") and not fts(cfg, "unmappedword")
    assert fts(cfg, "addresses:carol") == {ids["alt"]}


def test_attachments(built):
    a, ids, cfg = built
    rows = q(cfg, "select filename, size, inline from attachment where mailid=? order by partid", ids["atts"])
    assert [r[0] for r in rows] == ["report.pdf", "notes.docx", "sheet.xlsx", "deck.pptx", "bundle.zip",
                                    "fwd.eml", "letter.rtf", "data.csv", "logo.png", "blob.bin"]
    assert all(r[1] > 0 and r[2] == 0 for r in rows)

    def hit(term):
        return {r[0] for r in q(cfg, "select a.filename from att_fts f join attachment_text t on t.id=f.rowid "
                                     "join attachment a on a.content_hash=t.content_hash where att_fts match ?", term)}
    assert hit("gyroscope") == {"report.pdf", "copy-of-report.pdf"}     # one text row, two attachments
    assert q(cfg, "select count(*) from att_fts where att_fts match 'gyroscope'")[0][0] == 1
    assert hit("platypus") == {"notes.docx"}
    assert hit("sprocket") == {"sheet.xlsx"}
    assert hit("ocelot") == {"deck.pptx"}
    assert hit("aardvark") == {"bundle.zip"} and hit("quokka") == {"bundle.zip"}
    assert hit("walrus") == {"fwd.eml"}
    assert hit("tapir") == {"letter.rtf"}
    assert hit("narwhal") == {"data.csv"}
    fails = dict(q(cfg, "select ext, reason from extract_failure"))
    assert fails == {"png": "needs-ocr", "bin": "unsupported-type"}


def test_rerun_does_nothing_and_incremental(tmp_path):
    a, ids = synth.build_sample(str(tmp_path / "arch"))
    cfg = Config(a.config_dict(), str(tmp_path / "set"))
    full = a.source()
    # first run sees only the first 30 messages
    cut = 31
    part = synth.ListSource(full.folders(), [m for m in a.mails if m[0] <= cut],
                            [p for p in a.parts if p[1] <= cut])
    v1 = indexer.build(cfg, source=part, workers=1)
    assert v1["ok"] and v1["index"]["mails"] == cut - 2
    before = os.path.getmtime(cfg.index)
    db = indexer.open_index(cfg.index)
    try:
        assert indexer.load_source(db, cfg, part) == 0
        assert indexer.pass_headers(db, cfg, 1) == 0
        assert indexer.assign_roles(db) == 0
        assert indexer.pass_content(db, cfg, 1) == 0
        assert indexer.finalize(db) == 0
    finally:
        db.close()
    v2 = indexer.build(cfg, source=full, workers=1)
    assert v2["ok"] and v2["index"]["mails"] == len(a.mails) - 2
    assert before <= os.path.getmtime(cfg.index)


def test_resume_after_interrupt(tmp_path):
    a, ids = synth.build_sample(str(tmp_path / "arch"))
    cfg = Config(a.config_dict(), str(tmp_path / "set"))
    db = indexer.open_index(cfg.index)
    indexer.load_source(db, cfg, a.source())
    indexer.pass_headers(db, cfg, 1)
    db.close()                                   # "interrupted" after the header stage
    v = indexer.build(cfg, source=a.source(), workers=2)
    assert v["ok"]


def test_bad_attachment_does_not_stop(tmp_path):
    with pytest.raises(ExtractFailure) as e:
        extract(b"PK\x03\x04 this is not a zip", "broken.docx", None)
    assert e.value.reason.startswith("error:")
    with pytest.raises(ExtractFailure) as e:
        extract(b"x" * 100, "big.txt", "text/plain", dict(max_file_bytes=10))
    assert e.value.reason == "too-large"
    with pytest.raises(ExtractFailure) as e:
        extract(synth.pdf_bytes(""), "scan.pdf", "application/pdf")
    assert e.value.reason == "needs-ocr"
