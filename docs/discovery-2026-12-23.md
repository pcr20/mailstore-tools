# Phase 0 discovery: retired `Mailstore` archive, 2026-12-23

Results of `SPEC-mail-archive-mcp.md` section 4 for the steps that can be done
from the Ubuntu box (1, 2, 3, 4, 7). The **[Windows]** steps (5, 6, 8 and the
`MailstoreLup` folder list) are in `windows-checklist.md` and are not done.

This file holds counts and folder names only. Mailbox folders that are named
after an email address are shown by account label.

## 0. How it was run

- Archive read from the CIFS mount of `O:` on the Ubuntu box
  (`.../work/Mailstore/`, share `Documents` on the NAS). Nothing was written to
  it; its file listing and timestamps were the same after the run.
- `MailStoreFileGroup.fdb` (952 MB) and its key were copied to a private folder
  under `/var/tmp` on local disk, decrypted there with `tools/fb_decrypt.py`
  (222,812 encrypted pages), queried, and the whole folder deleted at the end.
- Firebird: the Ubuntu 26.04 packages `firebird4.0-server-core`, `libfbclient2`
  and their libraries (4.0.6) were fetched with `apt-get download` and unpacked
  into a scratch folder with `dpkg -x`. Nothing was installed and no `sudo` was
  used. The embedded engine opened the decrypted copy with a two-line
  `firebird.conf` (`Providers = Engine13`).
- Python: system Python 3.14 has no `pip`; a `uv` virtualenv held
  `pycryptodome` and `firebird-driver`.

## 1. Source database

| | |
|--|--|
| `MAIL` rows | 714,245 (`MAILID` 1 to 714,248) |
| `MIMEENTITY` rows | 2,280,205 |
| `FOLDER` rows | 238 (none empty) |
| `FOLDERCMB`, `MAILTAG` | 0 rows each |
| Message dates | 2000-06-28 to 2026-11-07 |
| Last archive run | 2026-11-11 |
| Sum of `MAIL.SIZE` | 83.2 GB |

The counts match `FINDINGS.md`, so this is the same archive at its final state.

## 2. Folders and proposed folder-to-account map (step 1)

Every folder name is `default/<top>/<path>`. The account is decided by `<top>`
alone:

| `<top>` matches | Account | Folders | Messages | Size (GB) | Dates |
|--|--|--:|--:|--:|--|
| Paul's Gmail address | `paul` | 2 | 145,587 | 20.2 | 2000 to 2026-11-07 |
| Godfrey's Gmail address | `godfrey` | 2 | 56,347 | 9.3 | 2003 to 2026-09-29 |
| Ann's Gmail address | `ann` | 2 | 34,951 | 4.7 | 2011 to 2026-08-31 |
| Ruth's Gmail address | `ruth` | 2 | 166,453 | 15.6 | 2015 to 2026-11-07 |
| `archiveYYYYcmr` (any case), YYYY = 2015 to 2023 | `cmr` | 230 | 310,907 | 33.3 | 2014-07 to 2023-05 |
| (nothing) | `lupin` | 0 | 0 | | |
| **Total** | | **238** | **714,245** | **83.2** | |

There is no Lupin mail in the retired archive. `lupin` exists only in the live
instance (Windows checklist W3 will list its folders).

Proposed config rule: match the second path component, case-insensitively,
against `^archive20\d\dcmr$` for `cmr` and against the four mailbox addresses
for the others; anything unmatched is reported and left out, not guessed.

The four Gmail accounts each have exactly `Inbox` and `Sent Items`:

| Account | Inbox | Sent Items |
|--|--:|--:|
| paul | 123,162 | 22,425 |
| godfrey | 45,268 | 11,079 |
| ann | 29,055 | 5,896 |
| ruth | 157,760 | 8,693 |

CMR by yearly archive:

