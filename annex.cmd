@echo off
rem Library Annex launcher. Opens the interactive desk REPL when run
rem with no arguments (what the desktop shortcut does).
where python >nul 2>nul
if %ERRORLEVEL%==0 (
  python "%~dp0annex.py" %*
) else (
  py -3 "%~dp0annex.py" %*
)
