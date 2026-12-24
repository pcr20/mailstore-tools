"""Plain text from attachment bytes. No OCR.

extract(data, filename, ctype, limits) returns (text, method) or raises
ExtractFailure(reason). Reasons are short fixed strings (no content):
  needs-ocr, unsupported-type, too-large, timeout, encrypted, empty, error:<Type>
"""
import io
import os
import re
import shutil
import signal
import struct
import subprocess
import zipfile
from contextlib import contextmanager
from xml.etree import ElementTree as ET

from . import textutil as T

IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "bmp", "tif", "tiff", "heic", "webp", "emf", "wmf", "ico"}
TEXT_EXT = {"txt", "csv", "tsv", "log", "md", "json", "xml", "ics", "vcf", "ini", "cfg", "yaml",
            "yml", "py", "c", "h", "cpp", "hpp", "m", "js", "css", "sql", "sh", "bat", "tex",
            "java", "cs", "asc", "srt", "eml_txt"}
HTML_EXT = {"htm", "html", "xhtml", "mht"}
DEFAULT_LIMITS = dict(max_file_bytes=64 << 20, max_text_chars=2_000_000, timeout=60,
                      zip_depth=3, zip_members=500, zip_total_bytes=200 << 20)


class ExtractFailure(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


class _Timeout(BaseException):
    pass


@contextmanager
def time_limit(seconds):
    """Interrupt pure-Python work after `seconds` (POSIX main thread only)."""
    if not seconds or not hasattr(signal, "setitimer"):
        yield
        return
    def _raise(_s, _f):
        raise _Timeout()
    try:
        old = signal.signal(signal.SIGALRM, _raise)
    except ValueError:      # not in the main thread
        yield
        return
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old)


def kind_of(filename, ctype, data=b""):
    ext = T.ext_of(filename)
    ct = (ctype or "").lower()
    head = data[:8]
    if head.startswith(b"%PDF") or ext == "pdf" or ct == "application/pdf":
        return "pdf"
    if ext in IMAGE_EXT or ct.startswith("image/"):
        return "image"
    if ext == "dat" and ("tnef" in ct or (filename or "").lower().startswith("winmail")) \
            or ct in ("application/ms-tnef", "application/vnd.ms-tnef") \
            or head[:4] == b"\x78\x9f\x3e\x22":
        return "tnef"
    if ext in ("docx", "docm", "dotx"):
        return "docx"
    if ext in ("xlsx", "xlsm", "xltx"):
        return "xlsx"
    if ext in ("pptx", "pptm", "ppsx"):
        return "pptx"
    if ext in ("odt", "ods", "odp"):
        return "odf"
    if ext in ("doc", "dot"):
        return "rtf" if head.startswith(b"{\\rtf") else ("docx" if head[:2] == b"PK" else "doc")
    if ext == "xls":
        return "xlsx" if head[:2] == b"PK" else "xls"
    if ext in ("ppt", "pps"):
        return "ppt"
    if ext == "rtf" or ct in ("application/rtf", "text/rtf"):
        return "rtf"
    if ext == "msg":
        return "msg"
    if ext == "eml" or ct == "message/rfc822":
        return "eml"
    if ext == "zip" or ct in ("application/zip", "application/x-zip-compressed"):
        return "zip"
    if ext in HTML_EXT or ct == "text/html":
        return "html"
    if ext in TEXT_EXT or ct.startswith("text/"):
        return "text"
    if ct.startswith("video/") or ct.startswith("audio/"):
        return "media"
    if head[:2] == b"PK" and ct.startswith("application/vnd.openxmlformats"):
        return {"w": "docx", "s": "xlsx", "p": "pptx"}.get(ct.split("officedocument.")[-1][:1], "none")
    return "none"


