"""Header parsing and text conversion shared by the indexer and the reader."""
import base64
import binascii
import html
import quopri
import re
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesHeaderParser
from email.utils import getaddresses

_hp = BytesHeaderParser(policy=policy.compat32)
_EXT = re.compile(r"\.([A-Za-z0-9]{1,8})\s*$")


def _dec(v):
    if v is None:
        return None
    try:
        return str(make_header(decode_header(str(v))))
    except Exception:
        return str(v)


def parse_part_header(raw):
    """Fields of one MIME part's header block."""
    m = _hp.parsebytes(raw or b"", headersonly=True)
    try:
        ctype = m.get_content_type() if m.get("content-type") else None
    except Exception:
        ctype = None
    try:
        disp = m.get_content_disposition()
    except Exception:
        disp = None
    try:
        charset = m.get_content_charset()
    except Exception:
        charset = None
    try:
        fn = m.get_filename()
        fn = _dec(fn) if fn else None
    except Exception:
        fn = None
    if fn:
        fn = fn.replace("\r", "").replace("\n", "").replace("\x00", "").strip()[:255] or None
    cte = str(m.get("content-transfer-encoding") or "").strip().lower()[:20] or None
    return dict(ctype=ctype, disposition=disp, charset=charset and str(charset)[:40],
                filename=fn, cte=cte, content_id=bool(m.get("content-id")))


def _addrs(m, name):
    try:
        vals = [_dec(v) for v in m.get_all(name, [])]
        return [(n.strip(), a.strip().lower()) for n, a in getaddresses(vals) if a or n]
    except Exception:
        return []


def parse_mail_header(raw):
    """From/To/Cc of a message's top-level header block."""
    m = _hp.parsebytes(raw or b"", headersonly=True)
    out = {}
    for key, name in (("from", "from"), ("to", "to"), ("cc", "cc"), ("bcc", "bcc")):
        out[key] = _addrs(m, name)
    return out


def addr_list(pairs):
    return ", ".join(a for _n, a in pairs if a)


def addr_text(pairs):
    return " ".join(("%s %s" % (n, a)).strip() for n, a in pairs)


def ext_of(filename):
    m = _EXT.search(filename or "")
    return m.group(1).lower() if m else ""


def decode_cte(data, cte):
    """Undo a content-transfer-encoding for parts stored undecoded."""
    if cte == "base64":
        try:
            return base64.b64decode(data, validate=False)
        except (binascii.Error, ValueError):
            return base64.b64decode(re.sub(rb"[^A-Za-z0-9+/]", b"", data) + b"===")
    if cte == "quoted-printable":
        return quopri.decodestring(data)
    return data


def to_str(data, charset=None):
    for cs in (charset, "utf-8"):
        if not cs:
            continue
        try:
            return data.decode(cs)
        except (LookupError, UnicodeDecodeError, ValueError):
            pass
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    return data.decode("cp1252", "replace")


_DROP = re.compile(r"(?is)<(script|style|head|title)\b.*?</\1\s*>|<!--.*?-->")
_BLOCK = re.compile(r"(?i)<\s*/?\s*(br|p|div|tr|li|h[1-6]|table|blockquote|hr|pre)\b[^>]*>")
_TAG = re.compile(r"(?s)<[^>]*>")
_WS = re.compile(r"[ \t\r\f\v\u00a0]+")
_NL = re.compile(r"\n\s*\n\s*")


def html_to_text(s):
    s = _DROP.sub(" ", s)
    s = _BLOCK.sub("\n", s)
    s = html.unescape(_TAG.sub(" ", s))
    return tidy(s)


def tidy(s):
    s = s.replace("\x00", "")
    s = _WS.sub(" ", s)
    s = _NL.sub("\n\n", s)
    return s.strip()


def body_text(data, ctype, charset, limit=None):
    s = to_str(data, charset)
    if ctype == "text/html" or (ctype is None and "<html" in s[:2000].lower()):
        s = html_to_text(s)
    else:
        s = tidy(s)
    return s[:limit] if limit else s
