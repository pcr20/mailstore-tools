# Live tools in paul-tools (Windows): draft

**Not finalised.** `mailarchive/live.py` and `mailarchive/paul_tools.py` are
written and unit-tested on Linux against fakes (`tests/test_live.py`). They
have never run on Windows or against MailStore. Three things wait for the
results of [windows-checklist.md](windows-checklist.md):

| Checklist | What it settles in the code |
|--|--|
| W2 | the archive command line (`[live] command`), whether a window appears, whether the launcher exits before the real process, what exit codes mean |
| W3 | which Firebird opens the decrypted copy on the PC (`[live] fbclient`), and whether the live archive also has no stored plain text |
| W4 | how tools are registered in `paul-tools` (the `register` callback) |

## Planned tools

Search and read tools have the same names and shapes as the historic server
([server.md](server.md)), over the live set's own index. Two differ in how they
deliver, and three are new:

| Tool | Does |
|--|--|
| `mail_get_attachment`, `mail_export_eml` | save the file to `[live] download_dir` on the PC and return its path |
| `mail_archive_profiles` | list the instance's archiving profiles and ids |
| `mail_archive_run(profile)` | refuse if MailStore is open; run the profile; wait (timeout); then index the new mail |
| `mail_archive_refresh` | index mail archived since the last refresh |

## Behaviour already decided

- `mail_archive_run` never starts if a MailStore process is running, and never
  kills one: on a timeout it reports that the run is still going.
- The index refresh copies `MailStoreFileGroup.fdb` to `[live] temp_dir`, which
  must be outside OneDrive (checked), decrypts the copy, reads rows above the
  highest `MAILID` already indexed, and deletes both copies. It refuses while
  MailStore is open, because a copy taken then may be inconsistent.
- Nothing writes into the archive folder. `live.archive_fingerprint()` records
  sizes, times and key-file hashes for the acceptance check that only MailStore
  changes those files.

## Configuration (provisional)

```toml
name = "live"
data_dir = 'C:\Users\...\MailstoreLup\Data'

[[account]]
label = "lupin"
top = '...'                # from checklist W1/W3

[live]
exe = 'C:\Users\...\MailstoreLup\MailStoreHomePortable.exe'
command = '/c archive --id="{id}"'
timeout = 1800
temp_dir = 'C:\Temp\mailarchive'
fbclient = 'C:\...\fbclient.dll'
download_dir = 'C:\Users\...\Downloads'
```
