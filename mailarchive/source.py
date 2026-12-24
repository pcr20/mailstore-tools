"""Rows from a MailStoreFileGroup database, for the indexer.

FirebirdSource opens a *decrypted temporary copy* (see fbdecrypt). It must
never be pointed at an archive's own .fdb: a plain attach modifies the file.
"""
import datetime
import os


def _s(v):
    if v is None:
        return None
    if hasattr(v, "read"):
        v = v.read()
    if isinstance(v, (bytes, bytearray)):
        for enc in ("utf-8", "utf-16-le", "latin-1"):
            try:
                return bytes(v).decode(enc)
            except UnicodeDecodeError:
                pass
    return str(v)


def _dt(v):
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.isoformat(sep=" ")
    return None if v is None else str(v)


class FirebirdSource:
    def __init__(self, fdb_path, fbclient=None):
        from firebird.driver import connect, driver_config
        if fbclient:
            driver_config.fb_client_library.value = fbclient
            if os.name == "nt":
                os.environ.setdefault("FIREBIRD", os.path.dirname(fbclient))
        self.con = connect(fdb_path, user="SYSDBA", password="masterkey", charset="UTF8",
                           no_db_triggers=True)

    def close(self):
        try:
            self.con.close()
        except Exception:
            pass

    def _one(self, sql, args=()):
        cur = self.con.cursor()
        cur.execute(sql, args)
        r = cur.fetchone()
        cur.close()
        return r

    def counts(self):
        m = self._one('select count(*), max("MAILID") from "MAIL"')
        p = self._one('select count(*) from "MIMEENTITY"')
        return dict(mails=m[0], max_mailid=m[1] or 0, parts=p[0])

    def folders(self):
        cur = self.con.cursor()
        cur.execute('select "FOLDERID", "NAME" from "FOLDER"')
        rows = [(r[0], _s(r[1])) for r in cur.fetchall()]
        cur.close()
        return rows

    def _iter(self, sql, args, conv):
        cur = self.con.cursor()
        cur.execute(sql, args)
        while True:
            batch = cur.fetchmany(20000)
            if not batch:
                break
            for r in batch:
                yield conv(r)
        cur.close()

    def mails(self, after=0):
        """(mailid, folderid, messageid, date, arcdate, flags, size, subject, fromorto)"""
        return self._iter(
            'select "MAILID","FOLDERID","MESSAGEID","DATE","ARCDATE","FLAGS","SIZE",'
            '"DISPLAYSUBJECT","DISPLAYFROMORTO" from "MAIL" where "MAILID" > ? order by "MAILID"',
            (after,),
            lambda r: (r[0], r[1], _s(r[2]), _dt(r[3]), _dt(r[4]), r[5], r[6], _s(r[7]), _s(r[8])))

    def parts(self, after=0):
        """(partid, mailid, parentid, position, content_container, content_entry,
        content_is_decoded, content_hash, header_container, header_entry)"""
        return self._iter(
            'select "MIMEENTITYID","MAILID","PARENTMIMEENTITYID","POSITION","CONTENTCONTAINER",'
            '"CONTENTENTRY","CONTENTISDECODED","CONTENTHASH","HEADERCONTAINER","HEADERENTRY" '
            'from "MIMEENTITY" where "MAILID" > ?',
            (after,),
            lambda r: (r[0], r[1], r[2], r[3], r[4], r[5], r[6], _s(r[7]), r[8], r[9]))


class ListSource:
    """An in-memory source with the same interface (tests, synthetic data)."""

    def __init__(self, folders, mails, parts):
        self._f, self._m, self._p = list(folders), list(mails), list(parts)

    def close(self):
        pass

    def counts(self):
        return dict(mails=len(self._m), max_mailid=max([m[0] for m in self._m] or [0]),
                    parts=len(self._p))

    def folders(self):
        return list(self._f)

    def mails(self, after=0):
        return iter(sorted(m for m in self._m if m[0] > after))

    def parts(self, after=0):
        return iter(p for p in self._p if p[1] > after)
