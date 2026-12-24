# Specification: MCP access to MailStore Home archives

Status: draft for build, 2026-12-23. Owner: Paul Roberts. Builder: Claude Code.

## 1. Goal

Give Claude (via MCP) search and retrieval over email that exists only in Paul's
MailStore Home archives, without the MailStore application being involved in reads.

Two deployments share one code base:

| | Historic | Live |
|--|--|--|
| Instance | The main `Mailstore` instance, **retired**: Paul moves it to his `O:` drive and MailStore no longer runs against it | The `MailstoreLup` instance, which stays on the Windows PC and carries on archiving |
| Content | CMR Surgical, Ann, Paul, Godfrey, Ruth mail up to the last sync | Lupin, plus Paul, Godfrey, Ruth going forward |
| Changes | Never | After each archiving run |
| Host | Paul's local Ubuntu box, which can reach `O:`; always on | Paul's Windows PC |
| Front door | MCP endpoint behind OAuth, reachable over the VPN only | New tools in the existing `paul-tools` local MCP server |
| Capabilities | Full-text search (bodies and attachments), read message, list/extract attachments, export `.eml` | Trigger archiving (ideally headless), plus the same search/read tools over a refreshed index |

Mail still in a mailbox when the main instance is retired will be archived again
by the live instance. That duplication between the two sets is accepted.

## 2. What already exists (read these first)

- `FINDINGS.md`, `docs/mailstore-format.md`, `docs/container-format.md`,
  `docs/database-cipher.md`: the archive format and both ciphers.
- `tools/mailstore_lib.py`: key unwrap, `.dat` container decode, MIME reassembly.
  Pure Python; uses pycryptodome if present, Windows CNG otherwise.
- `tools/mailstore_read.py`: CLI (`search`, `text`, `eml`) over a SQLite index.
- `tools/build_index.py`: builds that index from `MailStoreFileGroup.fdb` through
  `firebird-driver`. Today it indexes subject and sender/recipient only, and it
  connects through MailStore's bundled Firebird and `DBCrypt.dll` (Windows).
- `tools/fb_decrypt.py`: writes a plaintext copy of an `.fdb` that stock Firebird 4
  opens. Tested on Linux for the main `Master` DB and the Lup `FileGroup` DB.
- `plugin/`: Firebird crypt plugin for Linux (not needed by this spec).
- `docs/read-only-flag.md`: why the live `.fdb` must never be opened in place.

> Note, 2026-12-24: the stand-alone scripts above (`mailstore_lib.py`,
> `mailstore_read.py`, `build_index.py`) were replaced by the `mailarchive`
> package in Phase 1. Phase 0 found that the retired archive has **no** stored
> plain-text copies (the pointer columns are empty), so all text comes from our
> own extraction; see `discovery-2026-12-23.md`.

Known facts the design relies on:

- `MIMEENTITY` rows point into `Data\<N>.dat` three ways: raw content, an
  **extracted plain-text copy** (`PLAINTEXTCONTAINER/ENTRY`), and headers. Each row
  has a `CONTENTHASH`.
- A plain Firebird attach to a writable archive `.fdb` modifies the file.
  MailStore refuses to start if the read-only header flag is left set.
- MailStore's `DBCrypt.dll`, loaded from our own script, opens the main archive on
  Paul's PC but not the Lup archive. Our own key unwrap opens both.

## 3. Architecture

```
MailStoreFileGroup.fdb ──(build time only)──► indexer ──► index.sqlite (FTS5)
Data\*.dat + *.key ───────────────────────────────────►  reader (mailstore_lib)
                                                              │
                                 query API (Python) ◄─────────┘
                                   │                │
                    Linux HTTP MCP server      paul-tools tools (Windows)
```

- **Firebird is used at index-build time only.** At query time the server needs
  the SQLite index, the `.dat` containers, the key file and Python.
