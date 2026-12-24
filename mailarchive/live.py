"""Live instance on the Windows PC: trigger archiving, refresh the index.

DRAFT, NOT FINALISED. Written and unit-tested on Linux against fakes. The
points marked [W2], [W3], [W4] wait for the results of docs/windows-checklist.md:
  [W2] the real archive command line, whether a window appears, whether the
       process exits by itself and with what exit code
  [W3] which Firebird opens the decrypted copy on the PC
  [W4] how paul-tools registers tools

`[live]` in the set's config.toml:
  exe = 'C:\\...\\MailstoreLup\\MailStoreHomePortable.exe'
  command = '/c archive --id="{id}"'        [W2] arguments; {id} is the profile id
  process_names = ["MailStoreHome.exe", "MailStoreHomePortable.exe"]
  timeout = 1800                            seconds to wait for a run
  temp_dir = 'C:\\Temp\\mailarchive'        must be outside OneDrive
  fbclient = 'C:\\...\\fbclient.dll'        [W3]
  download_dir = 'C:\\Users\\...\\Downloads' where mail_get_attachment saves files

Nothing here writes into the archive folder. Only MailStore does.
"""
import csv
import hashlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import time

from . import indexer
from .config import Config

DEFAULT_PROCESS_NAMES = ("MailStoreHome.exe", "MailStoreHomePortable.exe")


class LiveError(Exception):
    pass


def live_settings(cfg):
    s = dict(exe=None, command='/c archive --id="{id}"', process_names=list(DEFAULT_PROCESS_NAMES),
             timeout=1800, temp_dir=None, fbclient=None, download_dir=None,
             master_fdb=os.path.join(cfg.data_dir, "MailStoreMaster.fdb"),
             master_key=os.path.join(cfg.data_dir, "MailStoreMaster.key"))
    s.update(cfg.raw.get("live", {}))
    return s


def _tasklist():
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=30)
    return r.stdout


def running(settings, tasklist=_tasklist):
    """Names of MailStore processes that are running now."""
    want = {n.lower() for n in settings["process_names"]}
    found = []
    for row in csv.reader(io.StringIO(tasklist())):
        if row and row[0].lower() in want:
            found.append(row[0])
    return found


def check_temp_dir(path):
    """The temporary .fdb copy must not land in a synced folder."""
    p = os.path.abspath(path).lower().replace("/", "\\")
    if "\\onedrive" in p or "\\dropbox" in p or "\\google drive" in p:
        raise LiveError("temp_dir is inside a synced folder: %s" % path)
    return path


def _startupinfo_minimised():
    if sys.platform != "win32":
        return None
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7          # SW_SHOWMINNOACTIVE
    return si


def profiles(cfg, settings=None, tasklist=_tasklist, source_factory=None):
    """Archiving profiles of the instance: [{id, name, connector, type}].

    Reads a temporary decrypted copy of MailStoreMaster.fdb, then deletes it."""
    s = settings or live_settings(cfg)
    if source_factory is None:
        from .fbdecrypt import decrypt_fdb
        from firebird.driver import connect, driver_config
        if running(s, tasklist):
            raise LiveError("MailStore is running; close it before reading the profile list")
        tmp = tempfile.mkdtemp(prefix="mailarchive-", dir=check_temp_dir(s["temp_dir"] or tempfile.gettempdir()))
        try:
            enc, plain = os.path.join(tmp, "enc.fdb"), os.path.join(tmp, "plain.fdb")
            with open(s["master_fdb"], "rb") as fi, open(enc, "wb") as fo:
                shutil.copyfileobj(fi, fo, 4 << 20)
            decrypt_fdb(enc, s["master_key"], plain)
            os.remove(enc)
            if s["fbclient"]:
                driver_config.fb_client_library.value = s["fbclient"]
                os.environ.setdefault("FIREBIRD", os.path.dirname(s["fbclient"]))
            con = connect(plain, user="SYSDBA", password="masterkey", charset="UTF8", no_db_triggers=True)
            try:
                cur = con.cursor()
                cur.execute('select "PROFILEID", "NAME", "CONNECTOR", "TYPE" from "PROFILE" order by 1')
                rows = cur.fetchall()
            finally:
                con.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        rows = source_factory()
    return [dict(id=r[0], name=(r[1] or "").strip(), connector=(r[2] or "").strip(),
                 type=(r[3] or "").strip()) for r in rows]


