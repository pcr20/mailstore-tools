"""Windows test: Firebird vs a READ-ONLY file (file attribute), with and without the header
read-only flag. Runs ONLY on a temp copy of MailStoreMaster.fdb.
Usage: script.py <fbclient.dll> <workdir> <logfile>"""
import os, sys, struct, hashlib, time, traceback, stat, ctypes
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "pylib"))
os.environ.setdefault("PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION", "python")
fbclient, work, logf = sys.argv[1:4]
os.environ["FIREBIRD"] = os.path.dirname(fbclient)
P = os.path.join(work, "MailStoreMaster.fdb")
L = open(logf, "w")
def say(*a):
    m = " ".join(str(x) for x in a); L.write(time.strftime("%H:%M:%S ") + m + "\n"); L.flush(); print(m)
def h(): return hashlib.sha256(open(P, "rb").read()).hexdigest()[:16]
def flags(): return hex(struct.unpack_from("<H", open(P, "rb").read(64), 42)[0])
def ro(on): os.chmod(P, stat.S_IREAD if on else stat.S_IREAD | stat.S_IWRITE)
def flip(set_):
    with open(P, "r+b") as f:
        f.seek(42); v = struct.unpack("<H", f.read(2))[0]
        n = (v | 0x20) if set_ else (v & ~0x20)
        f.seek(42); f.write(struct.pack("<H", n)); f.flush(); os.fsync(f.fileno())
    return "%#x->%#x" % (v, n)
def win_write_open():
    # ask for write access while offering every share mode: fails only if the holder denies writers
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    hnd = k.CreateFileW(P, 0x40000000, 0x7, None, 3, 0, None)   # GENERIC_WRITE, share R|W|D, OPEN_EXISTING
    if hnd in (None, ctypes.c_void_p(-1).value):
        return "DENIED winerror=%d" % ctypes.get_last_error()
    k.CloseHandle(ctypes.c_void_p(hnd)); return "ALLOWED"
def attach_and_query(label):
    from firebird.driver import connect
    try:
        con = connect(P, user="SYSDBA", password="masterkey", charset="UTF8", no_db_triggers=True)
    except Exception as e:
        say(label, "ATTACH FAILED:", str(e).replace("\n", " | ")[:300]); return
    try:
        cur = con.cursor(); cur.execute('select count(*) from RDB$RELATIONS')
        say(label, "ATTACH OK; relations", cur.fetchone()[0])
        try:
            cur.execute("select MON$READ_ONLY from MON$DATABASE"); say(label, "MON$READ_ONLY =", cur.fetchone()[0])
        except Exception as e: say(label, "mon query failed", repr(e)[:120])
        say(label, "other process write-open while attached:", win_write_open())
    finally:
        con.close()
try:
    from firebird.driver import driver_config
    driver_config.fb_client_library.value = fbclient
    h0 = h(); say("orig hash", h0, "flags", flags())
    say("--- A: file attribute READ-ONLY, header flag CLEAR ---")
    ro(True); attach_and_query("A:"); say("A: hash == orig:", h() == h0)
    say("--- B: file attribute READ-ONLY, header flag SET ---")
    ro(False); say("B: set bit", flip(True)); h1 = h(); ro(True)
    attach_and_query("B:"); say("B: file unchanged by session:", h() == h1)
    say("--- C: file WRITABLE, header flag SET (reference) ---")
    ro(False); attach_and_query("C:"); say("C: file unchanged by session:", h() == h1)
    say("restore bit", flip(False), "| hash == orig:", h() == h0)
    say("DONE")
except Exception:
    say("ERROR", traceback.format_exc())
finally:
    try: ro(False)
    except Exception: pass
