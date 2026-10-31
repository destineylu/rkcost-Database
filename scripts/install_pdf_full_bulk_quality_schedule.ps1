# Separate read-only, low-priority QA on machine OCR, hourly + user logon.
# Does not launch OCR, alter machine SQLite or modify the power plan.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = 'C:\Users\73428\AppData\Local\Programs\Python\Python312\python.exe'
$script = Join-Path $root 'scripts\surveil_pdf_full_bulk_quality.py'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python interpreter missing" }
if (-not (Test-Path -LiteralPath $script -PathType Leaf)) { throw "QA script missing" }
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + $script + '"') -WorkingDirectory $root
$everyHour = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Days 30)
$atLogon = New-ScheduledTaskTrigger -AtLogOn -User $user
$atLogon.Delay = 'PT180S'
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$name = 'PDF-Corpus-Quality-Surveillance-Hourly'
Register-ScheduledTask -TaskName $name -Description 'Read-only check PDF OCR quality risks and independent arithmetic hourly; never approve prices or touch machine SQLite' -Action $action -Trigger @($everyHour,$atLogon) -Settings $settings -Principal $principal -Force | Out-Null
$task = Get-ScheduledTask -TaskName $name -ErrorAction Stop
if ($task.State -eq 'Disabled') { throw 'Scheduled QA task was registered but disabled' }
if ($task.Actions[0].Execute -ne $python -or ($task.Actions[0].Arguments -notlike '*surveil_pdf_full_bulk_quality.py*')) { throw 'Unexpected QA scheduled-task action' }
[pscustomobject]@{ Task=$task.TaskName; State=$task.State.ToString(); User=$user; Every='1h for 30 days'; AtLogon=$true; RepeatAction=$task.Actions[0].Arguments; WorkingDirectory=$root } | ConvertTo-Json -Depth 3
