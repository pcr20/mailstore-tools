"""Read-only query API over one archive set. Used by the CLI and both MCP front ends.

Everything here opens the SQLite index read-only and the .dat containers
read-only. Nothing is written anywhere.
"""
import base64
import quopri
import re
import sqlite3
import threading

from . import textutil as T
from .config import Config
from .container import Archive
from .crypto import content_key_from_keyfile
from .extract import ExtractFailure, extract

SCOPES = ("subject", "body", "attachment")
_MARK = ("\u00ab", "\u00bb")


class NotFound(Exception):
    pass


def _fts_fallback(q):
    toks = [t.replace('"', "") for t in q.split()]
    return " ".join('"%s"' % t for t in toks if t)


class ArchiveSet:
    def __init__(self, cfg):
        self.cfg = Config.load(cfg) if isinstance(cfg, str) else cfg
        self.name = self.cfg.name
        self._arc = None
        self._lock = threading.Lock()

    # ---- plumbing ----
    def _db(self):
        db = sqlite3.connect("file:%s?mode=ro" % self.cfg.index, uri=True, timeout=30)
        db.row_factory = sqlite3.Row
        return db

    def _archive(self):
        with self._lock:
            if self._arc is None:
                self._arc = Archive(self.cfg.data_dir, content_key_from_keyfile(self.cfg.key_file))
            return self._arc

    def _get(self, container, entry):
        with self._lock_arc():
            return self._arc.get(container, entry)

    def _lock_arc(self):
        self._archive()
        return self._lock

    def _served(self, alias="f"):
        acc = self.cfg.serve_accounts
        if acc is None:
            return "", []
        return " AND %s.account IN (%s)" % (alias, ",".join("?" * len(acc))), list(acc)

    def _mail(self, db, mail_id):
        sv, sp = self._served()
        r = db.execute("select m.*, f.account, f.top, f.path from mail m join folder f "
                       "on f.folderid=m.folderid where m.mailid=?" + sv, [mail_id] + sp).fetchone()
        if r is None:
            raise NotFound("no message %s" % mail_id)
        return r

    @staticmethod
    def _summary(r):
        return dict(mail_id=r["mailid"], date=r["date"], subject=r["subject"],
                    **{"from": (("%s <%s>" % (r["from_name"], r["from_addr"])) if r["from_name"]
                                else r["from_addr"]) or r["fromorto"]},
                    to=r["to_addrs"], cc=r["cc_addrs"], account=r["account"],
                    folder=r["path"], has_attachments=bool(r["has_attachments"]), size=r["size"])

    def _content(self, p):
        """Decoded bytes of a leaf part (transfer encoding undone)."""
        raw = self._get(p["content_container"], p["content_entry"])
        if raw is None:
            raise NotFound("part content is missing from its container")
        if not p["content_is_decoded"]:
            raw = T.decode_cte(raw, p["cte"])
        return raw

    # ---- search ----
    def search(self, query=None, account=None, folder=None, date_from=None, date_to=None,
               sender=None, recipient=None, has_attachment=None, scope=SCOPES, limit=20,
               offset=0, sort="relevance"):
        """Full-text search. `query` uses FTS5 syntax (words, "phrases", AND/OR/NOT,
        prefix*); text that is not valid FTS5 is searched as plain words.
        Returns {"hits": [...], "has_more": bool}; one hit per message."""
        if isinstance(scope, str):
            scope = [s.strip() for s in scope.split(",")]
        scope = [s for s in scope if s in SCOPES] or list(SCOPES)
        limit = max(1, min(int(limit), 200))
        offset = max(0, int(offset))
        where, params = self._served()
        if account:
            where += " AND f.account = ?"
            params.append(account)
        if folder:
            where += " AND (f.top || '/' || f.path) LIKE ?"
            params.append("%" + folder + "%")
        if date_from:
            where += " AND m.date >= ?"
            params.append(str(date_from))
        if date_to:
            d = str(date_to)
            where += " AND m.date <= ?"
            params.append(d + " 23:59:59.999" if len(d) <= 10 else d)
        if sender:
            where += " AND (m.from_addr LIKE ? OR m.from_name LIKE ?)"
            params += ["%" + sender + "%"] * 2
        if recipient:
            where += " AND (m.to_addrs LIKE ? OR m.cc_addrs LIKE ? OR m.rcpt_text LIKE ?)"
            params += ["%" + recipient + "%"] * 3
        if has_attachment is not None:
            where += " AND m.has_attachments = ?"
            params.append(1 if has_attachment else 0)
        cols = ("m.mailid, m.date, m.subject, m.from_addr, m.from_name, m.fromorto, m.to_addrs, "
                "m.cc_addrs, m.has_attachments, m.size, f.account, f.path")
        order = "m.date DESC" if sort == "date" else "rank"
        n = limit + offset + 1
        query = (query or "").strip()
        db = self._db()
        try:
            if not query:
                rows = db.execute("select %s from mail m join folder f on f.folderid=m.folderid "
                                  "where 1=1%s order by m.date desc limit ? offset ?" % (cols, where),
                                  params + [limit + 1, offset]).fetchall()
                hits = [dict(self._summary(r), matched=[], snippet=None) for r in rows]
                return dict(hits=hits[:limit], has_more=len(hits) > limit)

            def run(q):
                found = {}
                mcols = [c for c in ("subject", "body") if c in scope]
                if len(mcols) == 2:
                    mcols.append("addresses")       # names and addresses, for a full search
                if mcols:
                    expr = "{%s} : (%s)" % (" ".join(mcols), q)
                    sql = ("select %s, bm25(mail_fts, 5.0, 0.5, 1.0) as rank, "
                           "snippet(mail_fts, 0, ?, ?, ' … ', 16) as s_subj, "
                           "snippet(mail_fts, 2, ?, ?, ' … ', 28) as s_body "
                           "from mail_fts join mail m on m.mailid=mail_fts.rowid "
                           "join folder f on f.folderid=m.folderid where mail_fts match ?%s "
                           "order by %s limit ?" % (cols, where, order))
                    for r in db.execute(sql, [*_MARK, *_MARK, expr] + params + [n]):
                        h = dict(self._summary(r), matched=[], snippet=None, rank=r["rank"])
                        if "body" in mcols and _MARK[0] in (r["s_body"] or ""):
                            h["matched"].append("body")
                            h["snippet"] = r["s_body"]
                        if "subject" in mcols and _MARK[0] in (r["s_subj"] or ""):
                            h["matched"].insert(0, "subject")
                            h["snippet"] = h["snippet"] or r["s_subj"]
                        if not h["matched"]:
                            h["matched"].append("address")
                        found[r["mailid"]] = h
                if "attachment" in scope:
                    sql = ("select %s, a.filename, a.partid, bm25(att_fts) as rank, "
                           "snippet(att_fts, 0, ?, ?, ' … ', 28) as s_att "
                           "from att_fts join attachment_text t on t.id=att_fts.rowid "
                           "join attachment a on a.content_hash=t.content_hash "
                           "join mail m on m.mailid=a.mailid join folder f on f.folderid=m.folderid "
                           "where att_fts match ?%s order by %s" % (cols, where, order))
                    fresh = 0       # one file can sit in many messages: count messages, not rows
                    for r in db.execute(sql, [*_MARK, q] + params):
                        h = found.get(r["mailid"])
                        if h is None:
                            if fresh >= n:
                                break
                            fresh += 1
                            h = found[r["mailid"]] = dict(self._summary(r), matched=[], snippet=None,
                                                          rank=r["rank"])
                        elif "attachment" in h["matched"]:
                            continue
                        h["matched"].append("attachment")
                        h["attachment_name"] = r["filename"]
                        h["attachment_id"] = r["partid"]
                        h["snippet"] = h["snippet"] or r["s_att"]
                        h["rank"] = min(h["rank"], r["rank"])
                return list(found.values())

            try:
                hits = run(query)
            except sqlite3.OperationalError:
                hits = run(_fts_fallback(query))
            if sort == "date":
                hits.sort(key=lambda h: h["date"] or "", reverse=True)
            else:
                hits.sort(key=lambda h: h["rank"])
            page = hits[offset:offset + limit]
            for h in page:
                h.pop("rank", None)
            return dict(hits=page, has_more=len(hits) > offset + limit)
        finally:
            db.close()

    # ---- messages ----
    def _parts(self, db, mail_id):
        return db.execute("select * from part where mailid=? order by partid", (mail_id,)).fetchall()

    def _attachments(self, db, mail_id):
        rows = db.execute(
            "select a.partid, a.filename, a.ctype, a.size, a.inline, a.content_hash, "
            "t.chars, x.reason from attachment a "
            "left join attachment_text t on t.content_hash=a.content_hash "
            "left join extract_failure x on x.content_hash=a.content_hash "
            "where a.mailid=? order by a.partid", (mail_id,)).fetchall()
        return [dict(attachment_id=r["partid"], filename=r["filename"], mime_type=r["ctype"],
                     size=r["size"], inline=bool(r["inline"]), text_chars=r["chars"],
                     text_status="ok" if r["chars"] is not None else (r["reason"] or "not-extracted"))
                for r in rows]

    def get_message(self, mail_id, part="text", max_chars=20000):
        """part: "text" (plain body), "html", "headers" or "all"."""
        if part not in ("text", "html", "headers", "all"):
            raise ValueError("part must be text, html, headers or all")
        db = self._db()
        try:
            m = self._mail(db, mail_id)
            parts = self._parts(db, mail_id)
            out = self._summary(m)
            out["part"] = part

            def clip(s):
                s = s or ""
                out["total_chars"] = out.get("total_chars", 0) + len(s)
                if max_chars is not None and len(s) > max_chars:
                    out["truncated"] = True
                    return s[:max_chars]
                return s

            def headers():
                root = next((p for p in parts if p["parentid"] is None), None)
                if root is None or root["header_container"] is None:
                    return ""
                raw = self._get(root["header_container"], root["header_entry"])
                return T.to_str(raw or b"").replace("\r\n", "\n")

            def text():
                use = [p for p in parts if p["role"] == "body"] or [p for p in parts if p["role"] == "alt"]
                chunks = []
                for p in use:
                    try:
                        chunks.append(T.body_text(self._content(p), p["ctype"], p["charset"]))
                    except NotFound:
                        pass
                return "\n\n".join(c for c in chunks if c)

            def html():
                chunks = []
                for p in parts:
                    if p["ctype"] == "text/html" and p["role"] in ("body", "alt"):
                        try:
                            chunks.append(T.to_str(self._content(p), p["charset"]))
                        except NotFound:
                            pass
                return "\n".join(chunks)

            out["truncated"] = False
            if part == "text":
                out["text"] = clip(text())
            elif part == "html":
                out["html"] = clip(html())
            elif part == "headers":
                out["headers"] = clip(headers())
            else:
                out["headers"] = clip(headers())
                out["text"] = clip(text())
            out["attachments"] = self._attachments(db, mail_id)
            return out
        finally:
            db.close()

    def list_attachments(self, mail_id):
        db = self._db()
        try:
            self._mail(db, mail_id)
            return self._attachments(db, mail_id)
        finally:
            db.close()

    def _att(self, db, mail_id, attachment_id):
        self._mail(db, mail_id)
        r = db.execute("select p.*, a.filename as a_name, a.ctype as a_ctype, a.content_hash as a_hash "
                       "from attachment a join part p on p.partid=a.partid "
                       "where a.mailid=? and a.partid=?", (mail_id, attachment_id)).fetchone()
        if r is None:
            raise NotFound("message %s has no attachment %s" % (mail_id, attachment_id))
        return r

    def get_attachment(self, mail_id, attachment_id):
        """-> dict(filename, mime_type, data=bytes)."""
        db = self._db()
        try:
            r = self._att(db, mail_id, attachment_id)
        finally:
            db.close()
        return dict(filename=r["a_name"] or "attachment-%d" % attachment_id,
                    mime_type=r["a_ctype"] or "application/octet-stream", data=self._content(r))

    def get_attachment_text(self, mail_id, attachment_id, max_chars=20000):
        db = self._db()
        try:
            r = self._att(db, mail_id, attachment_id)
            row = db.execute("select f.text, t.method from attachment_text t join att_fts f "
                             "on f.rowid=t.id where t.content_hash=?", (r["a_hash"],)).fetchone()
            fail = db.execute("select reason from extract_failure where content_hash=?",
                              (r["a_hash"],)).fetchone()
        finally:
            db.close()
        out = dict(mail_id=mail_id, attachment_id=attachment_id, filename=r["a_name"],
                   mime_type=r["a_ctype"], truncated=False)
        if row is not None:
            text, out["status"] = row["text"], "ok"
        elif fail is not None:
            text, out["status"] = "", fail["reason"]
        else:
            try:
                text, _ = extract(self._content(r), r["a_name"], r["a_ctype"], self.cfg.limits)
                out["status"] = "ok"
            except ExtractFailure as ex:
                text, out["status"] = "", ex.reason
        out["total_chars"] = len(text)
        if max_chars is not None and len(text) > max_chars:
            text, out["truncated"] = text[:max_chars], True
        out["text"] = text
        return out

    def export_eml(self, mail_id):
        """The message as RFC 822 bytes, rebuilt from its stored parts."""
        db = self._db()
        try:
            self._mail(db, mail_id)
            parts = self._parts(db, mail_id)
        finally:
            db.close()
        kids = {}
        for p in parts:
            kids.setdefault(p["parentid"], []).append(p)
        for v in kids.values():
            v.sort(key=lambda p: (p["position"] or 0, p["partid"]))
        roots = kids.get(None) or kids.get(0) or []
        if not roots:
            raise NotFound("message %s has no stored parts" % mail_id)

        def render(p):
            hdr = b""
            if p["header_container"] is not None:
                hdr = self._get(p["header_container"], p["header_entry"]) or b""
            if hdr and not hdr.endswith(b"\n"):
                hdr += b"\r\n"
            ch = kids.get(p["partid"], [])
            if ch:
                m = re.search(rb'boundary\s*=\s*"?([^";\r\n]+)"?', hdr, re.I)
                b = m.group(1).strip() if m else b"=_mailarchive_boundary_"
                body = b"".join(b"--" + b + b"\r\n" + render(k) + b"\r\n" for k in ch)
                return hdr + b"\r\n" + body + b"--" + b + b"--\r\n"
            data = b""
            if p["content_container"] is not None:
                data = self._get(p["content_container"], p["content_entry"]) or b""
                if p["content_is_decoded"]:
                    if p["cte"] == "base64":
                        data = base64.encodebytes(data).replace(b"\n", b"\r\n")
                    elif p["cte"] == "quoted-printable":
                        data = quopri.encodestring(data).replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            return hdr + b"\r\n" + data

        return render(roots[0])

    # ---- overview ----
    def list_accounts(self):
        sv, sp = self._served()
        db = self._db()
        try:
            rows = db.execute(
                "select f.account, count(distinct f.folderid) folders, count(m.mailid) messages, "
                "min(m.date) first, max(m.date) last from folder f left join mail m "
                "on m.folderid=f.folderid where f.included=1%s group by f.account order by 1" % sv,
                sp).fetchall()
            return [dict(account=r["account"], folders=r["folders"], messages=r["messages"],
                         date_from=(r["first"] or "")[:10], date_to=(r["last"] or "")[:10])
                    for r in rows]
        finally:
            db.close()

    def list_folders(self, account=None):
        sv, sp = self._served()
        db = self._db()
        try:
            rows = db.execute(
                "select f.account, f.top, f.path, count(m.mailid) n from folder f left join mail m "
                "on m.folderid=f.folderid where f.included=1%s%s group by f.folderid "
                "order by f.account, f.top, f.path" % (sv, " AND f.account=?" if account else ""),
                sp + ([account] if account else [])).fetchall()
            return [dict(account=r["account"], folder=r["path"], group=r["top"], messages=r["n"])
                    for r in rows]
        finally:
            db.close()

    def stats(self):
        db = self._db()
        try:
            one = lambda q: db.execute(q).fetchone()[0]
            return dict(
                name=self.name,
                messages=one("select count(*) from mail"),
                parts=one("select count(*) from part"),
                attachments=one("select count(*) from attachment where inline=0"),
                attachments_with_text=one("select count(*) from attachment a join attachment_text t "
                                          "on t.content_hash=a.content_hash"),
                distinct_files_with_text=one("select count(*) from attachment_text"),
                distinct_files_without_text=one("select count(*) from extract_failure"),
                date_from=(one("select min(date) from mail") or "")[:10],
                date_to=(one("select max(date) from mail") or "")[:10],
                last_archived=(one("select max(arcdate) from mail") or "")[:10],
                accounts=self.list_accounts())
        finally:
            db.close()

    def failures(self):
        """Counts of attachments with no text, by reason and extension."""
        db = self._db()
        try:
            return [dict(reason=r[0], ext=r[1], files=r[2]) for r in db.execute(
                "select reason, ext, count(*) from extract_failure group by 1, 2 order by 3 desc")]
        finally:
            db.close()
