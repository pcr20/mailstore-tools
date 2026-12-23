@echo off
setlocal enabledelayedexpansion
set STAGE=C:\Users\pcr20\OneDrive\Apps\_msidx
set FB=C:\Users\pcr20\OneDrive\Apps\Mailstore\Application\Firebird4_x86
set DATA=C:\Users\pcr20\OneDrive\Apps\Mailstore\Data
set WORK=%TEMP%\msfliptest
if exist "%WORK%" rmdir /s /q "%WORK%"
mkdir "%WORK%"
copy /y "%DATA%\MailStoreMaster.fdb" "%WORK%\" >nul
copy /y "%DATA%\MailStoreMaster.key" "%WORK%\" >nul
set PY=
py -3 --version >nul 2>&1 && set PY=py -3
if "!PY!"=="" ( python --version >nul 2>&1 && set PY=python )
if "!PY!"=="" ( echo no python > "%STAGE%\fbwin_fliptest_log.txt" & goto :eof )
cd /d "%FB%"
!PY! "%STAGE%\fbwin_fliptest.py" "%FB%\fbclient.dll" "%WORK%" "%STAGE%\fbwin_fliptest_log.txt"
rmdir /s /q "%WORK%"
