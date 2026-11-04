# Safely restart only the local 8899 Django preview.
# NEVER refresh the preview database or stop BGE 8891 / other Python services.
# Usage: .\scripts\workbench\restart-preview.ps1
# Dry run: .\scripts\workbench\restart-preview.ps1 -CheckOnly
param([switch]$CheckOnly)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$expectedPython = (Resolve-Path -LiteralPath (Join-Path $root '.venv\Scripts\python.exe')).Path
$startScript = Join-Path $PSScriptRoot 'start-preview.ps1'
$previewDb = Join-Path $root 'tmp\uiux\registry-preview.sqlite3'
$lockPath = Join-Path $root 'tmp\uiux\restart-preview.lock'

if (-not (Test-Path -LiteralPath $previewDb -PathType Leaf)) {
    throw '预览数据库不存在。为避免误创建或覆盖，已停止。'
}
if (-not (Test-Path -LiteralPath $startScript -PathType Leaf)) {
    throw '找不到 start-preview.ps1，已停止。'
}

function Test-LocalPort([int]$Port) {
    $client = [System.Net.Sockets.TcpClient]::new()
    try {
        return $client.ConnectAsync('127.0.0.1', $Port).Wait(1000)
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Get-PreviewProcesses {
    $result = @(Get-CimInstance Win32_Process | Where-Object {
        if ($_.Name -notin @('python.exe', 'pythonw.exe')) { return $false }
        $line = [string]$_.CommandLine
        return (
            $line -match '(?i)\bmanage\.py\s+runserver\s+127\.0\.0\.1:8899(?=\s|$)' -and
            $line -match '(?i)--settings(?:=|\s+)backend\.settings_ui_preview(?=\s|$)' -and
            $line -match '(?i)--noreload(?=\s|$)'
        )
    })
    return $result
}

function Assert-PreviewOwnership($matches) {
    if (@($matches).Count -eq 0) { return @() }
    $anchors = @($matches | Where-Object { [string]$_.ExecutablePath -ieq $expectedPython })
    if ($anchors.Count -ne 1) {
        throw '找到8899相关Python进程，但无法唯一确认其属于当前项目，拒绝结束任何进程。'
    }
    $anchorId = [int]$anchors[0].ProcessId
    $owned = @($matches | Where-Object {
        [int]$_.ProcessId -eq $anchorId -or [int]$_.ParentProcessId -eq $anchorId
    })
    if ($owned.Count -ne @($matches).Count) {
        throw '发现来源不明确的8899相关进程，为安全起见拒绝重启。'
    }
    return $owned
}

# A file-share lock prevents two simultaneous restart commands.
$lock = $null
try {
    try {
        $lock = [System.IO.File]::Open(
            $lockPath, [System.IO.FileMode]::OpenOrCreate,
            [System.IO.FileAccess]::ReadWrite, [System.IO.FileShare]::None)
    } catch [System.IO.IOException] {
        throw '另一个重启操作正在执行，请不要重复运行。'
    }

    $matches = @(Get-PreviewProcesses)
    $owned = @(Assert-PreviewOwnership $matches)
    $serving = Test-LocalPort 8899
    if ($serving -and $owned.Count -eq 0) {
        throw '8899端口已有服务，但无法确认是本项目的预览程序；未执行任何停止操作。'
    }
    if ($CheckOnly) {
        Write-Output ("检查完成：8899端口 {0}；已确认本项目进程 {1} 个；8891不会被停止。" -f
            $(if ($serving) { '正在服务' } else { '未监听' }), $owned.Count)
        foreach ($process in $owned) {
            Write-Output ("  8899 PID {0}（父进程 {1}）" -f $process.ProcessId, $process.ParentProcessId)
        }
        exit 0
    }

    if ($owned.Count -gt 0) {
        # Stop only known matching children, followed by the exact project Python launcher.
        $anchor = @($owned | Where-Object { [string]$_.ExecutablePath -ieq $expectedPython })[0]
        $children = @($owned | Where-Object { $_.ProcessId -ne $anchor.ProcessId })
        foreach ($process in $children) {
            if (Get-Process -Id $process.ProcessId -ErrorAction SilentlyContinue) {
                Stop-Process -Id $process.ProcessId -ErrorAction Stop
            }
        }
        if (Get-Process -Id $anchor.ProcessId -ErrorAction SilentlyContinue) {
            Stop-Process -Id $anchor.ProcessId -ErrorAction Stop
        }
        Write-Output '已停止经身份核实的8899预览进程；未触及8891。'
        for ($i = 0; $i -lt 30; $i++) {
            if (-not (Test-LocalPort 8899)) { break }
            Start-Sleep -Milliseconds 500
        }
        if (Test-LocalPort 8899) {
            throw '8899端口未释放，已停止；不会停止其他进程。'
        }
    } else {
        Write-Output '8899尚未运行，将直接启动。'
    }

    # No -Refresh, no database reset, no password reset.
    & $startScript

    if (-not (Test-LocalPort 8899)) {
        throw '8899没有成功启动，请检查 tmp\uiux\preview-error.log。'
    }
    $restarted = @(Assert-PreviewOwnership @(Get-PreviewProcesses))
    if ($restarted.Count -eq 0) {
        throw '8899端口已响应，但未验证为本项目的Django预览进程。'
    }
    Write-Output '8899安全重启成功：http://127.0.0.1:8899/'
    Write-Output '预览数据库及既有验收数据未执行重置；8891未被主动停止。'
} finally {
    if ($null -ne $lock) { $lock.Dispose() }
}
