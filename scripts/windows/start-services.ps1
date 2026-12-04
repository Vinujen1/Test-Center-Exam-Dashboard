<#
.SYNOPSIS
    Starts the student kiosk and the staff portal (if not already running), then checks them.

.DESCRIPTION
    * Removes the "stopped by staff" flag left by stop-services.ps1.
    * If the \TestCentre\ tasks are installed, starts them (Task Scheduler never starts a
      second copy). Otherwise starts backend\.venv\Scripts\pythonw.exe directly, hidden.
    * A service whose port is already served by this project is left alone (no duplicates).
    * Secure LAN mode (KIOSK_HTTPS_ENABLED=true, docs/lan-mode.md): the certificate is
      checked first (python -m app.tls check); if it is not usable the kiosk is NOT started
      (the kiosk refuses too, exit code 5). The kiosk then serves HTTPS only and is checked
      at https://<hostname>:<port>/ with full certificate validation by Windows.
    * Never changes schedules, the firewall, certificates, or Windows settings.
#>
[CmdletBinding()]
param([int]$WaitSeconds = 45)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '_common.ps1')

$config = Read-KioskConfig
if ($config.HttpsEnabled -and $config.LanEnabled) {
    Write-Line FAIL "backend\.env turns on BOTH KIOSK_HTTPS_ENABLED and KIOSK_LAN_ENABLED. Set KIOSK_LAN_ENABLED=false (HTTPS replaces it). Nothing was started."
    exit 2
}
$flag = Get-StopFlag $config
if (Test-Path -LiteralPath $flag) {
    Remove-Item -LiteralPath $flag
    Write-Line INFO "Cleared the 'stopped by staff' flag."
}

$ports = @{ kiosk = $config.KioskPort; staff = $config.AdminPort }
$hosts = @{ kiosk = $config.KioskBindHost; staff = '127.0.0.1' }
$skipped = @()

foreach ($svc in $script:Services) {
    $owners = @(Get-PortOwner $ports[$svc.Key])
    if ($owners.Count -gt 0) {
        $ours = @($owners | Where-Object { Test-IsOurServer $_ $svc })
        if ($ours.Count -gt 0) {
            Write-Line OK "$($svc.Name) is already running."
            if ($svc.Key -eq 'kiosk' -and @($ours | Where-Object { $_.Address -ne $hosts.kiosk }).Count -gt 0) {
                Write-Line WARN "The kiosk is running with OLD network settings (listening on $(($ours.Address | Sort-Object -Unique) -join ', '), configured: $($hosts.kiosk)). Run Stop-TestCentre.cmd, then Start-TestCentre.cmd."
            }
        } else {
            Write-Line FAIL "$($svc.Name): port $($ports[$svc.Key]) is used by another program (process $($owners[0].ProcessId)). Not started."
        }
        continue
    }
    if ($svc.Key -eq 'kiosk' -and $config.HttpsEnabled) {
        if (-not (Test-Path -LiteralPath $script:VenvPython)) {
            Write-Line FAIL "Python environment not found: $script:VenvPython"
            $skipped += $svc; continue
        }
        Write-Line INFO "Secure LAN mode: checking the HTTPS certificate..."
        Push-Location $script:BackendDir
        try { & $script:VenvPython -m app.tls check | ForEach-Object { Write-Host "         $_" } } finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) {
            Write-Line FAIL "$($svc.Name) NOT started: the certificate configuration is not usable (see above). iPads cannot connect until IT fixes it."
            $skipped += $svc; continue
        }
    }
    $task = Get-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task -ErrorAction SilentlyContinue
    if ($task) {
        Start-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task
        Write-Line INFO "$($svc.Name): started by Task Scheduler."
    } elseif (Test-Path -LiteralPath $script:VenvPythonW) {
        Start-Process -FilePath $script:VenvPythonW -ArgumentList $svc.Args `
            -WorkingDirectory $script:BackendDir -WindowStyle Hidden
        Write-Line INFO "$($svc.Name): started (no startup task installed)."
    } else {
        Write-Line FAIL "Python environment not found: $script:VenvPythonW"
    }
}

# ------------------------------------------------------------------ wait for health
function Test-ServiceHealth($svc) {
    if ($svc.Key -eq 'kiosk') { return (Test-KioskHealth $config) }
    return (Test-Health $hosts[$svc.Key] $ports[$svc.Key])
}
$deadline = (Get-Date).AddSeconds($WaitSeconds)
$pending = @($script:Services | Where-Object { $skipped -notcontains $_ })
while ($pending.Count -gt 0 -and (Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    $pending = @($pending | Where-Object { -not (Test-ServiceHealth $_) })
}
foreach ($svc in $script:Services) {
    if ($skipped -contains $svc) { continue }
    $secure = ($svc.Key -eq 'kiosk' -and $config.HttpsEnabled)
    if ($pending -contains $svc) {
        if ($secure) {
            Write-Line FAIL "$($svc.Name) did not answer over HTTPS within $WaitSeconds s: $((Test-HttpsHealth $config).Detail). See logs\kiosk.log, or run Check-Status.cmd."
        } else {
            Write-Line FAIL "$($svc.Name) did not answer within $WaitSeconds s. Run Check-Status.cmd for the reason."
        }
    } elseif ($secure) {
        Write-Line OK "$($svc.Name) is answering on https://$($config.HttpsHostname):$($config.KioskPort)/ (certificate verified by Windows)"
    } else {
        Write-Line OK "$($svc.Name) is answering on http://$($hosts[$svc.Key]):$($ports[$svc.Key])/"
    }
}