| `<top>` | Folders | Messages | Dates |
|--|--:|--:|--|
| archive2015cmr | 31 | 17,376 | 2014 to 2017-01 |
| Archive2016cmr | 31 | 24,128 | 2014 to 2017-11 |
| Archive2017cmr | 30 | 126,618 | 2016 to 2017-12 |
| Archive2018cmr | 27 | 68,932 | 2016 to 2018-12 |
| Archive2019cmr | 25 | 17,088 | 2018 to 2019-10 |
| Archive2020cmr | 30 | 22,422 | 2019 to 2020-12 |
| archive2021cmr | 28 | 9,106 | 2020 to 2021-12 |
| Archive2022cmr | 17 | 13,883 | 2022 |
| Archive2023cmr | 11 | 11,354 | 2022 to 2023-05 |

CMR by kind of folder (this bears on decision D4):

| Kind | Folders | Messages | Size (GB) |
|--|--:|--:|--:|
| `Sync Issues` and `Sync Issues/Conflicts` | 17 | 157,697 | 2.9 |
| `Clutter` | 1 | 925 | 0.05 |
| `Junk Email` | 2 | 51 | 0.00 |
| `Conversation History` | 4 | 43 | 0.00 |
| `Drafts` | 9 | 32 | 0.00 |
| Everything else (Inbox tree, Sent Items, Archive) | 197 | 152,159 | 30.3 |

`Sync Issues` is Outlook's synchronisation log. It is 51% of the CMR messages
and 22% of the whole archive by count, but only 3% by size.

### CMR folder list with message counts

Paths are relative to `default/<top>/`. A `/` inside a folder name is stored as
`\/` (9 folders), so the path must be split on unescaped `/` only.

**archive2015cmr** (31): Conversation History 30; Drafts 1; Inbox 6,251;
Inbox/Electronics 801; Inbox/Electronics/Overlay hardware 118;
Inbox/Electronics/Surgeon console 12; Inbox/Expenses/submited 150521 78;
Inbox/Expenses/submitted 113; Inbox/Expenses/submitted 150106 17;
Inbox/Expenses/submitted 150322 43; Inbox/Expenses/submitted 151031 198;
Inbox/HR 300; Inbox/HR/Appraisals 2015 56; Inbox/IP 6;
Inbox/IT \/ Website \/ Building 680; Inbox/Management 742; Inbox/Motors 261;
Inbox/Motors/Mechanics 4; Inbox/Payroll and Pension 14; Inbox/Recruitment 364;
Inbox/Regulatory & IP 201; Inbox/Sensors 112; Inbox/Shopping 247;
Inbox/Software 363; Inbox/Software/Blender Overlay 32; Inbox/Software/x86 ABC 397;
Inbox/System 5; Inbox/System/ControlKinematics 14; Sent Items 5,098;
Sync Issues 805; Sync Issues/Conflicts 13.

**Archive2016cmr** (31): Clutter 925; Conversation History 5; Drafts 10;
Inbox 9,387; Inbox/Electronics 998; Inbox/Electronics/Camera & Overlay 637;
Inbox/Expenses 8; Inbox/Expenses/pending 2; Inbox/Expenses/submitted 1;
Inbox/HR & Training 272; Inbox/HR & Training/Appraisals 2015 21;
Inbox/IT \/ Website \/ Building 259; Inbox/Management 1,081;
Inbox/Marketing Bus Dev 46; Inbox/Mechanics 11; Inbox/Motors 104;
Inbox/Payroll and Pension 45; Inbox/Recruitment 912;
Inbox/Regulatory & IP Usability 317; Inbox/Sensors 22; Inbox/Shopping 146;
Inbox/Software 84; Inbox/Software/Blender Overlay 8; Inbox/Software/x86 ABC 345;
Inbox/System 54; Inbox/System/ControlKinematics 10; Inbox/System/Requirements 7;
Inbox/Training 3; Sent Items 7,650; Sync Issues 714; Sync Issues/Conflicts 44.

