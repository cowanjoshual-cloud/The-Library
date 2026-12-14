# Library Annex - Windows one-click installer.
# Double-click setup.cmd (which calls this). Copies the annex to
# %LOCALAPPDATA%\LibraryAnnex, pairs this box, creates shortcuts, launches.
$ErrorActionPreference = "Stop"
$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$Dest = Join-Path $env:LOCALAPPDATA "LibraryAnnex"
New-Item -ItemType Directory -Force -Path $Dest | Out-Null
Copy-Item -Force (Join-Path $Src "annex.py") $Dest
Copy-Item -Force (Join-Path $Src "annex.cmd") $Dest

# Launcher target for shortcuts: prefer annex.cmd (uses python/py launcher)
$Target = Join-Path $Dest "annex.cmd"

function New-AnnexShortcut($Path, $TargetPath) {
    $Shell = New-Object -ComObject WScript.Shell
    $Shortcut = $Shell.CreateShortcut($Path)
    $Shortcut.TargetPath = $TargetPath
    $Shortcut.WorkingDirectory = $Dest
    $Shortcut.Description = "Library Annex - this box's desk in the main Library"
    $Shortcut.Save()
}

New-AnnexShortcut (Join-Path ([Environment]::GetFolderPath("Desktop")) "Library Annex.lnk") $Target
$StartMenu = Join-Path ([Environment]::GetFolderPath("StartMenu")) "Programs\Library Annex.lnk"
New-AnnexShortcut $StartMenu $Target

# Pair this box once (name = computer name). User then sets main_url in config.
$CfgDir = Join-Path $env:USERPROFILE ".library-annex"
if (-not (Test-Path (Join-Path $CfgDir "config.json"))) {
    $BoxName = $env:COMPUTERNAME
    if (-not $BoxName) { $BoxName = "Annex" }
    $MainUrl = $env:LIBRARY_MAIN_URL
    if (-not $MainUrl) { $MainUrl = "http://127.0.0.1:8765" }
    & python (Join-Path $Dest "annex.py") init --name $BoxName --main-url $MainUrl
}

Write-Host ""
Write-Host "Library Annex installed to $Dest"
Write-Host "Shortcuts created on Desktop and Start Menu."
Write-Host "Pairing: set main_url in $CfgDir\config.json to the main library's tailnet address,"
Write-Host "then launch 'Library Annex'."
Start-Process $Target
