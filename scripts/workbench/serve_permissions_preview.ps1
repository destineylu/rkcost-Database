param()
$ErrorActionPreference='Stop'
$root=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$python=Join-Path $root '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python)) { $python='D:\程序\cost-database\.venv\Scripts\python.exe' }
$database=Join-Path $root 'tmp/permissions-preview/preview.sqlite3'
if (-not (Test-Path -LiteralPath $database)) { throw 'Run prepare_permissions_preview.py before starting.' }
if ($root -eq 'D:\程序\cost-database') { throw 'Use the isolated permissions worktree for acceptance.' }
$probe=New-Object System.Net.Sockets.TcpClient
try { if ($probe.ConnectAsync('127.0.0.1',8899).Wait(500)) { throw '8899 already has a listener. Inspect it before replacing any process.' } } catch [System.Management.Automation.MethodInvocationException] {} finally { $probe.Dispose() }
$server=Start-Process -FilePath $python -ArgumentList @('manage.py','runserver','127.0.0.1:8899','--noreload','--settings=backend.settings_permissions_preview') -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $root 'tmp/permissions-preview/server.out.log') -RedirectStandardError (Join-Path $root 'tmp/permissions-preview/server.err.log')
$server.Id | Set-Content -LiteralPath (Join-Path $root 'tmp/permissions-preview/server.pid')
Write-Output ('Permissions preview starting on 8899, PID '+$server.Id)