**Archive2017cmr** (30): Archive 1; Conversation History 4; Drafts 2;
Inbox 13,889; Inbox/Data 1; Inbox/Electronics 862; Inbox/Electronics/Battery 24;
Inbox/Electronics/Cables 325; Inbox/Electronics/Camera & Overlay 272;
Inbox/Expenses/Shopping 195; Inbox/Expenses/pending 1; Inbox/HR & Training 477;
Inbox/IT \/ Website \/ Building 813; Inbox/Management 1,416;
Inbox/Marketing Bus Dev 1,389; Inbox/Mechanics & Manufacturing 126;
Inbox/Payroll and Pension 10; Inbox/Recruitment 949;
Inbox/Regulatory & IP Usability 348; Inbox/Sensors 17; Inbox/Software 211;
Inbox/Software/Blender Overlay 29; Inbox/Software/x86 ABC 56; Inbox/System 205;
Inbox/System/Motors 45; Inbox/System/Requirements 2; Inbox/Training 86;
Sent Items 11,073; Sync Issues 93,774; Sync Issues/Conflicts 16.

**Archive2018cmr** (27): Conversation History 4; Drafts 3; Inbox 18,083;
Inbox/China 26; Inbox/CustOps 151; Inbox/Data&AI 1; Inbox/Electronics 316;
Inbox/Electronics/Battery 43; Inbox/Electronics/Cables 70;
Inbox/Electronics/Camera & Overlay 93; Inbox/HR & Training 267; Inbox/India 57;
Inbox/IT \/ Website \/ Building 3,913; Inbox/Management 755;
Inbox/Marketing Bus Dev 1,679; Inbox/Mechanics & Manufacturing 26;
Inbox/ProfEd 88; Inbox/Recruitment 624; Inbox/Regulatory & IP Usability 830;
Inbox/Software 165; Inbox/Software/x86 ABC 2; Inbox/System 392;
Inbox/System/Motors 2; Inbox/System/verification 30; Sent Items 14,148;
Sync Issues 27,109; Sync Issues/Conflicts 55.

**Archive2019cmr** (25): Archive 1; Drafts 2; Inbox 6,164; Inbox/China 744;
Inbox/Commercial Marketing 520; Inbox/CustOps 304; Inbox/Data&AI 134;
Inbox/Electronics 45; Inbox/Electronics/Battery 11; Inbox/HR & Training 157;
Inbox/India\/ME 238; Inbox/Instruments 48; Inbox/IT \/ Website \/ Building 135;
Inbox/Management 1,502; Inbox/Manufacturing 41; Inbox/Payroll and Pension 1;
Inbox/ProfEd 57; Inbox/Recruitment 46; Inbox/Regulatory & IP Usability 502;
Inbox/Software 25; Inbox/Software/x86 ABC 1; Inbox/System 16;
Inbox/VersiusProd 400; Sent Items 5,941; Sync Issues/Conflicts 53.

**Archive2020cmr** (30): Archive 1; Drafts 1; Inbox 25;
Inbox/Commercial Marketing 3; Inbox/CustSucess 484; Inbox/CustSucess/Data 127;
Inbox/CustSucess/Fulfilment 52; Inbox/CustSucess/PS 29; Inbox/CustSucess/SAS 9;
Inbox/CustSucess/Strategy 6; Inbox/HR & Recruitment 47; Inbox/Management 547;
Inbox/Manufacturing 3; Inbox/Payroll and Pension 12; Inbox/Quality 16;
Inbox/Regions/Australia 45; Inbox/Regions/China 104; Inbox/Regions/France 1;
Inbox/Regions/Holland 2; Inbox/Regions/India\/ME 86; Inbox/Regions/Italy 3;
Inbox/Regions/LatAm 13; Inbox/Regions/Poland 6; Inbox/Regions/Russia 48;
Inbox/Regions/UK 3; Inbox/Regulatory & IP Usability 626; Inbox/Travel 1;
Sent Items 2,096; Sync Issues 18,019; Sync Issues/Conflicts 7.

