# Install persistent hourly + on-logon V16 quality controller.
# Interactive user permissions only; power-off/sleep pauses local computation.
$ErrorActionPreference = 'Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$run=Join-Path $root 'scripts\v16_run_hourly.ps1'
if (-not (Test-Path -LiteralPath $run -PathType Leaf)) { throw "V16 runner missing" }
$name='PDF-Corpus-V16-Full-Source-QA'
$user=[Security.Principal.WindowsIdentity]::GetCurrent().Name
$hidden=Join-Path $root 'scripts\launch_pdf_task_hidden.vbs'
if (-not (Test-Path -LiteralPath $hidden -PathType Leaf)) { throw 'V16 hidden launcher missing' }
$arg='//B //NoLogo "'+$hidden+'" v16'
$action=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument $arg -WorkingDirectory $root
$hourly=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(3) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 365)
$logon=New-ScheduledTaskTrigger -AtLogOn -User $user
$logon.Delay='PT180S'
$principal=New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 58) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Description 'Continue auditable, checkpointed, source-only V16 QA of 1349 PDFs; no price approvals or original OCR writes' -Action $action -Trigger @($hourly,$logon) -Settings $settings -Principal $principal -Force | Out-Null
$t=Get-ScheduledTask -TaskName $name -ErrorAction Stop
if ($t.State -eq 'Disabled' -or $t.Actions[0].Arguments -notlike '*launch_pdf_task_hidden.vbs*') {
  throw "V16 task not enabled or wrong target"
}
[pscustomobject]@{
 Task=$t.TaskName
 State=$t.State.ToString()
 Principal=$user
 TriggerCount=$t.Triggers.Count
 Hourly=$true
 OnLogon=$true
 ExecutionLimitMinutes=58
 Script=$run
} | ConvertTo-Json -Depth 3
