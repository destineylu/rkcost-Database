param([ValidateSet('registry','demo')][string]$Mode='registry',[switch]$Recovery)
$ErrorActionPreference='Stop'
$taskRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$taskRuntime=Join-Path $taskRoot $(if($Mode -eq 'registry'){'runtime/registry'}else{'runtime/workbench-demo'})
$taskStatus=Join-Path $taskRuntime 'web-process.json'
if(-not $Recovery){
    $taskOps=Join-Path $taskRuntime 'operations';New-Item -ItemType Directory -Force -Path $taskOps | Out-Null
    Set-Content -LiteralPath (Join-Path $taskOps 'paused.flag') -Value 'Explicit maintenance stop; watchdog must not restart.'
}
if(-not (Test-Path -LiteralPath $taskStatus)){exit 0}
$taskPrevious=Get-Content -LiteralPath $taskStatus -Raw | ConvertFrom-Json
$taskProcess=Get-CimInstance Win32_Process -Filter "ProcessId = $($taskPrevious.pid)"
if(-not $taskProcess){exit 0}
$taskOwner=Invoke-CimMethod -InputObject $taskProcess -MethodName GetOwner
$taskCurrent=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if("$($taskOwner.Domain)\$($taskOwner.User)" -ne $taskCurrent){throw 'The process belongs to another account; refusing to stop it.'}
if($taskProcess.CommandLine -notmatch 'scripts/workbench/run_(local|managed)\.py' -or $taskProcess.CommandLine -notmatch "--mode $Mode" -or $taskPrevious.mode -ne $Mode){throw 'Process identity changed; refusing to stop it.'}
# Windows venv redirectors create a base-Python child. Stop only children whose
# command line matches this managed service before stopping the redirector.
$taskChildren=Get-CimInstance Win32_Process -Filter "ParentProcessId = $($taskPrevious.pid)"
foreach($taskChild in $taskChildren){
    if($taskChild.CommandLine -match 'scripts/workbench/run_(local|managed)\.py' -and $taskChild.CommandLine -match "--mode $Mode"){Stop-Process -Id $taskChild.ProcessId -ErrorAction SilentlyContinue}
}
Stop-Process -Id $taskPrevious.pid -ErrorAction SilentlyContinue
Write-Output "Stopped managed local $Mode workbench."