**archive2021cmr** (28): Archive 4; Drafts 4; Inbox 854;
Inbox/Commercial Marketing 2; Inbox/CustSucess 619; Inbox/CustSucess/Data 236;
Inbox/CustSucess/Fulfilment 75; Inbox/CustSucess/PS 39; Inbox/CustSucess/SAS 24;
Inbox/CustSucess/Strategy 42; Inbox/HR & Recruitment 102; Inbox/Instruments 1;
Inbox/Management 397; Inbox/Management/OKRs 2; Inbox/Manufacturing 2;
Inbox/Payroll and Pension 12; Inbox/Quality 4; Inbox/Regions/Australia 14;
Inbox/Regions/China 42; Inbox/Regions/France 12; Inbox/Regions/India\/ME 65;
Inbox/Regions/LatAm 20; Inbox/Regions/Russia 12;
Inbox/Regulatory & IP Usability 80; Inbox/VersiusProd 1; Sent Items 2,210;
Sync Issues 4,228; Sync Issues/Conflicts 3.

**Archive2022cmr** (17): Archive 10; Drafts 5; Inbox 4,930;
Inbox/CustSucess 227; Inbox/CustSucess/Data 229;
Inbox/CustSucess/Fulfilment 189; Inbox/CustSucess/PS 12;
Inbox/CustSucess/Strategy 9; Inbox/HR & Recruitment 18; Inbox/Management 85;
Inbox/Payroll and Pension 10; Inbox/Regions/India\/ME 7;
Inbox/Regulatory & IP Usability 3; Junk Email 2; Sent Items 3,729;
Sync Issues 4,411; Sync Issues/Conflicts 7.

**Archive2023cmr** (11): Archive 27; Drafts 4; Inbox 1,714;
Inbox/CustSucess 25; Inbox/HR & Recruitment 5; Inbox/Management 40;
Inbox/Manufacturing 1; Junk Email 49; Sent Items 1,050; Sync Issues 8,415;
Sync Issues/Conflicts 24.

## 3. Stored plain text (step 2)

**There is none, for bodies or for attachments.** This was checked on every row,
not a sample:

| `MIMEENTITY` column | Non-null rows of 2,280,205 |
|--|--:|
| `PLAINTEXTCONTAINER` | 0 |
| `PLAINTEXTENTRY` | 0 |
| `HEADERSTRING` | 0 |
| `HEADERCONTAINER` / `HEADERENTRY` | 2,280,205 |
| `CONTENTCONTAINER` / `CONTENTENTRY` / `CONTENTHASH` | 1,933,412 |

So of the 228,088 attachment parts (section 4), 0 have a plain-text pointer.

Consequences for Phase 1:

- The spec's "known fact" that each part has an extracted plain-text copy does
  not hold for this archive. Text source 1 in section 5 of the spec does not
  exist; all body and attachment text must come from our own extraction.
- A part's MIME type, file name and transfer encoding are not in the database
  either. They must be read by decoding the part's header entry from the
  containers. Doing that for all 2,280,205 parts took 400 s here (6 processes),
  as part of one pass over all containers; 6 header entries failed to decode.
- `CONTENTISDECODED` is 1 for 1,773,131 content parts (stored already decoded
  from base64/quoted-printable) and 0 for 160,281 (nearly all `8bit`/`binary`,
  so no decoding needed; 138 are `quoted-printable` or `base64` and need it).
- 346,793 parts have no content entry: about 329,400 multipart containers and
  about 17,400 empty leaf parts.

## 4. Attachment census (step 3)

"Attachment" here means a part with content that has a file name or
`Content-Disposition: attachment`. Sizes are decoded bytes, taken from each
container entry's stored length field. "Distinct" is by `CONTENTHASH`.

