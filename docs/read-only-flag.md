# The Firebird read-only flag and MailStore archives

Findings from 2026-11-15 on opening a MailStore `.fdb` without modifying it.
Raw logs: `captures/readonly_flag_tests_2026-11-15.txt`. Scripts: `tools/readonly-tests/`.

## The flag

`hdr_read_only` is bit `0x20` of `hdr_flags`, a little-endian USHORT at byte offset 42
of the header page (Firebird 4.0 / ODS 13). The header page is not encrypted, so the
bit can be set or cleared with a two-byte write; `gfix -mode read_only` does the same.
MailStore archives normally carry `0x52` (flag clear) and `0x72` with it set.

## What was tested

| Finding | Linux (FB 4.0.6 + plugin) | Windows (MailStore's bundled FB 4) |
|--|--|--|
| Read-only file, flag clear | refused: `no permission for read-write access to database` | same |
| Flag set (file writable or not) | opens read-only, file unchanged | opens, `MON$READ_ONLY = 1`, file unchanged |
| Plain attach, flag clear, writable file | not tested | **file hash changes** (Firebird writes on a read-only workload) |
| Clear the bit while Firebird is attached | works; session stays read-only, queries keep working | blocked: sharing violation (winerror 32) |
| Read the file while attached | works | works |
| Clear the bit after detach | works; file byte-identical to original | same |
| MailStore Home with the flag set on its FileGroup DB | n/a | **refuses to start**: "Archive store #1 is currently not available" |

Consequences:

- Firebird has no per-connection read-only attach and no in-memory mode; the header
  flag is the only switch. Without it, simply opening the live archive modifies it.
- The flag cannot stay set on the copy MailStore uses. Clearing it restores MailStore.
- A second attachment inside the same process shares the read-only state. A new
  process attaching after the bit is cleared would open read-write, so each process
  needs its own flip.

## Design that follows (not built)

- **Linux:** set bit, attach, clear bit immediately. The bit is set for milliseconds
  and the file ends byte-identical.
- **Windows:** the bit must stay set for the whole session and be cleared after
  detach; MailStore is locked out meanwhile.
- **Either:** clear a stale bit on start-up (crash recovery); detect archive updates
  from the header's transaction counter, not mtime (the flips change mtime), then
  detach and re-attach.

Not tested: MailStore writing while a reader is attached; Firebird over a network
share; reflink / ReFS block-clone copies; time to take a full copy of the 952 MB
FileGroup DB on start-up (estimated at a few seconds on a local SSD).

## Alternatives considered

- Hard links, symlinks, junctions: same file, same lock; no help.
- Copy-on-write clone: needs btrfs/XFS (`cp --reflink`) or ReFS; NTFS cannot.
- Overlayfs with tmpfs upper: copies the whole file up on first write.
- Patching `pag.cpp` to treat a read-only file as a read-only database: would need a
  custom Firebird build; not attempted.
- `tools/fb_decrypt.py` (decrypted copy): avoids the question entirely.

## Scripts

`tools/readonly-tests/` holds the scripts as run (Windows paths are for the original
PC): `fg_setro.py` (+ `.bat`, `fg_undo.bat`) sets or clears the bit with a header
backup; `fbwin_fliptest` and `fbwin_rotest` run on a temp copy of `MailStoreMaster.fdb`;
`linux_fliptest.py` is a reconstruction of the Linux test with the path as an argument.
