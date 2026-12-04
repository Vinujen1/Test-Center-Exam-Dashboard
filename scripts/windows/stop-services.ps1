<#
.SYNOPSIS
    Stops the student kiosk and the staff portal, and keeps them stopped.

.DESCRIPTION
    * Writes logs\STOPPED so the scheduled restart check does not start them again.
      start-services.ps1 removes it. (Signing out or shutting Windows down does NOT need
      this script; the services simply start again at the next sign-in / start-up.)
    * Stops the \TestCentre\ tasks if installed, then ends only processes that are THIS
      project's servers (command line "python ... -m app" / "-m app.admin") listening on
      the configured ports. Other programs are never stopped.
    * The HTTPS proxy (secure LAN mode) is ALWAYS looked for, even if HTTPS mode has since
      been turned off: its launcher ("python ... -m app.proxy") and every caddy.exe started
      with THIS project's deploy\caddy\Caddyfile are ended. Other Caddy instances are not.
    * Publishing is atomic: stopping mid-publish leaves the previous schedule active.
      If diagnose.ps1 then reports leftovers, an administrator runs
      "python -m app.publishing recover".
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param()

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$config = Read-KioskConfig
$flag = Get-StopFlag $config
if ($PSCmdlet.ShouldProcess($flag, 'Create stop flag')) {
    New-Item -ItemType Directory -Force -Path $config.LogDir | Out-Null
    Set-Content -LiteralPath $flag -Encoding ASCII -Value "Stopped by $env:USERNAME at $(Get-Date -Format s). Run Start-TestCentre.cmd to start again."
}

$allServices = @($script:Services + $script:ProxyService)
foreach ($svc in $allServices) {
    $task = Get-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task -ErrorAction SilentlyContinue
    if ($task -and $task.State -eq 'Running' -and $PSCmdlet.ShouldProcess($svc.Task, 'Stop scheduled task')) {
        Stop-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task
    }
}

$ports = @{ kiosk = $config.KioskPort; staff = $config.AdminPort }
foreach ($svc in $script:Services) {
    foreach ($owner in @(Get-PortOwner $ports[$svc.Key])) {
        if (-not (Test-IsOurServer $owner $svc)) {
            Write-Line WARN "Port $($owner.Port) is used by another program (process $($owner.ProcessId)); left alone."
            continue
        }
        if ($PSCmdlet.ShouldProcess("$($svc.Name) (process $($owner.ProcessId))", 'Stop process')) {
            Stop-Process -Id $owner.ProcessId -Force -ErrorAction SilentlyContinue
            # The venv launcher (parent) exits by itself when its child ends; stop it if not.
            $parent = Get-CimInstance Win32_Process -Filter "ProcessId=$($owner.ParentId)" -ErrorAction SilentlyContinue
            if ($parent -and $parent.CommandLine -match [regex]::Escape($script:BackendDir) -and $parent.CommandLine -match $svc.Pattern) {
                Stop-Process -Id $parent.ProcessId -Force -ErrorAction SilentlyContinue
            }
        }
    }
}

# HTTPS proxy: launcher first (so it cannot report a crash), then Caddy itself. Found by
# command line, not port, so an orphan or a Caddy from an earlier configuration is ended too.
$proxyFound = $false
foreach ($proc in @(Get-ProxyLaunchers) + @(Get-ProjectCaddy)) {
    $proxyFound = $true
    if ($PSCmdlet.ShouldProcess("$($script:ProxyService.Name) (process $($proc.ProcessId))", 'Stop process')) {
        Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue
    }
}

Start-Sleep -Seconds 2
foreach ($svc in $script:Services) {
    if (@(Get-PortOwner $ports[$svc.Key] | Where-Object { Test-IsOurServer $_ $svc }).Count -gt 0) {
        Write-Line FAIL "$($svc.Name) is still running. Try again, or restart the laptop."
    } else {
        Write-Line OK "$($svc.Name) is stopped."
    }
}
if (@(Get-ProxyLaunchers).Count + @(Get-ProjectCaddy).Count -gt 0) {
    Write-Line FAIL "$($script:ProxyService.Name) is still running. Try again, or restart the laptop."
} elseif ($proxyFound -or $config.HttpsEnabled) {
    Write-Line OK "$($script:ProxyService.Name) is stopped."
}
Write-Host "They stay stopped until Start-TestCentre.cmd is run."
