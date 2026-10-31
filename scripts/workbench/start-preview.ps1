# Isolated UI preview on 127.0.0.1:8899. Never touches the 8876 service or runtime/registry.
param([switch]$Refresh)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$python = Join-Path $root '.venv/Scripts/python.exe'
if (Get-NetTCPConnection -LocalPort 8899 -State Listen -ErrorAction SilentlyContinue) {
    Write-Output 'Port 8899 is already serving. Open http://127.0.0.1:8899/'; exit 0
}
$prepare = @((Join-Path $root 'scripts/workbench/prepare_preview.py'))
if (-not $Refresh -and (Test-Path -LiteralPath (Join-Path $root 'tmp/uiux/registry-preview.sqlite3'))) { $prepare += '--keep-db' }
& $python @prepare
if ($LASTEXITCODE -ne 0) { throw 'Preview preparation failed.' }
$env:WORKBENCH_MODE = 'registry'
Start-Process -FilePath $python -ArgumentList @('manage.py', 'runserver', '127.0.0.1:8899', '--noreload', '--settings=backend.settings_ui_preview') `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $root 'tmp/uiux/preview-out.log') -RedirectStandardError (Join-Path $root 'tmp/uiux/preview-error.log')
Write-Output 'Started: http://127.0.0.1:8899/'
