$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$taskOut=Join-Path $taskRoot 'runtime/registry/production-readiness'
$taskArchive=Join-Path $taskOut 'service-logs'
$taskStamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')
New-Item -ItemType Directory -Path $taskArchive -Force | Out-Null
$taskBefore=Get-Content -LiteralPath (Join-Path $taskRoot 'runtime/registry/web-process.json') -Raw | ConvertFrom-Json
$taskOldPort=@(Get-NetTCPConnection -LocalPort 8875 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess)
foreach($taskName in @('web-out.log','web-error.log')){
  $taskPath=Join-Path $taskRoot "runtime/registry/$taskName"
  if(Test-Path -LiteralPath $taskPath){Copy-Item -LiteralPath $taskPath -Destination (Join-Path $taskArchive "$taskStamp-$taskName")}
}
& (Join-Path $taskRoot 'scripts/workbench/stop.ps1') -Mode registry
if(Get-NetTCPConnection -LocalPort 8876 -State Listen -ErrorAction SilentlyContinue){throw 'Port 8876 did not stop; do not touch unrelated processes'}
& (Join-Path $taskRoot 'scripts/workbench/start.ps1') -Mode registry
$taskHealthy=$false
for($taskAttempt=0;$taskAttempt -lt 15;$taskAttempt++){
  try{$taskResponse=Invoke-WebRequest -Uri 'http://127.0.0.1:8876/login/' -TimeoutSec 3;if($taskResponse.StatusCode -eq 200){$taskHealthy=$true;break}}catch{}
  Start-Sleep -Milliseconds 500
}
if(-not $taskHealthy){throw 'Restart did not return healthy HTTP200; inspect web-error.log'}
$taskAfter=Get-Content -LiteralPath (Join-Path $taskRoot 'runtime/registry/web-process.json') -Raw | ConvertFrom-Json
$taskOldPortAfter=@(Get-NetTCPConnection -LocalPort 8875 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess)
$taskResult=@{timestamp_utc=$taskStamp;before_pid=$taskBefore.pid;after_pid=$taskAfter.pid;managed_stop_confirmed=$true;http_after_restart=200;port=8876;old_8875_unchanged=(($taskOldPort -join ',') -eq ($taskOldPortAfter -join ','));old_log_copies="service-logs/$taskStamp-*";automatic_log_rotation=$false;automatic_crash_watchdog=$false}
$taskResult | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $taskOut 'service-restart.json') -Encoding utf8
$taskResult | ConvertTo-Json -Compress | Add-Content -LiteralPath (Join-Path $taskOut 'service-restart-history.jsonl') -Encoding utf8
$taskResult | ConvertTo-Json
