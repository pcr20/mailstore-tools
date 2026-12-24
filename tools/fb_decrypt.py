#!/usr/bin/env python3
"""Write a plaintext copy of a MailStore .fdb that stock Firebird 4 opens.

  python tools/fb_decrypt.py <copy-of.fdb> <its.key> <out.fdb>

Always run it on a copy outside the archive folder. The logic lives in
mailarchive/fbdecrypt.py; see docs/linux-stock-firebird.md.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from mailarchive.fbdecrypt import decrypt_fdb  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    n = decrypt_fdb(sys.argv[1], sys.argv[2], sys.argv[3])
    print("decrypted %d crypted pages; header crypt state cleared; wrote %s" % (n, sys.argv[3]))
