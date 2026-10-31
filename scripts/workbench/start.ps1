param([ValidateSet('registry','demo')][string]$Mode='registry',[ValidateRange(1024,65535)][int]$Port=0,[ValidateSet('waitress','development')][string]$Engine='waitress')
$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$taskPython=Join-Path $taskRoot '.venv/Scripts/python.exe'
$taskPort=if($Port){$Port}elseif($Mode -eq 'registry'){8876}else{8767}
$taskRuntime=Join-Path $taskRoot $(if($Mode -eq 'registry'){'runtime/registry'}else{'runtime/workbench-demo'})
if(-not (Test-Path -LiteralPath $taskRuntime)){throw 'Initialize the selected workbench before starting it.'}
$taskOps=Join-Path $taskRuntime 'operations'
New-Item -ItemType Directory -Force -Path $taskOps | Out-Null
$taskLock=[System.IO.File]::Open((Join-Path $taskOps 'service-start.lock'),[System.IO.FileMode]::OpenOrCreate,[System.IO.FileAccess]::ReadWrite,[System.IO.FileShare]::None)
try {
$taskStatus=Join-Path $taskRuntime 'web-process.json'
if(Test-Path -LiteralPath $taskStatus){
    $taskPrevious=Get-Content -LiteralPath $taskStatus -Raw | ConvertFrom-Json
    $taskExisting=Get-CimInstance Win32_Process -Filter "ProcessId=$($taskPrevious.pid)"
    if($taskExisting -and $taskExisting.CommandLine -match 'scripts/workbench/run_(local|managed)\.py' -and $taskExisting.CommandLine -match "--mode $Mode" -and $taskPrevious.port -eq $taskPort -and (Get-NetTCPConnection -LocalPort $taskPort -State Listen -ErrorAction SilentlyContinue)){
        Remove-Item -LiteralPath (Join-Path $taskOps 'paused.flag') -ErrorAction SilentlyContinue
        Write-Output "Workbench process exists. URL: http://127.0.0.1:$taskPort/";exit 0
    }
}
if(Get-NetTCPConnection -LocalPort $taskPort -State Listen -ErrorAction SilentlyContinue){throw "Port $taskPort is occupied. Do not stop an unrelated process."}
$taskRunner=if($Engine -eq 'waitress'){'scripts/workbench/run_managed.py'}else{'scripts/workbench/run_local.py'}
foreach($taskLogName in @('web-out.log','web-error.log')){
    $taskLog=Join-Path $taskRuntime $taskLogName
    if(Test-Path -LiteralPath $taskLog){Move-Item -LiteralPath $taskLog -Destination ($taskLog+'.'+[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffffff')+'.old')}
}
$taskProcess=Start-Process -FilePath $taskPython -ArgumentList @($taskRunner,'--mode',$Mode,'--port',"$taskPort") -WorkingDirectory $taskRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $taskRuntime 'web-out.log') -RedirectStandardError (Join-Path $taskRuntime 'web-error.log') -PassThru
@{pid=$taskProcess.Id;mode=$Mode;engine=$Engine;port=$taskPort;url="http://127.0.0.1:$taskPort/"} | ConvertTo-Json | Set-Content -LiteralPath $taskStatus -Encoding utf8
Remove-Item -LiteralPath (Join-Path $taskOps 'paused.flag') -ErrorAction SilentlyContinue
$taskReady=$false
foreach($taskAttempt in 1..40){
    try {$taskHealth=Invoke-RestMethod -Uri "http://127.0.0.1:$taskPort/ops/health/" -TimeoutSec 2;if($taskHealth.service -eq 'rongke-workbench' -and $taskHealth.status -eq 'ok'){$taskReady=$true;break}}catch{}
    Start-Sleep -Milliseconds 500
}
if(-not $taskReady){throw 'Managed service did not become healthy; check local service logs.'}
Write-Output "Started healthy local $Mode workbench ($Engine). URL: http://127.0.0.1:$taskPort/"
} finally {$taskLock.Dispose()}
