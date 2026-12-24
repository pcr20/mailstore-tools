"""Build a small synthetic MailStore-format archive for tests. No real mail."""
import base64
import gzip
import hashlib
import io
import json
import os
import struct
import zipfile
from email.message import EmailMessage

from Crypto.Cipher import AES

from mailarchive.source import ListSource

UNUSED = 0xFFFFFFFFFFFFFFFF
SLOTS = 1023


def _pad(b):
    n = 16 - len(b) % 16
    return b + bytes([n]) * n


def make_keyfile(path, seed=b"synthetic"):
    master = hashlib.sha256(seed + b"m").digest()
    content = hashlib.sha256(seed + b"c").digest()
    salt = hashlib.md5(seed + b"s").digest()
    iv = hashlib.md5(seed + b"i").digest()
    dk = hashlib.pbkdf2_hmac("sha1", master, salt, 1000, 32)
    blob = salt + iv + AES.new(dk, AES.MODE_CBC, iv).encrypt(_pad(salt + content))
    b64 = lambda x: base64.b64encode(x).decode()
    with open(path, "w", encoding="utf-8-sig") as fh:
        json.dump({"version": 2, "keys": {"masterkey": {"mode": "Unprotected", "key": b64(master)},
                                           "encryptionkey": {"mode": "MasterKey", "key": b64(blob)}}}, fh)
    return content


def entry_bytes(key, data, n, compress=True):
    body = gzip.compress(data) if compress else data
    iv = hashlib.md5(b"iv%d" % n + data[:32]).digest()
    ct = AES.new(key, AES.MODE_CBC, iv).encrypt(_pad(body))
    inner = b"MailStoreData" + bytes([4, 1, 1 if compress else 0]) + struct.pack("<q", len(data)) + iv + ct
    return b"\x00" * 8 + b"MSE1" + struct.pack("<Q", len(inner)) + inner


def write_container(path, key, entries):
    """entries: {slot: bytes}"""
    table, blob = [UNUSED] * SLOTS, b""
    for i, slot in enumerate(sorted(entries)):
        table[slot] = len(blob)
        blob += entry_bytes(key, entries[slot], slot, compress=(i % 3 != 2))
    with open(path, "wb") as fh:
        fh.write(b"MailStoreContainer-v1:" + struct.pack("<%dQ" % SLOTS, *table) + blob)


# ---- sample attachment files ---------------------------------------------

def pdf_bytes(text):
    stream = ("BT /F1 12 Tf 72 720 Td (%s) Tj ET" % text).encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
            b"/Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offs)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref)
    return out


def _zip(files):
    bio = io.BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return bio.getvalue()


W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"


