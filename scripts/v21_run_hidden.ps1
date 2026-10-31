$ErrorActionPreference='Stop'
$root=(Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$py='C:\Users\73428\AppData\Local\Programs\Python\Python312\python.exe'
$target=Join-Path $root 'scripts\v21_unattended_qa_cycle.py'
$log=Join-Path $root 'data\pdf-corpus-full-completion-01\machine-all-14265-bulk-20261017\v16-full-source-acceptance\v21-unattended-qa\V21-WINDOWS-SCHEDULED-RUN.log'
if(-not (Test-Path $py)-or -not (Test-Path $target)){throw 'V21 target or python missing'}
Set-Location $root
Add-Content -LiteralPath $log -Value ('V21 TASK START '+(Get-Date -Format o))
& $py -u $target *>> $log
$exitcode=$LASTEXITCODE
Add-Content -LiteralPath $log -Value ('V21 TASK EXIT '+$exitcode+' '+(Get-Date -Format o))
if($exitcode -ne 0){exit $exitcode}