| | Parts | Bytes (GB) | Distinct files | Distinct bytes (GB) |
|--|--:|--:|--:|--:|
| Attachments | 228,088 | 43.0 | 81,623 | 30.8 |
| Body parts (`text/plain`, `text/html`, no name) | 1,294,283 | 20.3 | 1,093,309 | |
| Other inline parts | 411,041 | 0.16 | 7,640 | |

- 95,682 messages have at least one attachment; 39,015 have one that is not an
  image.
- Images are 41,136 of the 81,623 distinct files (8.5 GB). Most are inline
  signature and logo images: 44,195 named parts are `inline` and 93,723 have a
  name but no disposition.
- 389 attachment parts are over 10 MB, 21 over 25 MB; the largest is 36 MB.
- By account (parts / GB / distinct): cmr 146,593 / 20.1 / 39,637;
  paul 41,712 / 11.5 / 21,600; godfrey 16,851 / 5.2 / 10,710;
  ruth 16,680 / 4.0 / 9,816; ann 6,252 / 2.3 / 3,828.

By file extension (top of the list; "distinct GB" where measured):

| Extension | Parts | GB | Distinct | Distinct GB | Phase 1 handling |
|--|--:|--:|--:|--:|--|
| png | 123,421 | 4.17 | 22,769 | 1.49 | needs-ocr / skip |
| jpg, jpeg | 44,187 | 9.67 | 16,942 | 6.84 | needs-ocr / skip |
| pdf | 26,780 | 16.50 | 19,202 | 12.09 | text layer; scanned ones needs-ocr |
| docx | 6,839 | 2.39 | 5,338 | 2.00 | extract |
| gif | 5,173 | 0.13 | 1,084 | 0.04 | skip |
| doc | 4,903 | 0.78 | 3,769 | 0.56 | legacy converter |
| dat (`winmail.dat`, TNEF) | 3,904 | 0.30 | 3,889 | 0.30 | not in spec: see below |
| (name without extension) | 2,115 | 0.52 | 873 | 0.36 | sniff type |
| xlsx | 1,821 | 0.37 | 1,458 | 0.31 | extract |
| pptx | 1,302 | 3.40 | 1,055 | 2.96 | extract |
| ics | 1,160 | 0.00 | 985 | | text |
| htm, html | 1,176 | 0.01 | 509 | | text |
| (no file name) | 1,055 | 0.28 | 840 | 0.28 | by MIME type |
| txt, log, csv | 1,035 | 0.06 | 724 | | text |
| zip, 7z, rar, gz | 722 | 1.96 | 540 | 1.55 | zip: recurse; others: skip or add |
| xls | 501 | 0.07 | 414 | 0.06 | legacy converter |
| rtf | 107 | 0.01 | 80 | | converter |
| ppt | 100 | 0.11 | 83 | 0.11 | legacy converter |
| mp4, mov, wmv, mp3, m4a | 216 | 1.38 | 174 | 1.14 | skip |
| eml | 34 | 0.02 | 31 | 0.02 | recurse |

By MIME type the same picture: `image/png` 121,472; `image/jpeg` 43,652;
`application/pdf` 24,674; `application/octet-stream` 7,546; Word (docx) 6,685;
`image/gif` 4,843; `application/msword` 4,842; `application/ms-tnef` 3,830;
Excel (xlsx) 1,802; PowerPoint (pptx) 1,264; `message/rfc822` 859 (1,438
including unnamed); zip types 607; `application/vnd.ms-excel` 479.
7,546 parts are `application/octet-stream`, so the extension (or content
sniffing) must be used, not the MIME type alone.

Not covered by the spec's extraction list:

- **TNEF (`winmail.dat`)**: 3,889 distinct files. These wrap the real
  attachments of mail sent from Outlook in rich-text mode. Worth unpacking
  (bounded, like zip) or the files inside are invisible to search.
- **7z / rar / gz**: 86 distinct files. Suggest recording as
  `unsupported-archive` unless cheap to add.