def resolve_profile(profile, plist):
    """A profile id or (unique, case-insensitive) name -> the profile dict."""
    for p in plist:
        if str(p["id"]) == str(profile).strip():
            return p
    hits = [p for p in plist if p["name"].lower() == str(profile).strip().lower()]
    if len(hits) == 1:
        return hits[0]
    raise LiveError("no profile %r" % profile if not hits else "profile name %r is not unique" % profile)


def archive_run(cfg, profile, timeout=None, settings=None, plist=None, tasklist=_tasklist,
                popen=subprocess.Popen, sleep=time.sleep, clock=time.time):
    """Run one archiving profile and wait for it. Refuses if MailStore is open.

    -> dict(outcome, profile_id, profile_name, exit_code, seconds, window, note)
    outcome: completed | failed | timeout | refused"""
    s = settings or live_settings(cfg)
    timeout = timeout or s["timeout"]
    busy = running(s, tasklist)
    if busy:
        return dict(outcome="refused", note="MailStore is already running (%s). Close it and try again."
                    % ", ".join(sorted(set(busy))))
    if not s["exe"]:
        raise LiveError("[live] exe is not set in the config")
    p = resolve_profile(profile, plist if plist is not None else profiles(cfg, s, tasklist))
    cmd = '"%s" %s' % (s["exe"], s["command"].format(id=p["id"]))
    t0 = clock()
    proc = popen(cmd, startupinfo=_startupinfo_minimised())
    out = dict(profile_id=p["id"], profile_name=p["name"], exit_code=None,
               window="started minimised")           # [W2] say what actually appears
    try:
        out["exit_code"] = proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        out.update(outcome="timeout", seconds=int(clock() - t0),
                   note="Still running after %d s. It was left running; nothing was killed." % timeout)
        return out
    # the portable launcher may exit at once while the real process carries on [W2]
    while running(s, tasklist):
        if clock() - t0 > timeout:
            out.update(outcome="timeout", seconds=int(clock() - t0),
                       note="The launcher exited but MailStore is still running. It was left running.")
            return out
        sleep(2)
    out["seconds"] = int(clock() - t0)
    out["outcome"] = "completed" if out["exit_code"] == 0 else "failed"   # [W2] confirm exit codes
    return out


def refresh_index(cfg, settings=None, tasklist=_tasklist, build=indexer.build):
    """Copy the .fdb to temp outside OneDrive, index new mail, delete the copy."""
    s = settings or live_settings(cfg)
    if running(s, tasklist):
        raise LiveError("MailStore is running; a copy of its database taken now may be inconsistent")
    tmp = check_temp_dir(s["temp_dir"] or tempfile.gettempdir())
    os.makedirs(tmp, exist_ok=True)
    before = indexer_counts(cfg)
    v = build(cfg, fbclient=s["fbclient"], tmp_root=tmp, optimize=False)
    after = indexer_counts(cfg)
    return dict(ok=bool(v["ok"]), new_messages=after - before, messages=after)


def indexer_counts(cfg):
    import sqlite3
    if not os.path.exists(cfg.index):
        return 0
    db = sqlite3.connect("file:%s?mode=ro" % cfg.index, uri=True)
    try:
        return db.execute("select count(*) from mail").fetchone()[0]
    finally:
        db.close()


def archive_fingerprint(data_dir, full_hash=("MailStoreFileGroup.key", "MailStoreMaster.key")):
    """{file: [size, mtime_ns, sha256-or-None]} for the acceptance check that our
    tooling leaves the archive files untouched. Key files are hashed; the large
    files are compared by size and modification time."""
    out = {}
    for name in sorted(os.listdir(data_dir)):
        p = os.path.join(data_dir, name)
        if not os.path.isfile(p):
            continue
        st = os.stat(p)
        digest = None
        if name in full_hash:
            with open(p, "rb") as fh:
                digest = hashlib.sha256(fh.read()).hexdigest()
        out[name] = [st.st_size, st.st_mtime_ns, digest]
    return out
