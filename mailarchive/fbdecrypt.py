"""Write a plaintext copy of a MailStore .fdb that stock Firebird 4 opens.

Every page whose pag_flags has crypted_page (0x80) is AES-256-ECB over
page[16:]. The copy has those pages decrypted and the header-page crypt state
cleared. The source file is opened read-only and never modified.
"""
import struct

from .crypto import aes_ecb_decrypt, content_key_from_keyfile

CRYPTED = 0x80


def decrypt_fdb(src, keyfile, dst, pages_per_chunk=4096):
    key = content_key_from_keyfile(keyfile)
    n = 0
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        head = fi.read(64)
        ps = struct.unpack_from("<H", head, 16)[0]
        if ps not in (4096, 8192, 16384, 32768):
            raise ValueError("unexpected page size %r" % ps)
        fi.seek(0)
        first = True
        while True:
            buf = bytearray(fi.read(ps * pages_per_chunk))
            if not buf:
                break
            for base in range(0, len(buf) - ps + 1, ps):
                if buf[base + 1] & CRYPTED:
                    buf[base + 16:base + ps] = aes_ecb_decrypt(key, bytes(buf[base + 16:base + ps]))
                    buf[base + 1] &= ~CRYPTED & 0xFF
                    n += 1
            if first:
                first = False
                fl = struct.unpack_from("<H", buf, 42)[0]
                struct.pack_into("<H", buf, 42, fl & ~0x44)   # hdr_encrypted | hdr_crypt_process
                struct.pack_into("<I", buf, 80, 0)             # hdr_crypt_page
                buf[84:84 + 32] = b"\x00" * 32                 # hdr_crypt_plugin
            fo.write(buf)
    return n
