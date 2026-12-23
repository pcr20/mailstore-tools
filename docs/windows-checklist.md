# Windows checklist (Phase 0 steps that need the PC)

These are the **[Windows]** steps of `SPEC-mail-archive-mcp.md` section 4. They
cannot be run from the Ubuntu box. Run them on the PC (or hand this file to a
Claude session there) and send back the items under **Record**. Report counts,
folder names, exit codes and yes/no answers only: no message content and no
email addresses (replace an address in a folder name with its account label).

Paths below assume the live instance is at
`C:\Users\pcr20\OneDrive\Apps\MailstoreLup`. Adjust if it has moved.

Rules that apply to every step:

- Never open `MailstoreLup\Data\*.fdb` in place. Work on a copy in a temp folder
  **outside OneDrive** and delete the copy afterwards.
- Never write into `MailstoreLup\Data`.
- Close MailStore Home before copying the `.fdb` (a copy taken while it is open
  may be inconsistent).

Set up once, in a `cmd` window:

```bat
set LUP=C:\Users\pcr20\OneDrive\Apps\MailstoreLup
set REPO=<path to the mailstore-tools checkout>
set WORK=%TEMP%\mslup-discovery
mkdir "%WORK%"
py -3 -m pip install pycryptodome firebird-driver
```

## W1. Folder list of the live instance (spec step 1)

```bat
copy /y "%LUP%\Data\MailStoreFileGroup.fdb" "%WORK%\enc.fdb"
copy /y "%LUP%\Data\MailStoreFileGroup.key" "%WORK%\fg.key"
py -3 "%REPO%\tools\fb_decrypt.py" "%WORK%\enc.fdb" "%WORK%\fg.key" "%WORK%\plain.fdb"
del "%WORK%\enc.fdb"
```

Then run the folder query in W3 (it needs a Firebird that opens `plain.fdb`).

**Record:** the line `fb_decrypt.py` prints (page count), and the folder table
from W3.

## W2. Archive trigger (spec step 5)

Paul nominates one profile in the `MailstoreLup` instance for this test.

1. In MailStore Home, right-click that profile and choose **Create Shortcut on
   Desktop**. Open the shortcut's Properties and copy the whole **Target** line.
   This is the authoritative command line. The 2013 write-up gives
   `MailStoreHome.exe /c archive --id="<n>"`; note any difference.
2. Close MailStore Home completely (check Task Manager for `MailStoreHome.exe`).
3. Run the target from PowerShell and capture the result:

```powershell
$exe  = "C:\Users\pcr20\OneDrive\Apps\MailstoreLup\MailStoreHomePortable.exe"   # or the exe named in the shortcut
$args = '/c archive --id="<n>"'                                                # paste the shortcut's arguments
$sw = [Diagnostics.Stopwatch]::StartNew()
$p  = Start-Process -FilePath $exe -ArgumentList $args -PassThru
$p.WaitForExit(30*60*1000) | Out-Null
"exited=$($p.HasExited) code=$($p.ExitCode) seconds=$([int]$sw.Elapsed.TotalSeconds)"
Get-Process MailStoreHome* -ErrorAction SilentlyContinue | Select-Object Name,Id,MainWindowTitle
```

**Record:**

- the exact Target line from the shortcut (profile id only; redact any address);
- whether a window appeared, and whether it was the full application or a
  progress dialog;
- whether the process exited by itself, after how long, and the exit code;
- whether a `MailStoreHome` process was still running afterwards (the portable
  launcher may exit at once while the real process carries on: say which);
- whether the run needed any click (password prompt, "close" button);
- the same again with MailStore Home **already open**: what happens?

## W3. Decrypted Lup database opens on the PC (spec step 6)

Using `%WORK%\plain.fdb` from W1. Try MailStore's bundled engine first (32-bit,
so it needs a 32-bit Python); if that is awkward, use a stock 64-bit Firebird 4
zip kit (no install needed: unzip and point at its `fbclient.dll`).

Save as `%WORK%\w3.py`:

```python
import os, sys
from firebird.driver import connect, driver_config
fbclient, db = sys.argv[1], sys.argv[2]
os.environ["FIREBIRD"] = os.path.dirname(fbclient)
driver_config.fb_client_library.value = fbclient
con = connect(db, user="SYSDBA", password="masterkey", charset="UTF8", no_db_triggers=True)
cur = con.cursor()
print("engine", con.info.engine_version)
for t in ("MAIL", "MIMEENTITY", "FOLDER"):
    cur.execute(f'select count(*) from "{t}"'); print(t, cur.fetchone()[0])
cur.execute('select count("PLAINTEXTCONTAINER"), count("HEADERSTRING") from "MIMEENTITY"')
print("plaintext pointers, header strings:", cur.fetchone())
cur.execute('select max("MAILID"), max("ARCDATE") from "MAIL"'); print("max mailid, last archived:", cur.fetchone())
cur.execute('''select f."FOLDERID", f."NAME", count(m."MAILID") from "FOLDER" f
               left join "MAIL" m on m."FOLDERID" = f."FOLDERID" group by 1, 2 order by 1''')
for fid, name, n in cur.fetchall():
    name = name.read() if hasattr(name, "read") else name
    if isinstance(name, bytes): name = name.decode("utf-8", "replace")
    print(fid, n, name, sep="\t")
```

```bat
rem bundled engine (32-bit Python needed):
cd /d "%LUP%\Application\Firebird4_x86"
py -3-32 "%WORK%\w3.py" "%LUP%\Application\Firebird4_x86\fbclient.dll" "%WORK%\plain.fdb"
rem or a stock Firebird 4 kit:
py -3 "%WORK%\w3.py" "C:\path\to\Firebird-4.0.x-x64\fbclient.dll" "%WORK%\plain.fdb"
```

**Record:**

- which engine worked (bundled 32-bit, stock 64-bit, or neither) and any error;
- the three row counts, max `MAILID`, last archive date;
- the "plaintext pointers, header strings" pair (on the retired archive both
  are 0; we need to know if the live instance is the same);
- the folder table, with any address in a folder name replaced by its account
  label (lupin, paul, godfrey, ruth).

Finish with:

```bat
rmdir /s /q "%WORK%"
```

## W4. How `paul-tools` registers tools (spec step 8)

Paul: say where `paul-tools` lives on the PC. Then record:

- language, MCP SDK and version, and transport (stdio or HTTP);
- how a tool is declared (decorator, table, one file per tool) and where;
- naming convention for tools and parameters, and how results and errors are
  returned (plain text, JSON, file paths);
- how a long-running tool is handled (timeouts, progress, background jobs);
- how the server is started and restarted, and where it logs;
- how existing tools return files to Claude (path on disk, base64, size caps);
- the names of one short and one long-running existing tool to use as models.

Tool names, signatures and file paths are enough; no secrets or config values.

## What to send back

One text file with the **Record** items for W1 to W4. Phase 4 stays unfinalised
until it arrives.