def extract(data, filename=None, ctype=None, limits=None, _depth=0):
    lim = dict(DEFAULT_LIMITS)
    lim.update(limits or {})
    if len(data) > lim["max_file_bytes"]:
        raise ExtractFailure("too-large")
    kind = kind_of(filename, ctype, data)
    if kind == "image":
        raise ExtractFailure("needs-ocr")
    if kind in ("none", "media"):
        raise ExtractFailure("unsupported-type")
    fn = _HANDLERS[kind]
    try:
        if _depth == 0:
            with time_limit(lim["timeout"]):
                text = fn(data, lim, _depth)
        else:
            text = fn(data, lim, _depth)
    except _Timeout:
        raise ExtractFailure("timeout")
    except ExtractFailure:
        raise
    except subprocess.TimeoutExpired:
        raise ExtractFailure("timeout")
    except MemoryError:
        raise ExtractFailure("too-large")
    except Exception as ex:
        raise ExtractFailure("error:" + type(ex).__name__)
    text = T.tidy(text or "")
    if not text:
        raise ExtractFailure("needs-ocr" if kind == "pdf" else "empty")
    return text[:lim["max_text_chars"]], kind


# ---- individual formats ---------------------------------------------------

_PDFTOTEXT = shutil.which("pdftotext")


def _pdf(data, lim, _d):
    if _PDFTOTEXT:
        r = subprocess.run([_PDFTOTEXT, "-q", "-enc", "UTF-8", "-", "-"], input=data,
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=lim["timeout"])
        if r.returncode == 3 or b"Incorrect password" in r.stderr:
            raise ExtractFailure("encrypted")
        if r.returncode != 0 and not r.stdout.strip():
            raise ExtractFailure("error:pdftotext")
        text = r.stdout.decode("utf-8", "replace").replace("\f", "\n")
    else:
        from pypdf import PdfReader
        rd = PdfReader(io.BytesIO(data))
        if rd.is_encrypted:
            try:
                rd.decrypt("")
            except Exception:
                raise ExtractFailure("encrypted")
        out, n = [], 0
        for page in rd.pages:
            t = page.extract_text() or ""
            out.append(t)
            n += len(t)
            if n > lim["max_text_chars"]:
                break
        text = "\n".join(out)
    if len(re.sub(r"\s", "", text)) < 20:
        raise ExtractFailure("needs-ocr")
    return text


def _xml_text(xml, para_tags=("p",), cap=None):
    """Concatenate text nodes; newline after each paragraph-like element."""
    out, n = [], 0
    for ev, el in ET.iterparse(io.BytesIO(xml), events=("end",)):
        tag = el.tag.rsplit("}", 1)[-1]
        if tag in ("t", "span", "v") and el.text:
            out.append(el.text)
            n += len(el.text)
        elif tag == "tab":
            out.append("\t")
        if tag in para_tags:
            out.append("\n")
        if cap and n > cap:
            break
    return "".join(out)


def _zip_open(data, lim):
    z = zipfile.ZipFile(io.BytesIO(data))
    if any(i.flag_bits & 1 for i in z.infolist()):
        raise ExtractFailure("encrypted")
    return z


def _zread(z, info, lim):
    if info.file_size > lim["max_file_bytes"]:
        raise ExtractFailure("too-large")
    return z.read(info)


def _docx(data, lim, _d):
    z = _zip_open(data, lim)
    names = [i for i in z.infolist() if re.match(
        r"word/(document|footnotes|endnotes|comments|header\d*|footer\d*)\.xml$", i.filename)]
    names.sort(key=lambda i: (i.filename != "word/document.xml", i.filename))
    return "\n".join(_xml_text(_zread(z, i, lim), ("p",), lim["max_text_chars"]) for i in names)


