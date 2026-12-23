"""Windows test: can the hdr_read_only bit be flipped back while Firebird has the DB attached?
Runs ONLY on a temp copy of MailStoreMaster.fdb. Usage: script.py <fbclient.dll> <workdir> <logfile>"""
import os, sys, struct, hashlib, time, traceback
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
def flip(set_):
    with open(P, "r+b") as f:
        f.seek(42); v = struct.unpack("<H", f.read(2))[0]
        n = (v | 0x20) if set_ else (v & ~0x20)
        f.seek(42); f.write(struct.pack("<H", n)); f.flush(); os.fsync(f.fileno())
    return "%#x->%#x" % (v, n)
def attempt(label, fn):
    try: say(label, "OK", fn()); return True
    except Exception as e: say(label, "FAILED", repr(e)); return False
try:
    from firebird.driver import connect, driver_config
    driver_config.fb_client_library.value = fbclient
    say("python", sys.version.split()[0], "| size", os.path.getsize(P))
    h0 = h(); say("orig hash", h0, "flags", flags())
    def q(con):
        cur = con.cursor(); cur.execute('select count(*) from RDB$RELATIONS'); return cur.fetchone()[0]
    say("--- TEST 1: flag set, attach, flip back while attached ---")
    say("set bit", flip(True))
    con = connect(P, user="SYSDBA", password="masterkey", charset="UTF8", no_db_triggers=True)
    say("attached; engine", con.info.engine_version, "| relations", q(con))
    attempt("read file while attached:", lambda: len(open(P, "rb").read(64)))
    back = attempt("FLIP BACK WHILE ATTACHED:", lambda: flip(False))
    attempt("query after flip attempt:", lambda: q(con))
    con.close(); say("detached; flags", flags())
    if not back: say("flip back after detach", flip(False))
    say("hash == orig:", h() == h0)
    say("--- TEST 2 (control): no flag, plain attach - does Firebird write to the file? ---")
    con = connect(P, user="SYSDBA", password="masterkey", charset="UTF8", no_db_triggers=True)
    say("attached read-write; relations", q(con))
    attempt("write-open file while attached RW:", lambda: flip(False))
    con.close()
    say("hash == orig after plain RW attach:", h() == h0)
    say("DONE")
except Exception:
    say("ERROR", traceback.format_exc())
