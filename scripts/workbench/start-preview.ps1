# Isolated UI preview on 127.0.0.1:8899. Never touches the 8876 service or runtime/registry.
# A normal start keeps the preview database and every password.
# -Refresh replaces the database after a typed confirmation; -SetPassword sets the RK password.
param([switch]$Refresh, [switch]$SetPassword)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$python = Join-Path $root '.venv/Scripts/python.exe'
$prepare = Join-Path $root 'scripts/workbench/prepare_preview.py'

# Connect instead of listing listeners: Get-NetTCPConnection can miss a live port.
function Test-Port([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { return $client.ConnectAsync('127.0.0.1', $Port).Wait(1000) } catch { return $false } finally { $client.Dispose() }
}

if ($SetPassword) {
    & $python $prepare --set-password
    exit $LASTEXITCODE
}
if (-not $Refresh -and (Test-Port 8899)) {
    Write-Output 'Port 8899 is already serving. Open http://127.0.0.1:8899/'
} else {
    $arguments = @($prepare)
    if ($Refresh) { $arguments += '--refresh' }
    & $python @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Preview preparation failed.' }
    $env:WORKBENCH_MODE = 'registry'
    Start-Process -FilePath $python -ArgumentList @('manage.py', 'runserver', '127.0.0.1:8899', '--noreload', '--settings=backend.settings_ui_preview') `
        -WorkingDirectory $root -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $root 'tmp/uiux/preview-out.log') -RedirectStandardError (Join-Path $root 'tmp/uiux/preview-error.log')
    $deadline = (Get-Date).AddSeconds(60)
    while (-not (Test-Port 8899)) {
        if ((Get-Date) -gt $deadline) { throw 'Port 8899 did not open within 60 seconds; see tmp/uiux/preview-error.log.' }
        Start-Sleep -Milliseconds 500
    }
    Write-Output 'Started: http://127.0.0.1:8899/'
}
# Desktop document launching needs a user-interactive session; the web server runs
# separately (often in Session 0) and must never ShellExecute on behalf of users.
if ((Get-Process -Id $PID).SessionId -ne 0) {
    try { & (Join-Path $PSScriptRoot 'start-file-opener.ps1') }
    catch { Write-Warning ('File opener not started: ' + $_.Exception.Message) }
}
if (-not (Test-Port 8891)) {
    & powershell -NoProfile -File (Join-Path $root 'scripts/workbench/start-local-models.ps1')
    if ($LASTEXITCODE -ne 0) { Write-Warning 'Semantic service 8891 failed to start; analysis and batch price suggestions need it.' }
}
