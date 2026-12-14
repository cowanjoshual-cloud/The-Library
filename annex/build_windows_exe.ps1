# Optional: build a single-file LibraryAnnex.exe (no Python needed on target boxes).
# Run on Windows with Python 3:  powershell -ExecutionPolicy Bypass -File build_windows_exe.ps1
$ErrorActionPreference = "Stop"
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
python -m pip install --upgrade pyinstaller
python -m PyInstaller --onefile --name LibraryAnnex (Join-Path $Src "annex.py")
Write-Host "Built: dist\LibraryAnnex.exe"
Write-Host "Ship that .exe + a shortcut; first run: LibraryAnnex.exe init --name <BoxName> --main-url <MainURL>"
