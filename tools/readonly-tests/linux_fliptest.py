"""Linux test: set hdr_read_only, attach, clear the bit while Firebird is still attached.
Reconstructed from the script run on 2026-11-15 (paths made arguments).
Usage: FIREBIRD=/opt/firebird python3 linux_fliptest.py <writable copy of a MailStore .fdb, .key beside it>"""
import os, sys, struct, hashlib
import firebird.driver as fb
P = sys.argv[1]
fb.driver_config.fb_client_library.value = os.path.join(os.environ['FIREBIRD'], 'lib', 'libfbclient.so')
def h(): return hashlib.sha256(open(P, 'rb').read()).hexdigest()[:16]
def flag(set_):
    with open(P, 'r+b') as f:
        f.seek(42); v = struct.unpack('<H', f.read(2))[0]; n = (v | 0x20) if set_ else (v & ~0x20)
        f.seek(42); f.write(struct.pack('<H', n)); f.flush(); os.fsync(f.fileno())
    return hex(v), hex(n)
h0 = h(); print('orig hash', h0)
print('set', flag(True))
con = fb.connect(P, user='SYSDBA')
print('flip back while attached', flag(False), 'hash==orig:', h() == h0)
cur = con.cursor()
cur.execute('select count(*) from MAIL'); print('MAIL', cur.fetchone())
cur.execute('select count(*) from MIMEENTITY'); print('PARTS', cur.fetchone())
con.commit()
con2 = fb.connect(P, user='SYSDBA'); c2 = con2.cursor(); c2.execute('select count(*) from FOLDER'); print('2nd attach same process', c2.fetchone()); con2.close()
con.close()
print('after close hash==orig:', h() == h0)
