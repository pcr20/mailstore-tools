"""Build and update the SQLite/FTS5 index of one archive set.

Stages, each resumable and each a no-op when there is nothing to do:
  load      rows for new MAILIDs from the source database (Firebird, temp copy)
  headers   decode each part's header block: type, charset, file name; From/To/Cc
  roles     classify parts as body / attachment / container
  content   body text; attachment sizes; attachment text per distinct hash
  finalize  one FTS row per message (subject, addresses, body)

Logs carry counts only, never message content.
"""
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import time
from multiprocessing import Pool

from . import textutil as T
from .config import Config
from .container import Container
from .crypto import content_key_from_keyfile
from .extract import ExtractFailure, extract, kind_of

TOKENIZE = "unicode61 remove_diacritics 2"

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS folder(folderid INTEGER PRIMARY KEY, name TEXT, top TEXT, path TEXT,
  account TEXT, included INTEGER);
CREATE TABLE IF NOT EXISTS mail(mailid INTEGER PRIMARY KEY, folderid INTEGER, messageid TEXT,
  date TEXT, arcdate TEXT, flags INTEGER, size INTEGER, subject TEXT, fromorto TEXT,
  from_addr TEXT, from_name TEXT, to_addrs TEXT, cc_addrs TEXT, rcpt_text TEXT,
  has_attachments INTEGER DEFAULT 0, state INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS part(partid INTEGER PRIMARY KEY, mailid INTEGER, parentid INTEGER,
  position INTEGER, content_container INTEGER, content_entry INTEGER, content_is_decoded INTEGER,
  content_hash TEXT, header_container INTEGER, header_entry INTEGER,
  ctype TEXT, charset TEXT, cte TEXT, disposition TEXT, filename TEXT, has_cid INTEGER,
  role TEXT, hdr_state INTEGER DEFAULT 0, text_state INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS attachment(partid INTEGER PRIMARY KEY, mailid INTEGER, filename TEXT,
  ctype TEXT, size INTEGER, content_hash TEXT, inline INTEGER);
CREATE TABLE IF NOT EXISTS attachment_text(id INTEGER PRIMARY KEY, content_hash TEXT UNIQUE,
  method TEXT, chars INTEGER);
CREATE TABLE IF NOT EXISTS extract_failure(content_hash TEXT PRIMARY KEY, ctype TEXT, ext TEXT,
  reason TEXT);
CREATE TABLE IF NOT EXISTS part_text(partid INTEGER PRIMARY KEY, mailid INTEGER, text TEXT);
CREATE VIRTUAL TABLE IF NOT EXISTS mail_fts USING fts5(subject, addresses, body, tokenize="%(tok)s");
CREATE VIRTUAL TABLE IF NOT EXISTS att_fts USING fts5(text, tokenize="%(tok)s");
CREATE INDEX IF NOT EXISTS mail_folder ON mail(folderid);
CREATE INDEX IF NOT EXISTS mail_date ON mail(date);
CREATE INDEX IF NOT EXISTS mail_state ON mail(state) WHERE state < 2;
CREATE INDEX IF NOT EXISTS part_mail ON part(mailid);
CREATE INDEX IF NOT EXISTS part_hc ON part(header_container) WHERE hdr_state = 0;
CREATE INDEX IF NOT EXISTS part_cc ON part(content_container);
CREATE INDEX IF NOT EXISTS att_mail ON attachment(mailid);
CREATE INDEX IF NOT EXISTS att_hash ON attachment(content_hash);
CREATE INDEX IF NOT EXISTS part_text_mail ON part_text(mailid);
""" % dict(tok=TOKENIZE)


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def open_index(path):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if not os.path.exists(path):        # the index holds message text: owner-only
        os.close(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600))
    db = sqlite3.connect(path, timeout=120)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA synchronous=NORMAL")
    db.execute("PRAGMA cache_size=-262144")
    db.executescript(SCHEMA)
    db.execute("insert or ignore into meta values('schema', '2')")
    db.commit()
    return db


def get_meta(db, key, default=None):
    r = db.execute("select value from meta where key=?", (key,)).fetchone()
    return json.loads(r[0]) if r else default


def set_meta(db, key, value):
    db.execute("insert or replace into meta values(?,?)", (key, json.dumps(value)))


def hash_key(content_hash, partid):
    return content_hash or "part:%d" % partid


# ---- stage: load ----------------------------------------------------------

def load_source(db, cfg, source):
    """Add rows for MAILIDs above the high-water mark. One transaction."""
    counts = source.counts()
    after = get_meta(db, "max_source_mailid", 0)
    tot = get_meta(db, "source_totals", dict(mails=0, parts=0, mails_in=0, parts_in=0))
    unmatched = []
    with db:
        included = set()
        for fid, name in source.folders():
            top, path, account, inc = cfg.classify(name)
            db.execute("insert or replace into folder values(?,?,?,?,?,?)",
                       (fid, name, top, path, account, int(inc)))
            if inc:
                included.add(fid)
            if account is None:
                unmatched.append(fid)
        keep, n_m, n_mi, hi = set(), 0, 0, after
        batch = []
        for r in source.mails(after):
            n_m += 1
            hi = max(hi, r[0])
            if r[1] in included:
                n_mi += 1
                keep.add(r[0])
                batch.append(r)
                if len(batch) >= 20000:
                    db.executemany("insert into mail(mailid,folderid,messageid,date,arcdate,flags,"
                                   "size,subject,fromorto) values(?,?,?,?,?,?,?,?,?)", batch)
                    batch = []
        db.executemany("insert into mail(mailid,folderid,messageid,date,arcdate,flags,"
                       "size,subject,fromorto) values(?,?,?,?,?,?,?,?,?)", batch)
        n_p, n_pi, batch = 0, 0, []
        if n_m:
            for r in source.parts(after):
                n_p += 1
                if r[1] in keep:
                    n_pi += 1
                    batch.append(r)
                    if len(batch) >= 20000:
                        db.executemany("insert into part(partid,mailid,parentid,position,"
                                       "content_container,content_entry,content_is_decoded,"
                                       "content_hash,header_container,header_entry) "
                                       "values(?,?,?,?,?,?,?,?,?,?)", batch)
                        batch = []
            db.executemany("insert into part(partid,mailid,parentid,position,content_container,"
                           "content_entry,content_is_decoded,content_hash,header_container,"
                           "header_entry) values(?,?,?,?,?,?,?,?,?,?)", batch)
        tot = dict(mails=tot["mails"] + n_m, parts=tot["parts"] + n_p,
                   mails_in=tot["mails_in"] + n_mi, parts_in=tot["parts_in"] + n_pi)
        set_meta(db, "max_source_mailid", hi)
        set_meta(db, "source_totals", tot)
        set_meta(db, "source_counts", counts)
    log("load: source has %d mails, %d parts; new this run %d mails (%d in included folders), "
        "%d parts (%d included)" % (counts["mails"], counts["parts"], n_m, n_mi, n_p, n_pi))
    if unmatched:
        log("load: %d folders match no account and are left out (folder ids %s)"
            % (len(unmatched), unmatched[:20]))
    if tot["mails"] != counts["mails"] or tot["parts"] != counts["parts"]:
        log("load: WARNING rows seen so far (%d mails, %d parts) differ from the source totals"
            % (tot["mails"], tot["parts"]))
    return n_mi


# ---- workers --------------------------------------------------------------

_W = {}


def _init(index_path, data_dir, key, limits):
    _W["db"] = sqlite3.connect("file:%s?mode=ro" % index_path, uri=True, timeout=120)
    _W["dir"] = data_dir
    _W["key"] = key
    _W["lim"] = limits


def _open(n):
    t = time.time()
    with open(os.path.join(_W["dir"], "%d.dat" % n), "rb") as fh:
        data = fh.read()
    return Container(_W["key"], data=data), len(data), time.time() - t


def _work_headers(n):
    rows = _W["db"].execute("select partid, mailid, header_entry, parentid is null from part "
                            "where header_container=? and hdr_state=0", (n,)).fetchall()
    out, mails, bad = [], [], []
    try:
        c, nbytes, _ = _open(n)
    except Exception as ex:
        return n, 0, [], [], [r[0] for r in rows], type(ex).__name__
    for partid, mailid, entry, is_root in rows:
        try:
            raw = c.decode(entry)
            if raw is None:
                bad.append(partid)
                continue
            h = T.parse_part_header(raw)
            out.append((h["ctype"], h["charset"], h["cte"], h["disposition"], h["filename"],
                        int(h["content_id"]), partid))
            if is_root:
                a = T.parse_mail_header(raw)
                mails.append((T.addr_list(a["from"]), " ".join(n for n, _a in a["from"] if n),
                              T.addr_list(a["to"]), T.addr_list(a["cc"]),
                              T.addr_text(a["to"] + a["cc"] + a["bcc"]), mailid))
        except Exception:
            bad.append(partid)
    return n, nbytes, out, mails, bad, None


def _work_content(n):
    db, lim = _W["db"], _W["lim"]
    bodies = db.execute("select partid, mailid, content_entry, content_is_decoded, ctype, charset, "
                        "cte from part where content_container=? and role='body' and text_state=0",
                        (n,)).fetchall()
    atts = db.execute(
        "select a.partid, p.content_entry, p.content_is_decoded, p.cte, a.filename, a.ctype, "
        "a.content_hash, a.size is null, t.partid is not null "
        "from part p join attachment a on a.partid=p.partid "
        "left join todo_hash t on t.partid=a.partid "
        "where p.content_container=? and (a.size is null or t.partid is not null)", (n,)).fetchall()
    res = dict(n=n, bytes=0, texts=[], bad=[], sizes=[], att_text=[], att_fail=[], err=None)
    if not bodies and not atts:
        return res
    try:
        c, res["bytes"], _ = _open(n)
    except Exception as ex:
        res["err"] = type(ex).__name__
        res["bad"] = [r[0] for r in bodies]
        res["sizes"] = [(-1, r[0]) for r in atts if r[7]]
        res["att_fail"] = [(r[6], r[5], T.ext_of(r[4]), "missing-container") for r in atts if r[8]]
        return res
    for partid, mailid, entry, decoded, ctype, charset, cte in bodies:
        try:
            raw = c.decode(entry)
            if raw is None:
                res["bad"].append(partid)
                continue
            if not decoded:
                raw = T.decode_cte(raw, cte)
            res["texts"].append((partid, mailid, T.body_text(raw, ctype, charset, lim["max_body_chars"])))
        except Exception:
            res["bad"].append(partid)
    for partid, entry, decoded, cte, filename, ctype, hkey, need_size, todo in atts:
        try:
            info = c.info(entry)
            if info is None:
                if need_size:
                    res["sizes"].append((-1, partid))
                if todo:
                    res["att_fail"].append((hkey, ctype, T.ext_of(filename), "missing-entry"))
                continue
            plain = info[4] if info[4] is not None else info[0]
            if need_size:
                size = plain if decoded or cte != "base64" else plain * 3 // 4
                res["sizes"].append((size, partid))
            if not todo:
                continue
            if kind_of(filename, ctype) == "image":
                raise ExtractFailure("needs-ocr")
            if plain > lim["max_file_bytes"] * 2:
                raise ExtractFailure("too-large")
            raw = c.decode(entry)
            if not decoded:
                raw = T.decode_cte(raw, cte)
            text, method = extract(raw, filename, ctype, lim)
            res["att_text"].append((hkey, method, text))
        except ExtractFailure as ex:
            res["att_fail"].append((hkey, ctype, T.ext_of(filename), ex.reason))
        except Exception as ex:
            res["att_fail"].append((hkey, ctype, T.ext_of(filename), "error:" + type(ex).__name__))
    return res


def _pool(cfg, workers):
    key = content_key_from_keyfile(cfg.key_file)
    return Pool(workers, _init, (cfg.index, cfg.data_dir, key, cfg.limits))


class _Progress:
    def __init__(self, label, total):
        self.label, self.total, self.t0, self.k, self.bytes, self.last = label, total, time.time(), 0, 0, 0

    def step(self, nbytes, extra=""):
        self.k += 1
        self.bytes += nbytes
        now = time.time()
        if now - self.last >= 30 or self.k == self.total:
            self.last = now
            el = max(now - self.t0, 1e-6)
            log("%s: %d/%d containers, %.1f GB read, %.0f MB/s, %.0f s %s"
                % (self.label, self.k, self.total, self.bytes / 1e9, self.bytes / 1e6 / el, el, extra))


# ---- stage: headers -------------------------------------------------------

def pass_headers(db, cfg, workers):
    with db:
        db.execute("update part set hdr_state=1 where hdr_state=0 and header_container is null")
    todo = [r[0] for r in db.execute("select distinct header_container from part where hdr_state=0 "
                                     "order by 1")]
    if not todo:
        return 0
    log("headers: %d containers to read" % len(todo))
    pr = _Progress("headers", len(todo))
    n_ok = n_bad = 0
    with _pool(cfg, workers) as pool:
        for n, nbytes, out, mails, bad, err in pool.imap_unordered(_work_headers, todo, chunksize=2):
            db.executemany("update part set ctype=?, charset=?, cte=?, disposition=?, filename=?, "
                           "has_cid=?, hdr_state=1 where partid=?", out)
            db.executemany("update mail set from_addr=?, from_name=?, to_addrs=?, cc_addrs=?, rcpt_text=? "
                           "where mailid=?", mails)
            db.executemany("update part set hdr_state=2 where partid=?", [(b,) for b in bad])
            n_ok += len(out)
            n_bad += len(bad)
            if err:
                log("headers: container %d not readable (%s)" % (n, err))
            pr.step(nbytes, "parts %d bad %d" % (n_ok, n_bad))
            if pr.k % 100 == 0:
                db.commit()
    db.commit()
    log("headers: done, %d parsed, %d unreadable" % (n_ok, n_bad))
    return n_ok


# ---- stage: roles ---------------------------------------------------------

def classify_parts(parts):
    """parts: [(partid, parentid, has_content, ctype, disposition, filename, has_cid)]
    -> {partid: (role, inline)}; role in container/body/alt/attachment."""
    parents = {p[1] for p in parts if p[1] is not None}
    roles, groups = {}, {}
    for partid, parentid, has_content, ctype, disp, filename, has_cid in parts:
        if not has_content or partid in parents:
            roles[partid] = ("container", 0)
        elif not (filename or disp == "attachment") and (ctype is None or ctype.startswith("text/")):
            roles[partid] = ("body", 0)
            groups.setdefault(parentid, []).append((partid, ctype))
        else:
            named = bool(filename) or disp == "attachment"
            inline = int(disp != "attachment" and (not named or (bool(has_cid) and
                         (ctype or "").startswith("image/"))))
            roles[partid] = ("attachment", inline)
    for sibs in groups.values():
        if any(ct in (None, "text/plain") for _p, ct in sibs):
            for pid, ct in sibs:
                if ct == "text/html":
                    roles[pid] = ("alt", 0)
    return roles


def assign_roles(db):
    n = db.execute("select count(*) from mail where state=0").fetchone()[0]
    if not n:
        return 0
    log("roles: %d messages to classify" % n)
    cur = db.execute(
        "select p.mailid, p.partid, p.parentid, p.content_container is not null, p.ctype, "
        "p.disposition, p.filename, p.has_cid, p.content_hash from part p join mail m "
        "on m.mailid=p.mailid where m.state=0 order by p.mailid")
    upd, atts, mails = [], [], []

    def flush_mail(mailid, rows):
        roles = classify_parts([r[1:8] for r in rows])
        has = 0
        for r in rows:
            role, inline = roles[r[1]]
            upd.append((role, r[1]))
            if role == "attachment":
                atts.append((r[1], mailid, r[6], r[4], hash_key(r[8], r[1]), inline))
                has = has or (not inline)
        mails.append((int(has), mailid))

    last, rows = None, []
    for r in cur.fetchall() if n < 50000 else cur:
        if r[0] != last and rows:
            flush_mail(last, rows)
            rows = []
        last = r[0]
        rows.append(r)
    if rows:
        flush_mail(last, rows)
    with db:
        db.executemany("update part set role=? where partid=?", upd)
        db.executemany("insert or replace into attachment(partid,mailid,filename,ctype,content_hash,"
                       "inline) values(?,?,?,?,?,?)", atts)
        db.executemany("update mail set has_attachments=?, state=1 where mailid=?", mails)
        db.execute("update mail set state=1 where state=0")     # messages with no parts
    log("roles: done, %d attachment parts" % len(atts))
    return n


# ---- stage: content -------------------------------------------------------

def pass_content(db, cfg, workers):
    pending_hash = ("from attachment a where not exists (select 1 from attachment_text t "
                    "where t.content_hash=a.content_hash) and not exists (select 1 from "
                    "extract_failure f where f.content_hash=a.content_hash)")
    if not (db.execute("select 1 from part where role='body' and text_state=0 limit 1").fetchone()
            or db.execute("select 1 from attachment where size is null limit 1").fetchone()
            or db.execute("select 1 " + pending_hash + " limit 1").fetchone()):
        return 0
    with db:
        db.execute("drop table if exists todo_hash")
        db.execute("create table todo_hash(partid INTEGER PRIMARY KEY)")
        db.execute("insert into todo_hash select min(partid) " + pending_hash + " group by content_hash")
    todo = [r[0] for r in db.execute(
        "select content_container from part where role='body' and text_state=0 "
        "union select p.content_container from part p join attachment a on a.partid=p.partid "
        "where a.size is null "
        "union select p.content_container from part p join todo_hash t on t.partid=p.partid "
        "order by 1") if r[0] is not None]
    if not todo:
        db.execute("drop table if exists todo_hash")
        db.commit()
        return 0
    n_hash = db.execute("select count(*) from todo_hash").fetchone()[0]
    log("content: %d containers to read, %d distinct attachments to extract" % (len(todo), n_hash))
    pr = _Progress("content", len(todo))
    st = dict(bodies=0, bad=0, att_ok=0, att_fail=0)
    with _pool(cfg, workers) as pool:
        for r in pool.imap_unordered(_work_content, todo, chunksize=1):
            db.executemany("insert or replace into part_text values(?,?,?)", r["texts"])
            db.executemany("update part set text_state=1 where partid=?", [(t[0],) for t in r["texts"]])
            db.executemany("update part set text_state=2 where partid=?", [(b,) for b in r["bad"]])
            db.executemany("update attachment set size=? where partid=?", r["sizes"])
            for hkey, method, text in r["att_text"]:
                cur = db.execute("insert or ignore into attachment_text(content_hash,method,chars) "
                                 "values(?,?,?)", (hkey, method, len(text)))
                if cur.rowcount:
                    db.execute("insert into att_fts(rowid,text) values(?,?)", (cur.lastrowid, text))
            db.executemany("insert or ignore into extract_failure values(?,?,?,?)", r["att_fail"])
            st["bodies"] += len(r["texts"])
            st["bad"] += len(r["bad"])
            st["att_ok"] += len(r["att_text"])
            st["att_fail"] += len(r["att_fail"])
            if r["err"]:
                log("content: container %d not readable (%s)" % (r["n"], r["err"]))
            pr.step(r["bytes"], "bodies %(bodies)d bad %(bad)d att-text %(att_ok)d att-none %(att_fail)d" % st)
            if pr.k % 50 == 0:
                db.commit()
    db.execute("drop table if exists todo_hash")
    db.commit()
    log("content: done, %(bodies)d body parts, %(bad)d unreadable, %(att_ok)d attachments with text, "
        "%(att_fail)d without" % st)
    return len(todo)


# ---- stage: finalize ------------------------------------------------------

def finalize(db, optimize=True):
    lo_hi = db.execute("select min(mailid), max(mailid), count(*) from mail where state=1").fetchone()
    if not lo_hi[2]:
        return 0
    log("finalize: %d messages into the full-text index" % lo_hi[2])
    step, done = 20000, 0
    for lo in range(lo_hi[0], lo_hi[1] + 1, step):
        with db:
            cur = db.execute(
                "insert into mail_fts(rowid, subject, addresses, body) "
                "select m.mailid, m.subject, coalesce(m.from_name,'') || ' ' || coalesce(m.from_addr,'') "
                " || ' ' || coalesce(m.rcpt_text,'') || ' ' || coalesce(m.fromorto,''), "
                " (select group_concat(text, char(10)) from "
                "   (select text from part_text t where t.mailid=m.mailid order by t.partid)) "
                "from mail m where m.state=1 and m.mailid between ? and ?", (lo, lo + step - 1))
            done += cur.rowcount
            db.execute("update mail set state=2 where state=1 and mailid between ? and ?",
                       (lo, lo + step - 1))
            db.execute("delete from part_text where mailid between ? and ?", (lo, lo + step - 1))
    if optimize:
        log("finalize: optimising")
        with db:
            db.execute("insert into mail_fts(mail_fts) values('optimize')")
            db.execute("insert into att_fts(att_fts) values('optimize')")
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    log("finalize: done, %d messages" % done)
    return done


# ---- verification and orchestration --------------------------------------

def verify(db):
    """Compare index row counts with what the source reported at load time."""
    tot = get_meta(db, "source_totals", {})
    src = get_meta(db, "source_counts", {})
    got = dict(
        mails=db.execute("select count(*) from mail").fetchone()[0],
        parts=db.execute("select count(*) from part").fetchone()[0],
        fts=db.execute("select count(*) from mail_fts").fetchone()[0],
        pending=db.execute("select count(*) from mail where state<2").fetchone()[0])
    ok = (tot.get("mails") == src.get("mails") and tot.get("parts") == src.get("parts")
          and got["mails"] == tot.get("mails_in") and got["parts"] == tot.get("parts_in")
          and got["fts"] == got["mails"] and got["pending"] == 0)
    return dict(ok=ok, source=src, seen=tot, index=got)


def source_signature(cfg):
    st = os.stat(cfg.fdb_file)
    return [st.st_size, int(st.st_mtime)]


def with_temp_source(cfg, fbclient, tmp_root, fn):
    """Copy the .fdb to local temp, decrypt it there, run fn(source), delete both copies."""
    from .fbdecrypt import decrypt_fdb
    from .source import FirebirdSource
    tmp = tempfile.mkdtemp(prefix="mailarchive-", dir=tmp_root)
    src = None
    try:
        os.chmod(tmp, 0o700)
        enc, plain = os.path.join(tmp, "enc.fdb"), os.path.join(tmp, "plain.fdb")
        t = time.time()
        with open(cfg.fdb_file, "rb") as fi, open(enc, "wb") as fo:
            shutil.copyfileobj(fi, fo, 4 << 20)
        log("source: copied the database to local temp in %.0f s" % (time.time() - t))
        pages = decrypt_fdb(enc, cfg.key_file, plain)
        os.remove(enc)
        log("source: decrypted %d pages" % pages)
        src = FirebirdSource(plain, fbclient)
        return fn(src)
    finally:
        if src is not None:
            src.close()
        shutil.rmtree(tmp, ignore_errors=True)
        log("source: temporary copies deleted" if not os.path.exists(tmp)
            else "source: WARNING could not delete %s" % tmp)


def build(cfg, source=None, workers=None, fbclient=None, tmp_root=None, optimize=True,
          skip_source=False):
    """Run every stage. `source` overrides the Firebird temp-copy path (tests)."""
    workers = workers or max(1, min(8, (os.cpu_count() or 2) - 1))
    db = open_index(cfg.index)
    try:
        if source is not None:
            load_source(db, cfg, source)
        elif not skip_source:
            sig = source_signature(cfg)
            if get_meta(db, "source_signature") == sig:
                log("source: database file unchanged since the last load; nothing new to read")
            else:
                with_temp_source(cfg, fbclient, tmp_root, lambda s: load_source(db, cfg, s))
                set_meta(db, "source_signature", sig)
                db.commit()
        work = pass_headers(db, cfg, workers)
        work += assign_roles(db)
        work += pass_content(db, cfg, workers)
        work += finalize(db, optimize)
        v = verify(db)
        if not work:
            log("nothing to do: the index is up to date")
        log("verify: %s  source=%s seen=%s index=%s" % ("OK" if v["ok"] else "MISMATCH",
            v["source"], v["seen"], v["index"]))
        return v
    finally:
        db.close()


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(prog="mailarchive-build", description=__doc__.split("\n")[0])
    ap.add_argument("config", help="archive-set directory or its config.toml")
    ap.add_argument("--fbclient", help="path to libfbclient.so.2 / fbclient.dll (Firebird 4)")
    ap.add_argument("--tmp", default=None, help="local folder for the temporary .fdb copy")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--skip-source", action="store_true",
                    help="do not read the source database; resume the remaining stages")
    ap.add_argument("--no-optimize", action="store_true")
    a = ap.parse_args(argv)
    cfg = Config.load(a.config)
    v = build(cfg, workers=a.workers, fbclient=a.fbclient, tmp_root=a.tmp,
              optimize=not a.no_optimize, skip_source=a.skip_source)
    return 0 if v["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