- The indexer always works on a **temporary copy** of the `.fdb` (decrypted with
  `fb_decrypt.py`, or the encrypted copy via MailStore's engine where that works).
  It never opens an archive's own `.fdb` and never writes into an archive folder.
- One archive set = one directory holding `index.sqlite`, a config file, and a
  path to the archive `Data` folder.
- `index.sqlite` and any temporary `.fdb` copy live on the **local disk** of the
  machine serving them, never on a network share. The `.dat` containers and key
  file may be read over a read-only network mount.

## 3a. Where the build runs

Claude Code runs on the **Ubuntu box**. From there it can do everything for the
historic set (Phases 0 to 3) once the retired instance is on `O:` and mounted.

It cannot see the Windows PC's local disk or run MailStore. The Windows-only work
is marked **[Windows]** below: Phase 0 steps 5, 6 and 8, and the testing and
installation of Phase 4. Write and unit-test the Phase 4 code on Ubuntu, then hand
Paul a short checklist to run on the PC (or to give to a Claude session there).
Do not try to reach the PC over the network unless Paul sets that up and says so.

## 4. Phase 0: discovery (do this first, change nothing, report to Paul)

Read-only investigation. Write results to `docs/discovery-<date>.md`
(counts and names of folders only; no message content, no addresses beyond account
labels).

1. List `FOLDER` rows for the retired `Mailstore` archive (ask Paul for its mount
   path; `MailstoreLup` is on the PC, so its folder list is a **[Windows]** step) with message
   counts, and propose a folder-to-account map for: cmr, ann, paul, godfrey, ruth,
   lupin.
2. Check whether **attachment** parts have a plain-text pointer, or only body
   parts. Sample at least 200 attachment parts across types.
3. Census of attachment parts by MIME type / extension: count, total bytes,
   distinct `CONTENTHASH` count.
4. Time body-text decoding on a 5,000-message sample and extrapolate to the full
   archive. Measure total size of each `Data` folder.
5. **[Windows]** Test the archive trigger: `MailStoreHome.exe /c archive --id="<n>"` (syntax
   from a 2013 write-up; verify against the shortcut MailStore itself creates via
   "Create Shortcut on Desktop"). Record whether a window appears, whether the
   process exits by itself, and its exit code. Use a profile in the `MailstoreLup`
   instance that Paul nominates.
6. **[Windows]** Confirm `fb_decrypt.py` output for the Lup `FileGroup` DB opens with a Firebird
   available on the PC (MailStore's bundled engine without the plugin, or a stock
   Firebird 4). This is the index build path for the live instance.
7. On the Ubuntu box: confirm the retired archive on `O:` is reachable (mount point,
   read-only), measure read speed for the `.dat` containers over that mount, and
   check free local disk for the index and a temporary `.fdb` copy.
8. **[Windows]** Inspect `paul-tools` (ask Paul for its location) and record how tools are
   registered, so Phase 4 follows its conventions.

For the **[Windows]** steps, write a checklist (`docs/windows-checklist.md`) with
the exact commands and what to record, and carry on without their results.

**Stop after Phase 0 and wait for Paul's go-ahead.** Section 9 lists decisions
that depend on these results.

## 5. Phase 1: indexer v2

Extend `build_index.py` (or replace it with a package; keep the old script
working or remove it cleanly).

Schema additions:

- `account` label on each folder (from the config map), and folder include/exclude
  so a historic set indexes only the listed accounts.
- `mail`: add parsed `from_addr`, `to_addrs`, `cc_addrs`, `has_attachments`.
- `attachment`: one row per attachment part: `mailid`, part id, file name, MIME
  type, size, `content_hash`.
- `body_fts` (FTS5): message body text, from the stored plain-text copy, falling
  back to decoding the part (HTML to text) when no copy exists.
- `attachment_text` + FTS5: extracted text keyed by `content_hash`, so each
  distinct file is processed once.
- `extract_failure`: hash, type, reason.

Attachment text sources, in order:

1. MailStore's stored plain-text copy, if Phase 0 shows attachments have one.
2. Our own extraction: PDF text layer; `.docx/.xlsx/.pptx`; text/HTML/CSV;
   legacy `.doc/.xls/.ppt` via a converter; recurse into attached emails and zip
   files (bounded depth and size).
3. Out of scope for now: OCR of scanned PDFs and images. Record them in
   `extract_failure` with reason `needs-ocr`.

Behaviour:

- **Incremental**: a second run indexes only `MAILID`s above the highest already
  indexed and their parts, and is safe to interrupt and resume.
- Per-file size and time limits on extraction; a bad attachment must not stop
  the build.
- Progress log with counts; no message content in logs.

Acceptance: full build on the main archive completes; mail and part counts match
`SELECT COUNT(*)` from the source DB; a re-run with no new mail does nothing; ten
hand-picked messages (Paul supplies search terms) are found by body text and by
attachment text.

## 6. Phase 2: query API and CLI

A Python module used by both front ends, with the CLI as a thin wrapper.

- `search(query, account=None, folder=None, date_from=None, date_to=None,
  sender=None, recipient=None, has_attachment=None, scope=("subject","body",
  "attachment"), limit=20, offset=0)` returns hits: mail id, date, from, to,
  subject, account, folder, matched scope, snippet, attachment name if the match
  was in an attachment.
- `get_message(mail_id, part="text"|"html"|"headers"|"all", max_chars=...)`.
- `list_attachments(mail_id)`.
- `get_attachment(mail_id, attachment_id)` returns bytes; front ends decide how
  to deliver (file on disk for Windows, size-capped download for HTTP).
- `get_attachment_text(mail_id, attachment_id, max_chars=...)`.
- `export_eml(mail_id)`.
- `list_accounts()` / `stats()`.

Queries are read-only: open SQLite read-only, open `.dat` files read-only.

Acceptance: unit tests against a small synthetic fixture archive built in the
test suite (no real mail in the repo); CLI parity with the existing three commands.

## 7. Phase 3: historic server on the local Ubuntu box

- **Retirement** (Paul does this): close MailStore for the main instance for good
  and move its folder to `O:`. Nothing in this build moves or copies the archive.
- **Mount**: the Ubuntu box mounts the archive read-only.
- **Index build**: copy `MailStoreFileGroup.fdb` and its key to local disk, run
  `fb_decrypt.py`, index through stock Firebird 4 (needed only for this step; see
  `docs/linux-stock-firebird.md`), then delete both `.fdb` copies. Built once,
  since the set never changes.
- **Server**: MCP over streamable HTTP, exposing the Phase 2 functions as tools.
  All tools are read-only.
- **Network**: listens on the LAN/VPN only; not exposed to the public internet.
  See decision D5 for how Claude reaches it.
- **Auth**: OAuth 2.1 as MCP remote servers require; single authorised user.
  Reuse the pattern of Paul's existing MCP connectors if there is one (ask).
  No unauthenticated endpoint may return archive data, including health checks.
- **Deployment**: systemd unit, runs as an unprivileged user with read-only access
  to the data; request log without message content.
- **At rest**: the key file plus the containers is everything needed to read the
  mail. They stay on Paul's own storage at home; only the index is on the Ubuntu
  box. Document who can read each.

Acceptance: Claude reaches the endpoint by the route chosen in D5, searches, opens
a message and retrieves an attachment; an unauthenticated request gets 401; the
endpoint does not answer from outside the VPN.

## 8. Phase 4: live tools in paul-tools (Windows)

Built on Ubuntu, installed and accepted on the PC; see section 3a. It depends on
the **[Windows]** discovery results, so do not finalise it before Paul returns them.

- `mail_archive_run(profile)`: refuses if MailStore is already running; starts
  the profile using the command confirmed in Phase 0; waits for completion with a
  timeout; reports the outcome. If a window is unavoidable, start it minimised and
  say so; fall back to Paul's UI-automation route only if the command line fails.
- `mail_archive_profiles()`: list profiles and ids.
- After a successful run (and on demand): copy the `.fdb` to a temp folder outside
  OneDrive, run the incremental indexer, delete the copy.
- The Phase 2 search/read tools over the live index, same names and shapes as the
  historic server so Claude can use either.
- The only live instance is `MailstoreLup`. Its index is built through
  `fb_decrypt.py` (MailStore's `DBCrypt.dll` does not open this archive from our
  scripts).

Acceptance: trigger a run for one profile, see new mail appear in search after the
refresh, with the archive files' hashes unchanged by our tooling (only MailStore
writes to them).

