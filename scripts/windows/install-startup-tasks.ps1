<#
.SYNOPSIS
    Registers two Windows Task Scheduler tasks that start the Test Centre services:
      \TestCentre\Kiosk        python -m app --no-reload   (student kiosk, port 8000)
      \TestCentre\StaffPortal  python -m app.admin          (staff portal, 127.0.0.1:8100)
    and, only when KIOSK_HTTPS_ENABLED=true (secure LAN mode, docs/lan-mode.md):
      \TestCentre\HttpsProxy   python -m app.proxy          (Caddy on KIOSK_HTTPS_BIND_HOST:443)

.DESCRIPTION
    REVIEW BEFORE RUNNING. Nothing is changed unless you run this script yourself.
    Preview first with -WhatIf. Remove everything with uninstall-startup-tasks.ps1.

    What each task does
      * Runs backend\.venv\Scripts\pythonw.exe (absolute path; no console window, no VS Code,
        no activated terminal) with working directory backend\.
      * Starts at sign-in of the chosen account (-Mode Logon, default, no admin needed) or
        at Windows start-up (-Mode Startup, needs an elevated PowerShell).
      * Restart: a second trigger re-runs the task every -RestartCheckMinutes minutes.
        "If already running: do not start a new instance" means this only starts a service
        that has stopped or crashed; a second copy is never created. The application also
        refuses to start if its port is taken (exit code 3, logged).
      * No 3-day time limit (Task Scheduler's default would stop the server after 72 h);
        keeps running on battery; normal process priority.
      * LAN mode: the kiosk waits up to KIOSK_LAN_WAIT_SECONDS (default 180) for the Wi-Fi
        address; if it never appears it exits (code 4) and the next restart check retries.

    It does NOT change power settings, the firewall, or any other Windows setting.

.PARAMETER Mode
    Logon   (default) start when -User signs in to Windows. No administrator rights.
    Startup start when Windows starts, before anyone signs in (S4U, no stored password).
            Requires an elevated PowerShell and, for -User, the "Log on as a batch job" right.

.PARAMETER User
    Account the services run as. Default: the current user. It needs Read & execute on the
    project folder, and Modify on data\ and logs\ (see docs/windows-deployment.md).

.PARAMETER Replace
    Overwrite existing \TestCentre\ tasks (otherwise the script stops if they exist).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\install-startup-tasks.ps1 -WhatIf
    powershell -ExecutionPolicy Bypass -File .\install-startup-tasks.ps1
#>
[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [ValidateSet('Logon', 'Startup')] [string]$Mode = 'Logon',
    [string]$User = "$env:USERDOMAIN\$env:USERNAME",
    [ValidateRange(1, 60)] [int]$RestartCheckMinutes = 5,
    [switch]$Replace
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

# ------------------------------------------------------------------ pre-flight checks
if (-not (Test-Path -LiteralPath $script:VenvPythonW)) {
    throw "Python environment not found: $script:VenvPythonW. Create backend\.venv first (README)."
}
$config = Read-KioskConfig
if (-not $config.EnvFileFound) { Write-Line WARN "backend\.env not found: secure defaults will be used." }
if (-not (Test-Path (Join-Path $config.FrontendDist 'index.html'))) {
    Write-Line WARN "Student frontend build missing ($($config.FrontendDist)). Run 'npm run build' in frontend\."
}
if (-not (Test-Path (Join-Path $config.PortalDist 'index.html'))) {
    Write-Line WARN "Staff portal build missing ($($config.PortalDist)). Run 'npm run build' in staff-portal\."
}
if ($config.ScheduleOverride) {
    throw "KIOSK_SCHEDULE_PATH is set in backend\.env. Remove it: it would make the kiosk ignore publications."
}
if ($config.HttpsEnabled) {
    if ($config.LanEnabled) { throw "KIOSK_HTTPS_ENABLED and KIOSK_LAN_ENABLED are both true. Set KIOSK_LAN_ENABLED=false." }
    $caddy = if ($config.CaddyExe) { $config.CaddyExe } else { (Get-Command caddy.exe -ErrorAction SilentlyContinue).Source }
    if (-not $caddy -or -not (Test-Path -LiteralPath $caddy)) { Write-Line WARN "caddy.exe not found: the HttpsProxy task will fail (exit code 6) until IT installs Caddy." }
    if ($Mode -eq 'Startup') { Write-Line WARN "The service account must be able to READ the certificate and key files." }
}
if ($Mode -eq 'Startup') {
    $admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
        [Security.Principal.WindowsBuiltInRole]::Administrator)
    if (-not $admin) { throw "-Mode Startup must be run from an elevated (Run as administrator) PowerShell." }
}
$existing = @(Get-ScheduledTask -TaskPath $script:TaskPath -ErrorAction SilentlyContinue)
if ($existing.Count -gt 0 -and -not $Replace) {
    throw "Tasks already exist in $($script:TaskPath). Use -Replace to update them, or uninstall-startup-tasks.ps1."
}

# ------------------------------------------------------------------ task definition
$settings = New-ScheduledTaskSettingsSet `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -DontStopOnIdleEnd `
    -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) `
    -Priority 5

if ($Mode -eq 'Logon') {
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType Interactive -RunLevel Limited
    $first = New-ScheduledTaskTrigger -AtLogOn -User $User
} else {
    $principal = New-ScheduledTaskPrincipal -UserId $User -LogonType S4U -RunLevel Limited
    $first = New-ScheduledTaskTrigger -AtStartup
}
$first.Delay = 'PT30S'  # let networking settle after start-up / sign-in

Write-Host ""
Write-Host "Project : $script:ProjectRoot"
Write-Host "Python  : $script:VenvPythonW"
Write-Host "Mode    : $Mode as $User; restart check every $RestartCheckMinutes min"
Write-Host "Kiosk   : $($config.KioskBindHost):$($config.KioskPort)  (LAN mode: $($config.LanEnabled))"
Write-Host "Staff   : 127.0.0.1:$($config.AdminPort)"
if ($config.HttpsEnabled) { Write-Host "HTTPS   : https://$($config.HttpsHostname):$($config.HttpsPort)/ on $($config.HttpsBindHost) (Caddy)" }
Write-Host ""

# A proxy task left from an earlier HTTPS configuration is removed when replacing.
if (-not $config.HttpsEnabled -and $Replace -and
    (Get-ScheduledTask -TaskPath $script:TaskPath -TaskName $script:ProxyService.Task -ErrorAction SilentlyContinue) -and
    $PSCmdlet.ShouldProcess("$($script:TaskPath)$($script:ProxyService.Task)", 'Unregister scheduled task (HTTPS mode is off)')) {
    Unregister-ScheduledTask -TaskPath $script:TaskPath -TaskName $script:ProxyService.Task -Confirm:$false
    Write-Line OK "Removed $($script:TaskPath)$($script:ProxyService.Task)"
}

foreach ($svc in (Get-Services $config)) {
    $action = New-ScheduledTaskAction -Execute $script:VenvPythonW -Argument $svc.Args `
        -WorkingDirectory $script:BackendDir
    # Repeats indefinitely on Windows 10/11 (no duration given); verify with diagnose.ps1.
    $repeat = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(2)) `
        -RepetitionInterval (New-TimeSpan -Minutes $RestartCheckMinutes)
    $description = "Ontario Tech Test Centre: $($svc.Name). Installed by scripts\windows\install-startup-tasks.ps1. " +
        "Stop with Stop-TestCentre.cmd (a scheduled restart then stays off until Start-TestCentre.cmd)."
    if ($PSCmdlet.ShouldProcess("$($script:TaskPath)$($svc.Task)", "Register scheduled task")) {
        Register-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task `
            -Action $action -Trigger @($first, $repeat) -Settings $settings -Principal $principal `
            -Description $description -Force | Out-Null
        Write-Line OK "Registered $($script:TaskPath)$($svc.Task)"
    }
}

Write-Host ""
Write-Host "Next: run Start-TestCentre.cmd (or sign out and in), then Check-Status.cmd."
Write-Host "Power settings and the firewall are NOT changed: see docs\windows-deployment.md."
