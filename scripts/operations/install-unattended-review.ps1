param([string]$Account='', [switch]$ValidateOnly)
$ErrorActionPreference='Stop'
$reviewRoot=(Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../..')).Path
$reviewAdmin=[System.Security.Principal.WindowsPrincipal]::new([System.Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
if($ValidateOnly){
    @{administrator=$reviewAdmin;account_configured=[bool]$Account;changes_performed=$false;mode='validation_only';requires='Administrator-selected service identity and filesystem grants'} | ConvertTo-Json
    exit 0
}
if(-not $reviewAdmin){throw 'Administrator privileges are required; no existing tasks or ACLs were changed.'}
if(-not $Account){throw 'Specify the enterprise service account; no account is created automatically.'}
$reviewSid=([System.Security.Principal.NTAccount]$Account).Translate([System.Security.Principal.SecurityIdentifier]).Value
if($reviewSid -eq 'S-1-5-18'){throw 'Do not run the review workbench as LocalSystem; use the selected limited service identity.'}
$reviewRuntime=Join-Path $reviewRoot 'runtime/registry'
$reviewConfig=Get-Content -LiteralPath (Join-Path $reviewRuntime 'operations/config.json') -Raw | ConvertFrom-Json
$reviewPythonHome=((Get-Content -LiteralPath (Join-Path $reviewRoot '.venv/pyvenv.cfg') | Where-Object {$_ -match '^home = '}) -replace '^home = ','').Trim()
if(-not (Test-Path -LiteralPath (Join-Path $reviewPythonHome 'python.exe'))){throw 'Python base path needs validation before granting access.'}
$reviewAclPlan=@(
    @{path=$reviewRoot;rights='RX'},@{path=$reviewPythonHome;rights='RX'},
    @{path=(Join-Path $reviewRoot '融科/融科');rights='RX'},@{path=(Join-Path $reviewRoot '融科/融科2025-2026合同成本');rights='RX'},
    @{path=$reviewRuntime;rights='M'},@{path=(Join-Path $reviewRuntime 'operations');rights='M'},
    @{path=(Join-Path $reviewRuntime 'model-provider/private');rights='RX'},
    @{path=(Join-Path $reviewRoot 'runtime/local-models');rights='M'},@{path=$reviewConfig.backup_store;rights='M'}
)
$reviewAclBefore=@()
foreach($entry in $reviewAclPlan){
    $resolved=(Resolve-Path -LiteralPath $entry.path).Path
    $reviewAclBefore+=@{path=$resolved;sddl=(Get-Acl -LiteralPath $resolved).Sddl}
}
$reviewStamp=[DateTime]::UtcNow.ToString('yyyyMMddTHHmmss')
$reviewAclBefore | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $reviewRuntime "review-launch/private/service-acl-before-$reviewStamp.json") -Encoding utf8
foreach($entry in $reviewAclPlan){
    & icacls $entry.path /grant "*${reviewSid}:(OI)(CI)$($entry.rights)" | Out-Null
    if($LASTEXITCODE -ne 0){throw 'Service account ACL grant failed; inspect saved ACL plan before continuing.'}
}
$reviewLogonType=if($reviewSid -in @('S-1-5-19','S-1-5-20')){'ServiceAccount'}else{'S4U'}
$reviewScript=Join-Path $reviewRoot 'scripts/operations/maintain.ps1'
$reviewAction=New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$reviewScript`"" -WorkingDirectory $reviewRoot
$reviewTriggers=@((New-ScheduledTaskTrigger -AtStartup),(New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(5) -RepetitionInterval (New-TimeSpan -Minutes 5)))
$reviewPrincipal=New-ScheduledTaskPrincipal -UserId $Account -LogonType $reviewLogonType -RunLevel Limited
$reviewSettings=New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 2) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName 'Rongke-Review-Unattended' -Action $reviewAction -Trigger $reviewTriggers -Principal $reviewPrincipal -Settings $reviewSettings -Description 'Existing review workbench; noninteractive startup and verified backup; no business approval' -Force | Out-Null
Start-ScheduledTask -TaskName 'Rongke-Review-Unattended'
Write-Output 'Unattended task registered. Verify its result and a real logged-off/reboot recovery before disabling the existing interactive task.'
