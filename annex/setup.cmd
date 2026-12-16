@echo off
rem Library Annex - one-click setup (Windows).
rem Double-click this file. It runs install_windows.ps1 with a bypass
rem for this one invocation only (does not change system policy).
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_windows.ps1"
pause
