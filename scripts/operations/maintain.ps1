$ErrorActionPreference='Stop'
$opsRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$opsState=Join-Path $opsRoot 'runtime/registry/operations'
New-Item -ItemType Directory -Force -Path $opsState | Out-Null
$opsLock=$null
try {
    $opsLock=[System.IO.File]::Open((Join-Path $opsState 'maintenance.lock'),[System.IO.FileMode]::OpenOrCreate,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
    if(Test-Path -LiteralPath (Join-Path $opsState 'paused.flag')){exit 0}
    $opsPython=Join-Path $opsRoot '.venv/Scripts/python.exe'
    $opsProbe=& $opsPython (Join-Path $PSScriptRoot 'probe_health.py') | ConvertFrom-Json
    if($LASTEXITCODE -ne 0){throw 'Health inspection failed'}
    if(-not $opsProbe.reachable){
        $opsRestartFile=Join-Path $opsState 'restart-attempts.json'
        $opsNow=[DateTimeOffset]::UtcNow.ToUnixTimeSeconds();$opsAttempts=@()
        if(Test-Path -LiteralPath $opsRestartFile){$opsAttempts=@(Get-Content -LiteralPath $opsRestartFile -Raw | ConvertFrom-Json | Where-Object {$_ -gt ($opsNow-3600)})}
        if($opsAttempts.Count -ge 3){throw 'Automatic restart limit reached: three attempts per hour'}
        @($opsAttempts+$opsNow) | ConvertTo-Json | Set-Content -LiteralPath $opsRestartFile -Encoding utf8
        & (Join-Path $opsRoot 'scripts/workbench/stop.ps1') -Mode registry -Recovery
        & (Join-Path $opsRoot 'scripts/workbench/start.ps1') -Mode registry -Engine waitress
    }
    if(-not $opsProbe.embedding_healthy -and -not (Get-NetTCPConnection -LocalPort 8891 -State Listen -ErrorAction SilentlyContinue)){
        # Existing launcher starts BGE only. Never start Qwen3 or call a remote API.
        & (Join-Path $opsRoot 'scripts/workbench/start-local-models.ps1') *> (Join-Path $opsState 'embedding-start.log')
    }
    if($opsProbe.backup_due -and -not ($opsProbe.alerts -match '^low_disk_space')){
        & $opsPython (Join-Path $PSScriptRoot 'manage.py') backup *> (Join-Path $opsState 'last-backup-run.log')
        if($LASTEXITCODE -ne 0){throw 'Scheduled backup failed; see restricted backup alert'}
    }
    & $opsPython (Join-Path $PSScriptRoot 'probe_health.py') | Out-Null
} catch {
    @{status='maintenance_failed';time=[DateTime]::UtcNow.ToString('o');error_type=$_.Exception.GetType().Name;action='Inspect restricted logs and status.json'} | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $opsState 'maintenance-alert.json') -Encoding utf8
    exit 1
} finally {if($opsLock){$opsLock.Dispose()}}