def docx_bytes(*paras):
    body = "".join('<w:p><w:r><w:t>%s</w:t></w:r></w:p>' % p for p in paras)
    return _zip({"word/document.xml": '<w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W, body)})


def xlsx_bytes(strings, number="42.5"):
    ss = "".join("<si><t>%s</t></si>" % s for s in strings)
    cells = "".join('<c t="s"><v>%d</v></c>' % i for i in range(len(strings)))
    return _zip({"xl/sharedStrings.xml": '<sst xmlns="%s">%s</sst>' % (S, ss),
                 "xl/worksheets/sheet1.xml": '<worksheet xmlns="%s"><sheetData><row>%s<c><v>%s</v></c>'
                                             '</row></sheetData></worksheet>' % (S, cells, number)})


def pptx_bytes(*lines):
    body = "".join("<a:p><a:r><a:t>%s</a:t></a:r></a:p>" % l for l in lines)
    return _zip({"ppt/slides/slide1.xml": '<p:sld xmlns:p="x" xmlns:a="%s">%s</p:sld>' % (A, body)})


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


# ---- the archive ----------------------------------------------------------

class SynthArchive:
    """Collects messages, then writes Data/<n>.dat, a key file and source rows."""

    def __init__(self, root, per_container=40):
        self.root = root
        self.data_dir = os.path.join(root, "Data")
        os.makedirs(self.data_dir, exist_ok=True)
        self.key_file = os.path.join(self.data_dir, "MailStoreFileGroup.key")
        self.key = make_keyfile(self.key_file)
        self.folders, self.mails, self.parts = {}, [], []
        self._entries = {}          # container -> {slot: bytes}
        self._cur, self._slot, self._per = 1, 0, per_container
        self._partid = 0
        self._hash_ptr = {}

    def _store(self, data):
        if self._slot >= self._per:
            self._cur += 1
            self._slot = 0
        # make the first container use the very last table slot too
        slot = SLOTS - 1 if (self._cur == 1 and self._slot == self._per - 1) else self._slot
        self._entries.setdefault(self._cur, {})[slot] = data
        self._slot += 1
        return self._cur, slot

    def folder(self, name):
        if name not in self.folders:
            self.folders[name] = len(self.folders) + 1
        return self.folders[name]

    def add(self, folder, msg, date="2020-01-02 03:04:05", raw_cte=False):
        """Add an email.message.Message; returns its mail id."""
        mailid = len(self.mails) + 1
        raw = msg.as_bytes()
        self.mails.append((mailid, self.folder(folder), str(msg.get("message-id") or ""), date, date,
                           0, len(raw), str(msg.get("subject") or ""), str(msg.get("from") or "")))

        def walk(part, parent, pos):
            self._partid += 1
            pid = self._partid
            head = part.as_bytes().replace(b"\r\n", b"\n").split(b"\n\n", 1)[0] + b"\n"
            hc, he = self._store(head.replace(b"\n", b"\r\n"))
            cc = ce = h = None
            decoded = 1
            if not part.is_multipart():
                if raw_cte:
                    payload = part.get_payload()
                    data = payload.encode("ascii", "surrogateescape") if isinstance(payload, str) else payload
                    decoded = 0
                else:
                    data = part.get_payload(decode=True) or b""
                h = hashlib.sha1(data).hexdigest()
                if h in self._hash_ptr:
                    cc, ce = self._hash_ptr[h]
                else:
                    cc, ce = self._hash_ptr[h] = self._store(data)
            self.parts.append((pid, mailid, parent, pos, cc, ce, decoded, h, hc, he))
            if part.is_multipart():
                for i, ch in enumerate(part.get_payload()):
                    walk(ch, pid, i)

        walk(msg, None, 0)
        return mailid

    def write(self):
        for n, entries in self._entries.items():
            write_container(os.path.join(self.data_dir, "%d.dat" % n), self.key, entries)

    def source(self):
        return ListSource([(i, n) for n, i in self.folders.items()], self.mails, self.parts)

    def config_dict(self):
        return dict(name="synthetic", data_dir=self.data_dir,
                    exclude_folders=["Sync Issues", "Sync Issues/*"],
                    account=[dict(label="alice", top=r"^alice@example\.org$"),
                             dict(label="work", top=r"^archive20\d\dwork$")])


def message(subject, sender, to, body=None, html=None, cc=None, attachments=(), msgid=None, cte=None):
    m = EmailMessage()
    m["Subject"], m["From"], m["To"] = subject, sender, to
    if cc:
        m["Cc"] = cc
    m["Message-ID"] = msgid or "<%s@synthetic.example>" % hashlib.md5(subject.encode()).hexdigest()[:12]
    if body is not None:
        m.set_content(body, cte=cte) if cte else m.set_content(body)
        if html is not None:
            m.add_alternative(html, subtype="html")
    elif html is not None:
        m.set_content(html, subtype="html")
    for name, ctype, data in attachments:
        main, sub = ctype.split("/", 1)
        m.add_attachment(data, maintype=main, subtype=sub, filename=name)
    return m


def build_sample(root):
    """A fixed sample set used across the test suite."""
    a = SynthArchive(root)
    inbox, sent = "default/alice@example.org/Inbox", "default/alice@example.org/Sent Items"
    work = "default/Archive2019work/Inbox/IT \\/ Building"
    sync = "default/Archive2019work/Sync Issues/Conflicts"
    ids = {}
    ids["plain"] = a.add(inbox, message("Quarterly zeppelin budget", "Bob Builder <bob@example.com>",
                                        "alice@example.org", "The marmalade forecast is attached.\nRegards"),
                         "2019-03-01 10:00:00")
    ids["html"] = a.add(inbox, message("Newsletter", "news@example.net", "alice@example.org",
                                       html="<html><head><style>p{color:red}</style></head><body><p>Fresh "
                                            "<b>kumquat</b> prices</p><script>var x='hiddenword';</script>"
                                            "</body></html>"), "2019-04-01 10:00:00")
    ids["alt"] = a.add(sent, message("Both kinds", "alice@example.org", "Carol <carol@example.com>",
                                     "plain flavour pineapple", html="<p>html flavour pineapple onlyhtmlword</p>",
                                     cc="dave@example.com"), "2020-05-05 09:00:00")
    inner = message("Inner note", "eve@example.com", "bob@example.com", "the nested walrus text")
    ids["atts"] = a.add(inbox, message(
        "Files for you", "bob@example.com", "alice@example.org", "See attached documents.",
        attachments=[("report.pdf", "application/pdf", pdf_bytes("Gyroscope calibration results")),
                     ("notes.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                      docx_bytes("Minutes of the platypus committee", "Second paragraph")),
                     ("sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                      xlsx_bytes(["Widget", "Sprocket quantity"])),
                     ("deck.pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                      pptx_bytes("Roadmap for the ocelot launch")),
                     ("bundle.zip", "application/zip", _zip({"inner/readme.txt": "zipped aardvark memo",
                                                            "inner/n.docx": docx_bytes("deep quokka")})),
                     ("fwd.eml", "application/octet-stream", inner.as_bytes()),
                     ("letter.rtf", "application/rtf", rb"{\rtf1\ansi{\fonttbl{\f0 Arial;}}\f0 Dear tapir,\par bye}"),
                     ("data.csv", "text/csv", b"name,qty\nnarwhal,3\n"),
                     ("logo.png", "image/png", PNG),
                     ("blob.bin", "application/octet-stream", b"\x00\x01\x02\x03" * 10)]),
                        "2021-06-07 08:09:10")
    ids["dup"] = a.add(sent, message("Same file again", "alice@example.org", "bob@example.com", "fwd",
                                     attachments=[("copy-of-report.pdf", "application/pdf",
                                                   pdf_bytes("Gyroscope calibration results"))]),
                       "2021-06-08 08:09:10")
    ids["rawcte"] = a.add(work, message("Building access", "it@work.example", "alice@work.example",
                                        "Door code policy for the heliport — naïve café", cte="base64"),
                          "2019-09-09 12:00:00", raw_cte=True)
    ids["rawqp"] = a.add(work, message("Lift maintenance", "it@work.example", "alice@work.example",
                                       "The façade elevator = broken", cte="quoted-printable"),
                         "2019-09-09 13:00:00", raw_cte=True)
    ids["sync"] = a.add(sync, message("Synchronization Log", "alice@work.example", "alice@work.example",
                                      "excludedsyncword"), "2019-09-10 12:00:00")
    ids["other"] = a.add("default/stranger@example.com/Inbox",
                         message("Unmapped", "x@example.com", "y@example.com", "unmappedword"))
    for i in range(60):
        a.add(inbox, message("Filler %d" % i, "bulk%d@example.com" % (i % 5), "alice@example.org",
                             "filler message number %d lorem ipsum" % i), "2018-01-%02d 00:00:00" % (i % 28 + 1))
    a.write()
    return a, ids
