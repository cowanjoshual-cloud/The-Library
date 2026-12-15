@echo off
rem Library Annex launcher. Opens the interactive desk REPL when run
rem with no arguments (what the desktop shortcut does).
set "ARGS=%*"
if not defined ARGS set "ARGS=chat"
where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python "%~dp0annex.py" %ARGS%
) else (
  py -3 "%~dp0annex.py" %ARGS%
)
if errorlevel 1 pause
