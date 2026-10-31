$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$modelRoot=Join-Path $projectRoot 'runtime/local-models'
$status=Join-Path $modelRoot 'processes.json'
if (-not (Test-Path -LiteralPath $status)) {exit 0}
$processes=Get-Content -LiteralPath $status -Raw | ConvertFrom-Json
$binary=Join-Path $modelRoot 'llama/llama-server.exe'
foreach($processId in @($processes.chat_pid,$processes.embedding_pid)) {
    if (-not $processId) {continue}
    $owned=Get-CimInstance Win32_Process -Filter "ProcessId=$processId" -ErrorAction SilentlyContinue
    if ($owned) {
        if ($owned.ExecutablePath -ne $binary) {throw 'Process identity changed; refusing to stop it.'}
        $owner=Invoke-CimMethod -InputObject $owned -MethodName GetOwner
        if ("$($owner.Domain)\$($owner.User)" -ne [System.Security.Principal.WindowsIdentity]::GetCurrent().Name) {throw 'The model process belongs to another account.'}
        Stop-Process -Id $processId
    }
}
Write-Output 'Local model services stopped. The workbench and unrelated processes were not stopped.'
