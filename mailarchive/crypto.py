"""Key unwrap and AES primitives for MailStore Home archives (read side).

content key = DecryptAES(masterKey, encryptionKey) from the FileGroup .key
  blob = salt(16) | iv(16) | AES-CBC-PKCS7(salt | plaintext)
  aesKey = PBKDF2-HMAC-SHA1(masterKey, salt, 1000, 32)

Uses pycryptodome when present, Windows CNG through ctypes otherwise.
"""
import base64
import hashlib
import json
import sys

try:
    from Crypto.Cipher import AES as _AES
except ImportError:  # pragma: no cover - exercised on Windows without wheels
    _AES = None


def aes_cbc_decrypt(key, iv, ct):
    if _AES is not None:
        return _AES.new(key, _AES.MODE_CBC, iv).decrypt(ct)
    if sys.platform == "win32":
        return _cng(key, iv, ct, "ChainingModeCBC")
    raise RuntimeError("no AES backend: install pycryptodome")


def aes_ecb_decrypt(key, ct):
    if _AES is not None:
        return _AES.new(key, _AES.MODE_ECB).decrypt(ct)
    if sys.platform == "win32":
        return _cng(key, None, ct, "ChainingModeECB")
    raise RuntimeError("no AES backend: install pycryptodome")


def _cng(key, iv, ct, mode_name):  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes
    bcrypt = ctypes.WinDLL("bcrypt.dll")
    alg = ctypes.c_void_p()
    if bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), ctypes.c_wchar_p("AES"), None, 0):
        raise OSError("BCryptOpenAlgorithmProvider failed")
    try:
        mode = ctypes.create_unicode_buffer(mode_name)
        bcrypt.BCryptSetProperty(alg, ctypes.c_wchar_p("ChainingMode"),
                                 ctypes.cast(mode, ctypes.POINTER(ctypes.c_ubyte)),
                                 (len(mode.value) + 1) * 2, 0)
        hkey = ctypes.c_void_p()
        kb = (ctypes.c_ubyte * len(key)).from_buffer_copy(key)
        if bcrypt.BCryptGenerateSymmetricKey(alg, ctypes.byref(hkey), None, 0, kb, len(key), 0):
            raise OSError("BCryptGenerateSymmetricKey failed")
        try:
            ivb, ivlen = None, 0
            if iv is not None:
                ivb = (ctypes.c_ubyte * len(iv)).from_buffer_copy(iv)
                ivlen = len(iv)
            inb = (ctypes.c_ubyte * len(ct)).from_buffer_copy(ct)
            out = (ctypes.c_ubyte * len(ct))()
            res = wintypes.ULONG(0)
            if bcrypt.BCryptDecrypt(hkey, inb, len(ct), None, ivb, ivlen, out, len(ct),
                                    ctypes.byref(res), 0):
                raise OSError("BCryptDecrypt failed")
            return bytes(out[:res.value])
        finally:
            bcrypt.BCryptDestroyKey(hkey)
    finally:
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def unwrap(key, blob):
    """MailStore's DecryptAES(key, blob)."""
    salt, iv, ct = blob[:16], blob[16:32], blob[32:]
    dk = hashlib.pbkdf2_hmac("sha1", key, salt, 1000, 32)
    pt = aes_cbc_decrypt(dk, iv, ct[:len(ct) // 16 * 16])
    if pt and 1 <= pt[-1] <= 16 and pt[-pt[-1]:] == bytes([pt[-1]]) * pt[-1]:
        pt = pt[:-pt[-1]]
    if pt[:16] != salt:
        raise ValueError("key file: salt check failed")
    return pt[16:]


def content_key_from_keyfile(path):
    """The AES-256 key that decrypts both the .fdb pages and the containers."""
    with open(path, encoding="utf-8-sig") as fh:
        k = json.load(fh)
    mk = base64.b64decode(k["keys"]["masterkey"]["key"])
    ek = base64.b64decode(k["keys"]["encryptionkey"]["key"])
    return unwrap(mk, ek)[:32]