Text-extraction workload after de-duplication: about 19,200 PDFs (12.1 GB),
5,300 docx, 3,800 doc, 1,500 xlsx, 1,050 pptx, 400 xls, 80 ppt, 80 rtf,
450 zip, 3,900 TNEF, 850 attached emails, 1,200 small text files.

## 5. Body text: timing and sizes (step 4)

Bodies per message: 628,645 messages (88%) have a `text/plain` part; 76,501
(11%) are HTML only and need HTML-to-text; 8,757 (1%) have neither.
Body bytes: 2.6 GB `text/plain`, 17.7 GB `text/html`.

Timing on a random sample of 5,000 messages (single process, preferring the
plain part, else HTML stripped to text):

| | |
|--|--:|
| Wall time | 427 s |
| of which reading containers over the mount | 415 s (23.7 GB, 57 MB/s) |
| of which decrypt + inflate + text conversion | 14.5 s (2.9 ms per message) |
| Body parts decoded | 4,944 (no errors) |
| Text produced | 19.3 M characters, 3,861 per message |
| Messages with no body part | 65 |

A random sample touches most containers and the reader loads a whole container
for each part, so I/O dominates. A full build must go container by container
instead. Extrapolated to 714,245 messages:

- CPU for body decode: 2.9 ms x 714,245 = about 35 min on one core, 6 to 8 min
  on six.
- I/O: one sequential pass over all containers = 400 s as measured.
- Body text volume: about 2.8 GB of characters.

### Estimated build time (this box: 8 cores, 12 GB RAM)

| Stage | Estimate | Basis |
|--|--|--|
| Copy + decrypt `.fdb`, load mail/part rows | 2 min | measured |
| One pass over containers: headers + body text | 10 to 15 min | measured I/O + extrapolated CPU |
| FTS5 insert of 2.8 GB body text | 10 to 20 min | not measured; typical SQLite rates |
| Attachment text for 38,000 distinct documents | 1 to 3 hours | **not measured**: depends on the PDF and legacy-Office tools chosen |
| **Total** | **about 1.5 to 4 hours**, bodies-only searchable after about 45 min | |

The attachment figure is the uncertain one. It should be measured on a few
hundred files at the start of Phase 1 before committing to a toolchain.

### Estimated index size

| Part | Estimate | Basis |
|--|--|--|
| `mail`, `part`, `folder`, pointer indexes | 0.5 GB | existing index is 490 MB |
| Parsed addresses, `attachment` table | 0.2 GB | row counts |
| `body_fts` | 1.5 GB without stored text, about 4.5 GB with | 2.8 GB of text |
| `attachment_text` + FTS | 1 to 3 GB | not measured |
| **Total** | **about 3 to 5 GB lean, 6 to 9 GB with all text stored** | |

Excluding the `Sync Issues` folders would remove 22% of the messages and
0.5 GB of body text from the index.

### `Data` folder size

