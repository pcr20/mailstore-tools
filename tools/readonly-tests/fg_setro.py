"""Set Firebird hdr_read_only (0x20 in hdr_flags @ offset 42) on a MailStore .fdb.
Backs up the 4096-byte header page first. Usage: script.py <fdb> <logdir> [undo]"""
import sys, os, struct, time
fdb, logdir = sys.argv[1], sys.argv[2]
undo = len(sys.argv) > 3 and sys.argv[3] == 'undo'
log = open(os.path.join(logdir, 'fg_setro_log.txt'), 'a')
def say(m):
    log.write(time.strftime('%Y-%m-%d %H:%M:%S ') + m + '\n'); log.flush(); print(m)
try:
    st = os.stat(fdb); say('file %s size=%d' % (fdb, st.st_size))
    with open(fdb, 'r+b') as f:
        hdr = f.read(4096)
        ps, ods = struct.unpack_from('<HH', hdr, 16)
        plug = hdr[84:116].split(b'\0')[0]
        if hdr[0] != 1 or ps != 4096 or ods != 0x800d or plug != b'DBCRYPT':
            say('ABORT: unexpected header type=%d ps=%d ods=%#x plugin=%r' % (hdr[0], ps, ods, plug)); sys.exit(2)
        bak = os.path.join(logdir, 'FileGroup_header_backup_%s.bin' % time.strftime('%Y%m%d_%H%M%S'))
        open(bak, 'wb').write(hdr); say('header backup -> ' + bak)
        fl = struct.unpack_from('<H', hdr, 42)[0]
        new = (fl & ~0x20) if undo else (fl | 0x20)
        say('hdr_flags %#x -> %#x' % (fl, new))
        if new != fl:
            f.seek(42); f.write(struct.pack('<H', new)); f.flush(); os.fsync(f.fileno())
    with open(fdb, 'rb') as f:
        chk = struct.unpack_from('<H', f.read(64), 42)[0]
    say('VERIFY hdr_flags now %#x  size=%d  %s' % (chk, os.stat(fdb).st_size, 'OK' if chk == new else 'MISMATCH'))
except Exception as e:
    say('ERROR: %r' % (e,)); sys.exit(1)