def _xlsx(data, lim, _d):
    z = _zip_open(data, lim)
    by = {i.filename: i for i in z.infolist()}
    shared = []
    if "xl/sharedStrings.xml" in by:
        cur = []
        for ev, el in ET.iterparse(io.BytesIO(_zread(z, by["xl/sharedStrings.xml"], lim)), events=("end",)):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "t" and el.text:
                cur.append(el.text)
            elif tag == "si":
                shared.append("".join(cur))
                cur = []
                el.clear()
    out, n = [], 0
    sheets = sorted((i for i in z.infolist() if re.match(r"xl/worksheets/sheet\d+\.xml$", i.filename)),
                    key=lambda i: int(re.search(r"(\d+)\.xml$", i.filename).group(1)))
    for info in sheets:
        row = []
        for ev, el in ET.iterparse(io.BytesIO(_zread(z, info, lim)), events=("end",)):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "c":
                t = el.get("t")
                v = None
                for ch in el:
                    ctag = ch.tag.rsplit("}", 1)[-1]
                    if ctag == "v":
                        v = ch.text
                    elif ctag == "is":
                        v = "".join(x.text or "" for x in ch.iter() if x.tag.endswith("}t"))
                if v is not None:
                    if t == "s":
                        try:
                            v = shared[int(v)]
                        except (ValueError, IndexError):
                            v = ""
                    if v:
                        row.append(v)
                        n += len(v)
            elif tag == "row":
                if row:
                    out.append("\t".join(row))
                row = []
                el.clear()
                if n > lim["max_text_chars"]:
                    break
        if n > lim["max_text_chars"]:
            break
    return "\n".join(out)


def _pptx(data, lim, _d):
    z = _zip_open(data, lim)
    def num(i):
        return int(re.search(r"(\d+)\.xml$", i.filename).group(1))
    slides = sorted((i for i in z.infolist() if re.match(r"ppt/slides/slide\d+\.xml$", i.filename)), key=num)
    notes = sorted((i for i in z.infolist() if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", i.filename)), key=num)
    return "\n".join(_xml_text(_zread(z, i, lim), ("p",), lim["max_text_chars"]) for i in slides + notes)


def _odf(data, lim, _d):
    z = _zip_open(data, lim)
    return _xml_text(_zread(z, z.getinfo("content.xml"), lim), ("p", "h", "table-row"), lim["max_text_chars"])


def _doc(data, lim, _d):
    """Word 97-2003: text through the piece table."""
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        wd = ole.openstream("WordDocument").read()
        flags = struct.unpack_from("<H", wd, 0x0A)[0]
        if flags & 0x0100:
            raise ExtractFailure("encrypted")
        tname = "1Table" if flags & 0x0200 else "0Table"
        table = ole.openstream(tname).read()
        fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x01A2)
        clx = table[fc_clx:fc_clx + lcb_clx]
        ccp_text = struct.unpack_from("<I", wd, 0x004C)[0]
        p = 0
        while p < len(clx) and clx[p] == 1:              # Prc blocks
            p += 3 + struct.unpack_from("<H", clx, p + 1)[0]
        if p >= len(clx) or clx[p] != 2:
            raise ExtractFailure("error:doc-clx")
        lcb = struct.unpack_from("<I", clx, p + 1)[0]
        plc = clx[p + 5:p + 5 + lcb]
        n = (lcb - 4) // 12
        cps = struct.unpack_from("<%dI" % (n + 1), plc, 0)
        out = []
        for i in range(n):
            fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * i + 2)[0]
            count = cps[i + 1] - cps[i]
            if cps[i] >= ccp_text and ccp_text:
                break
            if fc & 0x40000000:
                start = (fc & 0x3FFFFFFF) // 2
                out.append(wd[start:start + count].decode("cp1252", "replace"))
            else:
                out.append(wd[fc:fc + 2 * count].decode("utf-16-le", "replace"))
        s = "".join(out)
    finally:
        ole.close()
    s = re.sub(r"\x13[^\x14\x15]*\x14", "", s)           # field codes
    s = re.sub(r"[\x07\x0b\x0c\r]", "\n", s)
    return re.sub(r"[\x00-\x08\x0e-\x1f]", "", s)


def _xls(data, lim, _d):
    import xlrd
    try:
        wb = xlrd.open_workbook(file_contents=data, on_demand=True, logfile=io.StringIO())
    except xlrd.XLRDError as ex:
        if "encrypt" in str(ex).lower():
            raise ExtractFailure("encrypted")
        raise
    out, n = [], 0
    for name in wb.sheet_names():
        sh = wb.sheet_by_name(name)
        out.append(name)
        for r in range(sh.nrows):
            vals = []
            for c in sh.row(r):
                if c.ctype == xlrd.XL_CELL_TEXT and c.value:
                    vals.append(c.value)
                elif c.ctype == xlrd.XL_CELL_NUMBER:
                    vals.append("%g" % c.value)
            if vals:
                line = "\t".join(vals)
                out.append(line)
                n += len(line)
        wb.unload_sheet(name)
        if n > lim["max_text_chars"]:
            break
    return "\n".join(out)


