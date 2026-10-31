# Register a machine-only PDF continuation at CURRENT user's Windows logon.
# No OCR writer is launched by installation; the task runs on future logons.
# Run from PowerShell in the project directory. Does not change power plan.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$name = 'PDF-Corpus-Machine-Resume-OnLogon'
$python = 'C:\Users\73428\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python interpreter is missing: $python" }
$controller = Join-Path $root 'scripts\control_pdf_full_bulk.py'
if (-not (Test-Path -LiteralPath $controller -PathType Leaf)) { throw "Controller missing: $controller" }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + $controller + '" ensure') -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$trigger.Delay = 'PT20S'
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Description 'On Windows login, safely resume isolated 14265-page machine OCR from the persisted SQLite checkpoint; never run two writers.' -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null
$task = Get-ScheduledTask -TaskName $name -ErrorAction Stop
if ($task.State -eq 'Disabled') { throw 'Scheduled task was registered but disabled' }
if ($task.Actions[0].Execute -ne $python -or ($task.Actions[0].Arguments -notlike '*control_pdf_full_bulk.py*')) { throw 'Unexpected scheduled-task action' }
# Hourly local watchdog while the computer is powered on. It only calls
# idempotent "ensure": no duplicate writer, no auto restart of serious failures.
$watchdogName = 'PDF-Corpus-Machine-Ensure-Hourly'
$watchdogTrigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 30)
Register-ScheduledTask -TaskName $watchdogName -Description 'Every hour when Windows is running, verify OCR controller and resume from SQLite only after recoverable interruption; never bypass crash/integrity halts.' -Action $action -Trigger $watchdogTrigger -Settings $settings -Principal $principal -Force | Out-Null
$watchdog = Get-ScheduledTask -TaskName $watchdogName -ErrorAction Stop
if ($watchdog.State -eq 'Disabled') { throw 'Hourly watchdog task was registered but disabled' }
[pscustomobject]@{ LogonTask=$task.TaskName; LogonState=$task.State.ToString(); HourlyTask=$watchdog.TaskName; HourlyState=$watchdog.State.ToString(); WatchdogWindow='Hourly while running, next 30 days'; Trigger='AtLogOn (20s delay)'; User=$user; Python=$python; Command=$task.Actions[0].Arguments; WorkingDirectory=$root } | ConvertTo-Json -Depth 4