## 9. Decisions for Paul (defaults apply unless he says otherwise)

Decided on 2026-12-23:

- **D1 Hosting of the historic set.** Paul's local Ubuntu box, behind the VPN,
  reading the archive from `O:`. Recorded alternative: the Vultr Debian box with a
  public OAuth endpoint, which would put the key and containers on a VPS.
- **D2 How the split is made.** The main `Mailstore` instance is retired and
  becomes the historic set as it stands. `MailstoreLup` is the one live instance.
  Duplication between the two is accepted.
- **D3 Live search.** Included, on the `MailstoreLup` instance (Phase 4).

Still open (defaults apply unless Paul says otherwise):

- **D4 Accounts served.** Default: all accounts in the retired instance are
  indexed and served to Paul's single login. Say if any should be excluded.
- **D5 How Claude reaches the historic server.** It is on the VPN only. Claude's
  cloud-hosted connectors need a public URL, so they cannot reach it directly.
  Default: reach it from sessions that go through Paul's PC (a `paul-tools`
  proxy tool, or a local MCP entry pointing at the VPN address). Alternative: a
  reverse proxy on the Vultr box forwarding over the VPN, which makes it always
  available while the data stays at home. Confirm with Paul before building
  either.

> Note, 2026-12-24: **D5 settled.** Paul chose neither as written: Claude
> reaches the historic set through calmcp, his existing connector on the Vultr
> box, which forwards the archive tools over the VPN to an internal API on the
> Ubuntu box. So Phase 3 is that API (shared secret, one allowed caller) and
> not a stand-alone MCP server with its own OAuth, and "does not answer from
> outside the VPN" applies to the API. See `server.md` and
> `calmcp-integration-prompt.md`.

## 10. Rules for the build

- Never write to an archive folder (`.fdb`, `.dat`, `.key`, index files MailStore
  owns). Never open a live `.fdb` in place. Never set the read-only header flag on
  a file MailStore uses.
- Never commit key files, databases, containers, indexes, or real message content.
  Tests use synthetic data. Check `.gitignore` covers new artefact types.
- Don't run an archiving profile, copy archive data to another machine, or expose
  a network endpoint without Paul's explicit go-ahead for that step. Copying the
  `.fdb` and key to local temp for an index build is expected; delete them after.
- Commit per phase with a clear message; update `README.md` and add user docs for
  each front end.

## 11. Out of scope

OCR; decoding MailStore's own search index; deleting or modifying archived mail;
live in-place Firebird access (the flip-attach-flip wrapper); multi-user access.