def _ppt(data, lim, _d):
    """PowerPoint 97-2003: TextCharsAtom (0x0FA0), TextBytesAtom (0x0FA8), CString (0x0FBA)."""
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        d = ole.openstream("PowerPoint Document").read()
    finally:
        ole.close()
    out = []

    def walk(p, end, depth):
        while p + 8 <= end:
            ver, typ, ln = struct.unpack_from("<HHI", d, p)
            body = p + 8
            if body + ln > end:
                break
            if ver & 0x0F == 0x0F and depth < 12:
                walk(body, body + ln, depth + 1)
            elif typ in (0x0FA0, 0x0FBA):
                out.append(d[body:body + ln].decode("utf-16-le", "replace"))
            elif typ == 0x0FA8:
                out.append(d[body:body + ln].decode("cp1252", "replace"))
            p = body + ln

    walk(0, len(d), 0)
    return "\n".join(s.replace("\r", "\n").replace("\x0b", "\n") for s in out)


_RTF_DEST = re.compile(r"\\\*|fonttbl|colortbl|stylesheet|info|pict|themedata|datastore|"
                       r"latentstyles|listtable|listoverridetable|rsidtbl|generator|xmlnstbl|"
                       r"object|objdata|fldinst|header|footer")


def _rtf(data, lim, _d):
    s = data.decode("cp1252", "replace")
    out, stack, skip = [], [], 0
    i, n = 0, len(s)
    tok = re.compile(r"\\([a-zA-Z]+)(-?\d+)? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|([^\\{}]+)")
    uc_skip = 0
    for m in tok.finditer(s):
        word, arg, hexch, sym, brace, text = m.groups()
        if brace == "{":
            stack.append(skip)
            nxt = s[m.end():m.end() + 24]
            mm = re.match(r"\\(\*|[a-zA-Z]+)", nxt)
            if mm and _RTF_DEST.fullmatch(mm.group(1) if mm.group(1) != "*" else "\\*"):
                skip = 1
        elif brace == "}":
            skip = stack.pop() if stack else 0
        elif skip:
            continue
        elif word:
            if word in ("par", "line", "row", "sect", "page"):
                out.append("\n")
            elif word in ("tab", "cell"):
                out.append("\t")
            elif word == "u" and arg:
                cp = int(arg)
                out.append(chr(cp + 65536 if cp < 0 else cp))
                uc_skip = 1
            elif word == "bin" and arg:
                pass
        elif hexch:
            if uc_skip:
                uc_skip = 0
            else:
                out.append(bytes([int(hexch, 16)]).decode("cp1252", "replace"))
        elif sym:
            if sym in "\\{}":
                out.append(sym)
            elif sym == "~":
                out.append(" ")
        elif text:
            t = text.replace("\r", "").replace("\n", "")
            if uc_skip and t:
                t = t[1:]
                uc_skip = 0
            out.append(t)
    return "".join(out)


def _text(data, lim, _d):
    return T.to_str(data[:lim["max_text_chars"] * 4])


def _html(data, lim, _d):
    return T.html_to_text(T.to_str(data[:lim["max_text_chars"] * 8]))


def _sub(data, name, ctype, lim, depth):
    """Text of an inner file, or '' if it yields none."""
    if depth >= lim["zip_depth"]:
        return ""
    try:
        return extract(data, name, ctype, lim, depth + 1)[0]
    except ExtractFailure:
        return ""


def _join(items):
    return "\n\n".join("[%s]\n%s" % (name or "attachment", text) for name, text in items if text)