| | Files | Size |
|--|--:|--:|
| `<n>.dat` containers | 5,585 | 33.57 GB (8 KB to 36 MB each, about 6 MB average) |
| `<n>.rr` recovery records | 72 | about 0.5 GB |
| `Index0001.dat` (MailStore's own search index) | 1 | 1.34 GB |
| `MailStoreFileGroup.fdb` | 1 | 0.95 GB |
| `MailStoreMaster.fdb` | 1 | 1.6 MB |
| **Whole folder** | 5,664 | about 36.4 GB |

Containers hold 3,481,083 entries; 92% are gzip-compressed (18.2 GB stored,
37.9 GB inflated) and 8% stored uncompressed (15.3 GB, already-compressed
attachments). All entries are format version 4 and encrypted.

## 6. Mount, read speed and local disk (step 7)

| | |
|--|--|
| Mount point | `/mnt/Documents` (CIFS, SMB 3.0, share `Documents` on the NAS at a LAN address) |
| Archive path | `/mnt/Documents/pcr20/My Documents/work/Mailstore/` |
| Reachable and readable | yes, all 5,664 files in `Data` |
| **Mounted read-only** | **no: `rw`**, as the desktop user, with `file_mode=0664` |
| Single-stream read (952 MB `.fdb`) | 101 MB/s |
| All containers, 6 parallel readers | 84 MB/s (33.6 GB in 400 s) |
| Random whole-container reads, 1 reader | 57 MB/s |
| Local disk free (`/`, NVMe, holds `/home` and `/var/tmp`) | 56 GB of 196 GB |
| `/tmp` | tmpfs, 4.4 GB free: too small for the `.fdb` copies, use disk |
| Needed locally | 1.9 GB for the two temporary `.fdb` copies, 3 to 9 GB for the index |

Points to act on:

- The spec (section 7) wants the archive mounted read-only. Today the only
  protection is that our code never writes. For Phase 3 the service should use
  its own read-only mount (`ro` option, ideally a NAS account with read-only
  rights on that folder), not the desktop user's read-write mount.
- The key files sit in the same folder as the containers on that share, so
  anyone who can read the share can read the mail (spec section 7, "At rest").
- A single message read currently loads whole containers (up to 36 MB over the
  mount, 0.1 to 0.6 s each). The query path should read the offset table and
  seek to the one entry instead.

## 7. Findings about the existing code

- `mailstore_lib.Container.decode` takes an entry's end from the next slot in
  the offset table. Containers have a fixed table of 1,023 slots; unused slots
  hold `0xFFFFFFFFFFFFFFFF`. For entry 1022 (the last slot) it indexes past the
  table and raises `IndexError`. 2,540 parts in this archive point at entry
  1022. The entry's own length field (`mse1len`) gives the end reliably and was
  used for this discovery.
- `fb_decrypt.py` works unchanged on this archive under Linux.
- Stock Firebird 4.0.6 is in the Ubuntu 26.04 repository (`firebird4.0-*`), so
  `docs/linux-stock-firebird.md`'s build-from-source note is not needed here.
  It can run unpacked from a user folder without installation.
- `.gitignore` did not cover SQLite indexes or exported mail; `*.sqlite`,
  `*.sqlite-*`, `*.db` and `*.eml` were added with this commit.

## 8. Section 9 decisions these results bear on

- **D4 (accounts served).** All five accounts are present and map cleanly.
  The question the data raises is not an account but a folder kind: the CMR
  `Sync Issues` folders are 157,697 messages of Outlook sync logs (22% of the
  archive). Recommend excluding `Sync Issues*` from the index by default, and
  asking Paul about `Junk Email` (51) and `Clutter` (925). The spec's
  include/exclude is by account; it needs a folder-pattern exclude as well.
- **D5 (how Claude reaches the server).** Nothing measured changes the options.
  The Ubuntu box reaches the archive at LAN speed, so either route works.
- **Spec section 5, text sources.** Source 1 (MailStore's stored plain text)
  does not exist. Decide whether `body_fts` stores the text (bigger index,
  instant snippets, server never needs the containers for search results) or
  is index-only (smaller, snippets decoded from the containers per hit).
- **Spec section 5, extraction list.** Add TNEF (`winmail.dat`); decide on
  7z/rar. OCR stays out of scope: about 41,000 distinct images and an unknown
  share of the 19,200 PDFs would be recorded as `needs-ocr`.
- **Spec section 7, mount.** The current mount is read-write; a read-only
  mount for the service needs Paul to set up (it needs `sudo` and a NAS
  credential).
- **Tooling that needs `sudo`** (Paul's call, none installed so far): system
  packages for Firebird are avoidable; `poppler-utils` (PDF text) and a
  legacy-Office converter (`catdoc`/`antiword` or LibreOffice) may be wanted
  for Phase 1, or pure-Python libraries in a virtualenv can be used instead.
