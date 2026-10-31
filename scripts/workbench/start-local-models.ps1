$ErrorActionPreference='Stop'
$projectRoot=(Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$modelRoot=Join-Path $projectRoot 'runtime/local-models'
$binary=Join-Path $modelRoot 'llama/llama-server.exe'
$taskIdentity=[System.Security.Principal.WindowsIdentity]::GetCurrent().Name
# Filesystem rights are provisioned by the administrator, not rewritten by
# a limited unattended service every time the embedding process starts.
$keyPath=Join-Path $modelRoot 'service.key'
if (-not (Test-Path -LiteralPath $keyPath)) {
    $bytes=New-Object byte[] 48
    $generator=[System.Security.Cryptography.RandomNumberGenerator]::Create()
    $generator.GetBytes($bytes)
    $generator.Dispose()
    [Convert]::ToBase64String($bytes) | Set-Content -LiteralPath $keyPath -Encoding ascii
}
$manifest=Get-Content -LiteralPath (Join-Path $modelRoot 'manifest.json') -Raw | ConvertFrom-Json
foreach ($item in $manifest.files) {
    if($item.name -notin @('bge-small-zh-v1.5-q8_0.gguf','llama/llama-server.exe')){continue}
    $path=Join-Path $modelRoot $item.name
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $item.sha256) {throw "模型或程序指纹不符：$($item.name)"}
}
$running=Join-Path $modelRoot 'processes.json'
if (Test-Path -LiteralPath $running) {
    $prior=Get-Content -LiteralPath $running -Raw | ConvertFrom-Json
    foreach ($processId in @($prior.chat_pid,$prior.embedding_pid)) {
        if (-not $processId) {continue}
        $owned=Get-CimInstance Win32_Process -Filter "ProcessId=$processId" -ErrorAction SilentlyContinue
        if ($owned -and $owned.ExecutablePath -eq $binary) { Stop-Process -Id $processId -ErrorAction Stop }
    }
}
foreach ($port in @(8891)) { if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {throw "端口$port 已占用，不停止其他服务"} }
$common=@('--host','127.0.0.1','--api-key-file','service.key','--cors-origins','http://127.0.0.1:8876','--no-webui','--offline','--verbosity','1')
$embed=@('-m',('"'+(Join-Path $modelRoot 'bge-small-zh-v1.5-q8_0.gguf')+'"'),'--port','8891','--embedding','--pooling','cls','-c','2048','-b','2048','-ub','512','--threads','6','--alias','bge-small-zh-v1.5-q8_0')+$common
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$ep=Start-Process -WorkingDirectory $modelRoot -FilePath $binary -ArgumentList $embed -WindowStyle Hidden -RedirectStandardOutput (Join-Path $modelRoot "embedding-$stamp.out.log") -RedirectStandardError (Join-Path $modelRoot "embedding-$stamp.error.log") -PassThru
@{chat_pid=$null;embedding_pid=$ep.Id;host='127.0.0.1';started=$stamp} | ConvertTo-Json | Set-Content -LiteralPath $running
$modelHeaders=@{Authorization=('Bearer '+(Get-Content -LiteralPath $keyPath -Raw).Trim())}
$modelDeadline=(Get-Date).AddSeconds(45)
foreach ($modelPort in @(8891)) {
    $modelReady=$false
    while ((Get-Date) -lt $modelDeadline) {
        try {
            $modelHealth=Invoke-WebRequest -Uri "http://127.0.0.1:$modelPort/health" -Headers $modelHeaders -UseBasicParsing -TimeoutSec 1
            if ($modelHealth.StatusCode -eq 200) {$modelReady=$true;break}
        } catch { }
        Start-Sleep -Milliseconds 500
    }
    if (-not $modelReady) {throw "Local model service on port $modelPort did not become ready; inspect model logs."}
}
Write-Output '本地BGE语义服务8891已启动。Qwen3已停用；需求理解及排序采用明确授权的端脑云DeepSeek。'
