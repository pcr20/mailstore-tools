@echo off
setlocal enabledelayedexpansion
set STAGE=C:\Users\pcr20\OneDrive\Apps\_msidx
set PY=
py -3 --version >nul 2>&1 && set PY=py -3
if "!PY!"=="" ( python --version >nul 2>&1 && set PY=python )
if "!PY!"=="" ( echo no python >> "%STAGE%\fg_setro_log.txt" & goto :eof )
!PY! "%STAGE%\fg_setro.py" "C:\Users\pcr20\OneDrive\Apps\Mailstore\Data\MailStoreFileGroup.fdb" "%STAGE%" undo
