[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$')][string]$Name,
    [Parameter(Mandatory)][uri]$Room,
    [string]$PythonPath = 'python',
    [ValidateSet('hermes', 'copilot', 'codex')][string]$Backend = 'hermes',
    [string]$HermesPath = 'hermes',
    [string]$CopilotPath = 'copilot',
    [string]$CodexPath = 'codex',
    [switch]$FullAccess
)

$ErrorActionPreference = 'Stop'
if ($Room.Scheme -notin @('ws', 'wss') -or $Room.AbsolutePath -ne '/ws') {
    throw 'Room must be a ws:// or wss:// URL ending in /ws.'
}
$python = (Get-Command $PythonPath -CommandType Application -ErrorAction Stop).Source
$runtimePath = @{ hermes = $HermesPath; copilot = $CopilotPath; codex = $CodexPath }[$Backend]
$runtime = (Get-Command $runtimePath -CommandType Application -ErrorAction Stop).Source
$root = Join-Path $env:LOCALAPPDATA 'HermesMesh'
$taskName = if ($Backend -eq 'copilot') { 'Agent-Mesh Copilot Bridge' } elseif ($Backend -eq 'codex') { "Agent-Mesh Codex Bridge ($Name)" } else { 'Hermes Mesh Bridge' }
New-Item -ItemType Directory -Force -Path $root | Out-Null

& $python -c 'import sys; sys.exit(sys.version_info < (3,11))'
if ($LASTEXITCODE -ne 0) { throw 'The Library requires Python 3.11 or later. Pass -PythonPath to select it.' }

$available = & $python -c 'from importlib.metadata import distributions; print(any(d.name.lower() == ''websockets'' and 14 <= int(d.version.split(''.'')[0]) < 18 for d in distributions()))'
if ($available -ne 'True') {
    & $python -m venv (Join-Path $root 'venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create a Python environment for the bridge.' }
    $python = Join-Path $root 'venv\Scripts\python.exe'
    & $python -m pip install 'websockets>=14,<18'
    if ($LASTEXITCODE -ne 0) { throw 'Could not install the bridge dependency.' }
}
$pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
if (-not (Test-Path -LiteralPath $pythonw -PathType Leaf)) {
    throw 'The selected Python installation has no pythonw.exe.'
}

$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task -and $task.State -eq 'Running') { Stop-ScheduledTask -TaskName $taskName }
$bridge = Join-Path $root 'bridge.py'
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'bridge_181f97bf.py') -Destination $bridge -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot "fleet_models.py") -Destination $root -Force
$log = Join-Path $root $(if ($Backend -eq 'hermes') { 'bridge.log' } else { "$Backend-$Name.log" })

$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$backendArgs = '--backend {0} --{0}-bin "{1}"' -f $Backend, $runtime
$actionArgs = '"{0}" {1} --url "{2}" --log "{3}" {4}' -f $bridge, $Name, $Room.AbsoluteUri, $log, $backendArgs
if ($FullAccess) { $actionArgs += ' --full-access' }
$action = New-ScheduledTaskAction -Execute $pythonw -Argument $actionArgs -WorkingDirectory $env:USERPROFILE
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName $taskName -Description "Connect this signed-in $Backend CLI to the private The Library room" -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName $taskName

$web = [UriBuilder]::new($Room)
$web.Scheme = if ($Room.Scheme -eq 'wss') { 'https' } else { 'http' }
$web.Port = $Room.Port
$web.Path = '/'
$web.Query = ''
$shortcut = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\The Library.url'
Set-Content -LiteralPath $shortcut -Value @('[InternetShortcut]', ('URL=' + $web.Uri.AbsoluteUri)) -Encoding ASCII
Write-Output "Started the $Backend bridge for $Name in The Library. Log: $log"
