# V16 source-only machine quality runner. Resumes safely on logon/hourly.
# Never modifies the original PDF/OCR/V9/official price Registry.
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$python = 'C:\Users\73428\AppData\Local\Programs\Python\Python312\python.exe'
$cycle = Join-Path $root 'scripts\v16_full_corpus_cycle.py'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "V16 Python missing" }
if (-not (Test-Path -LiteralPath $cycle -PathType Leaf)) { throw "V16 cycle missing" }
Set-Location -LiteralPath $root
$env:PYTHONUNBUFFERED = '1'
$logdir = Join-Path $root 'data\pdf-corpus-full-completion-01\machine-all-14265-bulk-20261017\v16-full-source-acceptance'
New-Item -ItemType Directory -Path $logdir -Force | Out-Null
$log = Join-Path $logdir 'V16-WINDOWS-SCHEDULED-RUN.log'
if ((Test-Path -LiteralPath $log) -and (Get-Item $log).Length -gt 25000000) {
    Move-Item -LiteralPath $log -Destination (Join-Path $logdir ('V16-WINDOWS-SCHEDULED-RUN-'+(Get-Date -Format 'yyyyMMddHHmmss')+'.log'))
}
$start = (Get-Date).ToString('o')
Add-Content -LiteralPath $log -Value "V16 scheduled source QA START $start"
try {
    & $python -u $cycle --budget-minutes 53 --detector-minutes 37 --recognizer-minutes 13 --max-pages 14265 *>> $log
    $ec = $LASTEXITCODE
    Add-Content -LiteralPath $log -Value "V16 scheduled machine QA EXIT=$ec $(Get-Date -Format o)"
    if ($ec -ne 0) { throw "V16 machine QA exited $ec; inspect $log" }
} finally {
    # Safety: scheduled QA does not restart original OCR, touch frozen parsers,
    # mark HUMAN_CONFIRMED, or run price publication.
}