def _zip(data, lim, depth):
    z = _zip_open(data, lim)
    items, total = [], 0
    for info in z.infolist()[:lim["zip_members"]]:
        if info.is_dir():
            continue
        total += info.file_size
        if total > lim["zip_total_bytes"]:
            break
        if info.file_size > lim["max_file_bytes"]:
            continue
        items.append((info.filename, _sub(z.read(info), os.path.basename(info.filename), None, lim, depth)))
    names = "\n".join(i.filename for i in z.infolist()[:lim["zip_members"]])
    return names + "\n\n" + _join(items)


def _eml(data, lim, depth):
    import email
    from email import policy
    msg = email.message_from_bytes(data, policy=policy.compat32)
    out = []
    for h in ("subject", "from", "to", "cc", "date"):
        if msg.get(h):
            out.append("%s: %s" % (h.capitalize(), T._dec(msg.get(h))))
    plain, htmls, items = [], [], []
    for part in msg.walk():
        if part.is_multipart():
            continue
        payload = part.get_payload(decode=True) or b""
        name = part.get_filename()
        name = T._dec(name) if name else None
        ct = part.get_content_type()
        if name or part.get_content_disposition() == "attachment":
            items.append((name, _sub(payload, name, ct, lim, depth)))
        elif ct == "text/plain":
            plain.append(T.to_str(payload, part.get_content_charset()))
        elif ct == "text/html":
            htmls.append(T.html_to_text(T.to_str(payload, part.get_content_charset())))
    out.extend(plain or htmls)
    return "\n".join(out) + "\n\n" + _join(items)


def _msg(data, lim, depth):
    """Outlook .msg: subject, body and attachments from the OLE property streams."""
    import olefile
    ole = olefile.OleFileIO(io.BytesIO(data))
    try:
        def prop(prefix, tag):
            for suffix, enc in (("001F", "utf-16-le"), ("001E", "cp1252")):
                name = prefix + ["__substg1.0_%s%s" % (tag, suffix)]
                if ole.exists(name):
                    return ole.openstream(name).read().decode(enc, "replace")
            return ""
        out = [prop([], "0037"), prop([], "0C1A"), prop([], "0E04"), prop([], "1000")]
        items = []
        for entry in ole.listdir(streams=False, storages=True):
            if len(entry) == 1 and entry[0].startswith("__attach_version1.0_"):
                name = prop(entry, "3707") or prop(entry, "3704")
                dn = entry + ["__substg1.0_37010102"]
                if ole.exists(dn):
                    items.append((name, _sub(ole.openstream(dn).read(), name, None, lim, depth)))
    finally:
        ole.close()
    return "\n".join(x for x in out if x) + "\n\n" + _join(items)


def _tnef(data, lim, depth):
    import logging
    logging.getLogger("tnefparse").setLevel(logging.CRITICAL)
    from tnefparse import TNEF
    t = TNEF(data, do_checksum=False)
    out, items = [], []
    body = getattr(t, "body", None)
    if body:
        out.append(T.to_str(body) if isinstance(body, bytes) else str(body))
    elif getattr(t, "htmlbody", None):
        hb = t.htmlbody
        out.append(T.html_to_text(T.to_str(hb) if isinstance(hb, bytes) else str(hb)))
    for a in t.attachments:
        try:
            name = a.long_filename() or a.name
        except Exception:
            name = None
        if isinstance(name, bytes):
            name = T.to_str(name)
        items.append((name, _sub(a.data or b"", name, None, lim, depth)))
    return "\n".join(out) + "\n\n" + _join(items)


def tnef_members(data):
    """[(name, bytes)] inside a winmail.dat, for the reader."""
    from tnefparse import TNEF
    t = TNEF(data, do_checksum=False)
    out = []
    for a in t.attachments:
        name = a.long_filename() or a.name
        out.append((T.to_str(name) if isinstance(name, bytes) else name, a.data or b""))
    return out


_HANDLERS = dict(pdf=_pdf, docx=_docx, xlsx=_xlsx, pptx=_pptx, odf=_odf, doc=_doc, xls=_xls,
                 ppt=_ppt, rtf=_rtf, text=_text, html=_html, zip=_zip, eml=_eml, msg=_msg,
                 tnef=_tnef)
