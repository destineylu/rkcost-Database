$ErrorActionPreference='Stop'
$opsRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$opsLauncher=Join-Path $opsRoot 'scripts/launch_maintenance_hidden.vbs'
if(-not (Test-Path -LiteralPath $opsLauncher)){throw 'Hidden maintenance launcher is missing'}
$opsUser=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
$opsAction=New-ScheduledTaskAction -Execute 'wscript.exe' -Argument "//B //NoLogo `"$opsLauncher`"" -WorkingDirectory $opsRoot
$opsTriggers=@((New-ScheduledTaskTrigger -AtLogOn -User $opsUser),(New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)))
$opsSettings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$opsPrincipal=New-ScheduledTaskPrincipal -UserId $opsUser -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName 'Rongke-Local-Maintenance' -Action $opsAction -Trigger $opsTriggers -Settings $opsSettings -Principal $opsPrincipal -Description 'Local-only health recovery and daily verified backup; no business approval' -Force | Select-Object TaskName,State
