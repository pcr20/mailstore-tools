# Building the index of an archive set

The indexer (`mailarchive/indexer.py`) turns one MailStore Home archive into a
SQLite database with full-text search over subjects, addresses, message bodies
and attachment text. Queries then need only that index, the `.dat` containers
and the key file ([cli.md](cli.md)).

## An archive set

One directory on **local disk** holding:

- `config.toml`, which names the archive's `Data` folder and maps folders to
  accounts;
- `index.sqlite`, written by the build (mode 0600: it contains message text).

```toml
name = "historic"
data_dir = "/mnt/archive/Mailstore/Data"
exclude_folders = ["Sync Issues", "Sync Issues/*"]

[[account]]
label = "paul"
top = '^someone@example\.com$'

[[account]]
label = "cmr"
top = '^archive20\d\dcmr$'
```

Folder names in the archive are `default/<top>/<path>`. `top` is a regular
expression matched against all of `<top>`, ignoring case. `exclude_folders` are
glob patterns matched against `<path>`, ignoring case. A folder whose `<top>`
matches no account is reported and left out. Optional keys: `key_file`,
`fdb_file`, `index`, `serve_accounts` (limit what queries return) and a
`[limits]` table.

The real config contains mailbox addresses, so it lives outside the
repository.

## Running a build

```
python -m mailarchive <set> build --fbclient <libfbclient.so.2 | fbclient.dll> --tmp <local temp dir>
```

Firebird 4 is needed for this step only. On Ubuntu without `sudo`:

```
tools/setup-firebird-nosudo.sh ~/fb4        # apt-get download + dpkg -x, nothing installed
. ~/fb4/env.sh
python -m mailarchive ~/mail-archive/historic build --fbclient "$FBCLIENT" --tmp /var/tmp
```

`pdftotext` (poppler-utils) is used for PDFs when it is on the PATH, `pypdf`
otherwise.

## What the build does

| Stage | Does |
|--|--|
| source | copies `MailStoreFileGroup.fdb` to a private folder under `--tmp`, decrypts the copy, reads rows for `MAILID`s above the highest already indexed, deletes both copies |
| headers | decodes each part's header block: MIME type, charset, file name; From/To/Cc |
| roles | classifies parts as body, attachment or container |
| content | body text (HTML converted when there is no plain part); attachment sizes; attachment text once per distinct `CONTENTHASH` |
| finalize | one full-text row per message; optimises the index |
| verify | checks row counts against what the source reported |

Rules it keeps:

- It never opens the archive's own `.fdb` and never writes into the archive
  folder. The archive is opened read-only throughout.
- **Incremental and resumable.** Every stage records what it has done, so a
  second run does only what is new, and an interrupted run carries on. If the
  `.fdb` has the same size and time as at the last load, it is not even copied.
- A bad attachment never stops the build. Each file has a size limit (64 MB)
  and a time limit (60 s); what yields no text is recorded in
  `extract_failure` with a reason: `needs-ocr` (images, PDFs without a text
  layer), `unsupported-type`, `encrypted`, `too-large`, `timeout`, `empty`,
  `error:<kind>`.
- The log has counts and timings only.

The archive stores no plain-text copies of parts and no header strings
([discovery](discovery-2026-12-23.md)), so all text is decoded from the
containers. The index stores that text, which is what makes snippets and
`attachment-text` instant.

## Schema

| Table | Holds |
|--|--|
| `folder` | name, `top`, `path`, `account`, `included` |
| `mail` | ids, dates, size, subject, `from_addr`, `from_name`, `to_addrs`, `cc_addrs`, `has_attachments` |
| `part` | one row per MIME part: container pointers, type, charset, transfer encoding, file name, `role` |
| `attachment` | one row per attachment part: `mailid`, part id, file name, MIME type, size, `content_hash`, `inline` |
| `mail_fts` | FTS5 over subject, addresses and body; one row per message |
| `attachment_text`, `att_fts` | extracted text and its FTS5 index, one row per distinct `content_hash` |
| `extract_failure` | hash, type, extension, reason |
| `meta` | high-water `MAILID`, source row counts |

Messages in excluded or unmapped folders are not in the index at all.

## The historic set: result of the full build

Run on 2026-12-24 on the Ubuntu box (8 cores, 7 worker processes), reading the
archive over the CIFS mount of `O:`. Counts only.

| | |
|--|--:|
| Source rows (`SELECT COUNT(*)`) | 714,245 messages, 2,280,205 parts |
| Rows read by the indexer | 714,245 messages, 2,280,205 parts |
| In included folders (indexed) | 556,548 messages, 1,806,422 parts |
| Left out: `Sync Issues` folders (17 folders) | 157,697 messages, 473,783 parts |
| Folders matching no account | 0 |
| Messages in the full-text index | 556,548 |
| Part headers that could not be read | 6 |
| Body parts indexed / unreadable | 561,057 / 0 |
| Body text | 2.19 billion characters |
| Messages with attachments (not counting inline images) | 48,530 |
| Attachment parts / of those not inline / distinct files | 231,179 / 100,093 / 82,867 |
| Distinct files with text | 33,865 (558 million characters) |
| Distinct files without text | 49,002 |
| `index.sqlite` | 5.1 GB |

The index row counts equal the source counts for the included folders, and the
rows read equal the source totals (`verify: OK`). A second run reported
"nothing to do" in 4 seconds without copying the database.

Time: 16 minutes in all.

| Stage | Time | Notes |
|--|--:|--|
| source (copy, decrypt, load rows) | 1.5 min | 952 MB copied in 8 s |
| headers | 4.6 min | 27.8 GB read at 101 MB/s |
| roles | 0.2 min | |
| content | 6.7 min | 33.4 GB read at 83 MB/s |
| finalize and optimise | 2.7 min | |

Text by extractor (distinct files): PDF 17,084; docx 5,354; doc 3,354; text
2,004; xlsx 1,426; pptx 1,054; attached email 1,043; winmail.dat 741; zip 453;
RTF 450; xls 410; HTML 367; ppt 92; OpenDocument 29; Outlook .msg 4.

No text (distinct files): `needs-ocr` 44,100 (images 41,805; PDFs without a
text layer 2,295); `empty` 3,377 (3,082 of them `winmail.dat` files carrying
only formatting); `unsupported-type` 1,318 (video, audio, 7z, CAD and similar);
PDF errors 112; damaged or unreadable Office files 87; encrypted 5; too large 3.

The archive's listing was unchanged afterwards (5,664 files in `Data`, none
modified), and the temporary database copies were deleted.

Not yet done from the spec's acceptance list: finding ten hand-picked messages
by body text and by attachment text. That needs search terms from Paul.
