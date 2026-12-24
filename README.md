# mailstore-tools

Tools and notes for reading a **MailStore Home** archive directly, outside the
MailStore application, by driving MailStore's own bundled Firebird 4 engine and
`DBCrypt` plugin.

This came out of inspecting Paul's two local archives:

| Archive | Path | State |
|---|---|---|
| Main | `C:\Users\pcr20\OneDrive\Apps\Mailstore` | active, ~714k messages |
| Lup  | `C:\Users\pcr20\OneDrive\Apps\MailstoreLup` | dormant copy from the old PC |

## What works

**Full write-up: [FINDINGS.md](FINDINGS.md)** — the complete reverse-engineering, crypto scheme, and results.


The archive's `.fdb` databases are Firebird 4 databases encrypted at the page
level by MailStore's `DBCrypt` plugin. A stock Firebird client cannot open them,
and there is no documented on-disk format. But the archive is self-contained:
MailStore ships the whole engine (`fbclient.dll`, `engine13.dll`, `DBCrypt.dll`)
and the `.key` file sits beside the database. So the supported engine can open
its own database — we just drive it ourselves instead of through the GUI.

`tools/dump_schema.py` loads MailStore's `fbclient.dll` via the pure-Python
`firebird-driver`, attaches to a **copy** of each database (with its `.key`
beside it), and dumps the schema and row counts. Login is plain
`SYSDBA` / `masterkey`; the plugin decrypts pages on attach. No key is extracted
and nothing is cracked — the vendor engine does the decryption as designed.

## The portability catch (important)

`DBCrypt` unwraps part of the key set with Windows **DPAPI**, which is bound to
the **Windows user + machine that created the archive**:

- **Main archive** → created on `DESKTOP-4461DDH` as user `PCR20` → opens fine
  on that machine/account.
- **Lup archive** → created on `PC-PAUL` as user `PAULROBERTS` → attach fails
  with `DbCrypt: UnprotectData ... NTE_BAD_KEY_STATE`. It can only be opened on
  the original machine/account, or inside MailStore Home using its **recovery
  passphrase**.

See `captures/attach_log_lup_failed.txt` for the failure and
`captures/schema_main_archive.txt` for the successful dump.

## Search and read without MailStore (`mailarchive/`)

The `mailarchive` package indexes an archive into SQLite (FTS5) and then
searches and reads it with no MailStore and no Firebird at query time. It is
the build described in [docs/SPEC-mail-archive-mcp.md](docs/SPEC-mail-archive-mcp.md).

| Step | Doc | State |
|--|--|--|
| Build the index (bodies and attachment text, incremental) | [docs/indexing.md](docs/indexing.md) | done |
| Search and read from the command line or Python | [docs/cli.md](docs/cli.md) | done |
| Internal API for the retired archive, which Claude reaches through calmcp | [docs/server.md](docs/server.md), [docs/internal-api.md](docs/internal-api.md) | code and tests done; not deployed; calmcp side not built |
| Live tools for `paul-tools` on Windows | [docs/paul-tools.md](docs/paul-tools.md) | draft, waiting for [docs/windows-checklist.md](docs/windows-checklist.md) |

```
uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -e ".[build,server,test]"
.venv/bin/python -m pytest                      # synthetic data only
.venv/bin/python -m mailarchive <set> build --fbclient <libfbclient> --tmp /var/tmp
.venv/bin/python -m mailarchive <set> search "invoice" --account paul --since 2020-01-01
```

Rules the tools keep: the archive folder is never written to, an archive's own
`.fdb` is never opened in place (only a temporary decrypted copy, deleted
afterwards), and no key file, database, container, index or real mail belongs
in this repository.

## Layout

```
mailarchive/
  crypto.py container.py   key unwrap; .dat container reader
  fbdecrypt.py source.py   plaintext copy of an .fdb; rows from it via Firebird
  config.py indexer.py     archive-set config; the index build
  extract.py textutil.py   attachment text; header and body text helpers
  query.py cli.py tools.py read-only query API, command line, shared tool set
  api_server.py            internal HTTP API that calmcp calls
  live.py paul_tools.py    draft: live instance on Windows
tests/                    synthetic archive and the test suite
deploy/                   systemd unit for the historic server
tools/
  fb_decrypt.py           decrypt a copy of an .fdb for stock Firebird
  setup-firebird-nosudo.sh  unpack Ubuntu's Firebird 4 packages without installing
  dump_schema.py          schema dumper (firebird-driver -> MailStore fbclient)
  run_mainarchive.bat     runner for the main archive (Master + FileGroup)
  run_lup.bat             runner for the Lup archive (fails: DPAPI binding)
  readonly-tests/         scripts behind docs/read-only-flag.md
docs/
  SPEC-mail-archive-mcp.md  the specification
  discovery-2026-12-23.md   Phase 0 results for the retired archive
  windows-checklist.md      steps that need the Windows PC
  indexing.md cli.md server.md paul-tools.md   user docs
  internal-api.md calmcp-integration-prompt.md   the calmcp route
  mailstore-format.md container-format.md database-cipher.md   the format
  linux-stock-firebird.md read-only-flag.md firebird-crypt-plugin.md
captures/
  schema_main_archive.txt successful schema + row-count dump
  attach_log_lup_failed.txt  the DPAPI failure on the Lup archive
  readonly_flag_tests_2026-11-15.txt  logs of the read-only flag tests
```

## Running `dump_schema.py`

Needs Windows (the plugin is a 32-bit Windows DLL using the Windows crypto API)
and Python 3.11+. Install deps, or bundle them offline into a `pylib/` folder
next to `dump_schema.py` (the batch files extract a `pylib.zip` if present).

```
py -3 dump_schema.py <path-to>\fbclient.dll <db1.fdb> [<db2.fdb> ...]
```

The database copy must have its matching `.key` in the same folder, and the
`fbclient.dll` you pass must be MailStore's (so its `plugins\engine13.dll` and
`plugins\DBCrypt.dll` load). The batch files do the copy-to-temp and wiring.

## Getting actual message bodies

Bodies and attachments live in the `*.dat` containers that `MIMEENTITY` points
into. The container format is documented in
[docs/container-format.md](docs/container-format.md) and read by
`mailarchive/container.py`; see the section above.
