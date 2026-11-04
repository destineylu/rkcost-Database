# Run from the signed-in Windows desktop PowerShell (not DevSpace/service).
# -Restart safely reloads both Python wrapper and its actual helper child.
# Does not modify the registry, database, Windows startup, or other services.
param([switch]$Restart)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$pythonw = Join-Path $root '.venv\Scripts\pythonw.exe'
$helper = Join-Path $root 'scripts\workbench\file_open_helper.py'
$heartbeat = Join-Path $root 'tmp\uiux\runtime\desktop-opener\heartbeat.json'
$session = (Get-Process -Id $PID).SessionId
if ($session -eq 0) {
    throw 'Please run this command in your signed-in Windows desktop PowerShell, not a background tool/service (Session 0).'
}
$desktop = @(Get-Process explorer -ErrorAction SilentlyContinue | Where-Object { $_.SessionId -eq $session })
if (-not $desktop) {
    throw 'Cannot find Windows Explorer in this session. Log into Windows normally and run the command in a desktop terminal.'
}
if (-not (Test-Path -LiteralPath $pythonw)) { throw "Python executable not found: $pythonw" }

$protocol = 2
function Get-HelperState {
    if (-not (Test-Path -LiteralPath $heartbeat)) { return $null }
    try { return (Get-Content -LiteralPath $heartbeat -Raw -Encoding UTF8 | ConvertFrom-Json) }
    catch { return $null }
}
function Test-Helper([bool]$RequireCurrent = $true) {
    $state = Get-HelperState
    if ($null -eq $state) { return $false }
    $alive = ($state.session -eq $session) -and
             ([math]::Abs(([DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000) - [double]$state.time) -lt 6)
    return ($alive -and ((-not $RequireCurrent) -or ([int]$state.protocol -ge $protocol)))
}

# A normal start also upgrades an obsolete helper. A green 8899 notification
# never proves that an old helper actually accepted a directory request.
$alive = Test-Helper $false
if ($alive -and -not (Test-Helper $true)) {
    Write-Output 'An older desktop helper was found; safely reloading it.'
    $Restart = $true
}
if ($Restart -and $alive) {
    # Windows may launch a venv pythonw.exe wrapper which forwards execution
    # to a second pythonw.exe process. The child holds the desktop helper lock.
    # Verify both belong to the exact helper command and the desktop session.
    $related = @(Get-CimInstance Win32_Process | Where-Object {
        $_.SessionId -eq $session -and
        $_.Name -in @('python.exe', 'pythonw.exe') -and
        [string]$_.CommandLine -like ('*' + $helper + '*')
    })
    $anchors = @($related | Where-Object { [string]$_.ExecutablePath -ieq $pythonw })
    if ($anchors.Count -ne 1) {
        throw '无法唯一确认融科文件助手启动进程；未结束任何Python进程。'
    }
    $anchor = $anchors[0]
    $children = @($related | Where-Object {
        [int]$_.ParentProcessId -eq [int]$anchor.ProcessId -and
        [int]$_.ProcessId -ne [int]$anchor.ProcessId
    })
    if ($related.Count -ne 1 + $children.Count -or $children.Count -gt 1) {
        throw '发现来源不明确的桌面助手关联进程，拒绝重启。'
    }
    # Stop the actual worker before the wrapper; never terminate unrelated Python.
    foreach ($child in $children) {
        if (Get-Process -Id $child.ProcessId -ErrorAction SilentlyContinue) {
            Stop-Process -Id $child.ProcessId -ErrorAction Stop
        }
    }
    # The launcher sometimes exits by itself as soon as its worker stops.
    if (Get-Process -Id $anchor.ProcessId -ErrorAction SilentlyContinue) {
        Stop-Process -Id $anchor.ProcessId -ErrorAction Stop
    }
    for ($i=0; $i -lt 40; $i++) {
        if (-not (Test-Helper $false)) { break }
        Start-Sleep -Milliseconds 250
    }
    if (Test-Helper $false) { throw '旧桌面文件助手仍在运行；未启动第二个实例。' }
}
if (Test-Helper $true) {
    Write-Output "RongKe file opener already running in Windows session $session (protocol $protocol)."
    exit 0
}
$startTime = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000
Start-Process -FilePath $pythonw -ArgumentList @('"' + $helper + '"') -WorkingDirectory $root -WindowStyle Normal
for ($i=0; $i -lt 40; $i++) {
    Start-Sleep -Milliseconds 250
    $state = Get-HelperState
    if ((Test-Helper $true) -and [double]$state.time -ge $startTime) {
        Write-Output "RongKe desktop file opener ready (Windows session $session; protocol $protocol)."
        Write-Output 'Return to the 8899 page and click the file or folder to open it.'
        exit 0
    }
}
throw "The desktop opener did not start correctly; inspect: $root\tmp\uiux\runtime\desktop-opener\opener.log"
