"""Read MailStore content containers (Data/<n>.dat). Read-only.

  "MailStoreContainer-v1:"(22) | uint64-LE offset table (C slots) | entries
  entry = prefix(8) | "MSE1" | mse1len(u64) | "MailStoreData" | version(1) |
          encFlag(1) | compFlag(1) | plainLen(i64, version>=3) | IV(16) |
          AES-256-CBC ciphertext
  Offsets are relative to the end of the table. An unused slot is all-ones.
  An entry's length comes from mse1len; the next slot is not reliable (the last
  slot has no successor, and slots can be unused).
"""
import os
import struct
import zlib
from collections import OrderedDict

from .crypto import aes_cbc_decrypt

MAGIC = b"MailStoreContainer-v1:"
UNUSED = 0xFFFFFFFFFFFFFFFF
_PROBE = 1 << 20


class ContainerError(Exception):
    pass


def _table(head, total_len):
    """Return (base, offsets) from the first bytes of a container."""
    if head[:22] != MAGIC:
        raise ContainerError("bad container magic")
    if len(head) < 38:
        raise ContainerError("container too short")
    t1 = struct.unpack_from("<Q", head, 30)[0]
    for c in range(1, (len(head) - 34) // 8):
        base = 22 + 8 * c
        if head[base + 8:base + 12] != b"MSE1":
            continue
        if t1 == UNUSED or c == 1:
            return base, struct.unpack_from("<%dQ" % c, head, 22)
        e1 = base + t1
        if e1 + 12 <= len(head):
            if head[e1 + 8:e1 + 12] == b"MSE1":
                return base, struct.unpack_from("<%dQ" % c, head, 22)
        elif e1 + 12 <= total_len:
            # entry 1 lies beyond the probe; accept (the caller re-checks it)
            return base, struct.unpack_from("<%dQ" % c, head, 22)
    raise ContainerError("offset table not found")


class Container:
    """One container, either held in memory or read by seeking.

    Container(key, data=bytes) for bulk passes that read the whole file once;
    Container(key, path=...) for queries that need a few entries.
    """

    def __init__(self, key, data=None, path=None):
        self.key = key
        self._data = data
        self._path = path
        if data is not None:
            self._len = len(data)
            head = data if len(data) <= _PROBE else data[:_PROBE]
        else:
            self._len = os.path.getsize(path)
            with open(path, "rb") as fh:
                head = fh.read(_PROBE)
        self.base, self.off = _table(head, self._len)

    def _read(self, pos, n):
        if self._data is not None:
            return self._data[pos:pos + n]
        with open(self._path, "rb") as fh:
            fh.seek(pos)
            return fh.read(n)

    def __len__(self):
        return len(self.off)

    def info(self, entry):
        """(stored_len, version, enc, comp, plain_len) or None if absent."""
        r = self._locate(entry)
        return None if r is None else r[2:]

    def _locate(self, entry):
        if entry is None or entry < 0 or entry >= len(self.off) or self.off[entry] == UNUSED:
            return None
        a = self.base + self.off[entry]
        h = self._read(a, 60)
        if len(h) < 36 or h[8:12] != b"MSE1":
            return None
        ml = struct.unpack_from("<Q", h, 12)[0]
        if h[20:33] != b"MailStoreData":
            return None
        ver, enc, comp = h[33], h[34], h[35]
        p, plain = 36, None
        if ver >= 3:
            plain = struct.unpack_from("<q", h, 36)[0]
            p = 44
        if a + 20 + ml > self._len:
            raise ContainerError("entry runs past end of container")
        return a + p, a + 20 + ml, ml + 20, ver, enc, comp, plain

    def decode(self, entry):
        """Decoded bytes of an entry, or None if the slot is unused/invalid."""
        r = self._locate(entry)
        if r is None:
            return None
        start, end, _stored, _ver, enc, comp, plain = r
        data = self._read(start, end - start)
        out = data
        if enc:
            iv, body = data[:16], data[16:]
            out = aes_cbc_decrypt(self.key, iv, body[:len(body) // 16 * 16])
        if comp:
            do = zlib.decompressobj(16 + zlib.MAX_WBITS)
            out = do.decompress(out) + do.flush()
        elif enc and plain is None and out and 1 <= out[-1] <= 16:
            out = out[:-out[-1]]
        if plain is not None and plain >= 0:
            out = out[:plain]
        return out


class Archive:
    """Decode (container, entry) pointers against a Data directory."""

    def __init__(self, data_dir, content_key, cache=16):
        self.dir = data_dir
        self.key = content_key
        self._cache = OrderedDict()
        self._max = cache

    def path(self, n):
        return os.path.join(self.dir, "%d.dat" % n)

    def container(self, n):
        c = self._cache.get(n)
        if c is None:
            c = Container(self.key, path=self.path(n))
            self._cache[n] = c
            if len(self._cache) > self._max:
                self._cache.popitem(last=False)
        else:
            self._cache.move_to_end(n)
        return c

    def get(self, container, entry):
        if container is None or entry is None:
            return None
        return self.container(container).decode(entry)
