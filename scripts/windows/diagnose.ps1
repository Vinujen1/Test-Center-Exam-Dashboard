<#
.SYNOPSIS
    READ-ONLY health report for the Test Centre system. Safe to run at any time.

.DESCRIPTION
    Answers: Are the kiosk and staff portal running? Is the folder importer running? Which
    schedule (version, exam date) is live? When did the last import succeed or fail? Do both
    services use the same data folder? Are the web builds present? Is the LAN IP still
    assigned? Are the startup tasks installed? In secure LAN mode: does the kiosk listen
    only on the configured address, is the certificate usable, does HTTPS answer with a
    certificate this laptop trusts, and is plain HTTP refused?

    It only READS: backend\.env (non-secret KIOSK_* names), logs\*-status.json, logs\*.log,
    data\publish\active.json, data\publish\import-ledger.json, data\publish\uploads-ledger.json,
    listening ports, Task
    Scheduler and network settings, the TLS certificate (public part only, via
    python -m app.tls check), and calls /api/health (HTTPS: with full certificate checks).
    It never changes schedules, restarts services, opens firewall ports or changes Windows settings. It prints no
    student data (those files contain none).
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
. (Join-Path $PSScriptRoot '_common.ps1')

$script:Fails = 0
$script:Warns = 0
function Report([string]$level, [string]$text) {
    if ($level -eq 'FAIL') { $script:Fails++ }
    if ($level -eq 'WARN') { $script:Warns++ }
    Write-Line $level $text
}
function Read-Json([string]$path) {
    if (-not (Test-Path -LiteralPath $path)) { return $null }
    try { return (Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json) } catch { return 'damaged' }
}
function To-Local([string]$iso) {
    if (-not $iso) { return $null }
    try { return [DateTimeOffset]::Parse($iso, [Globalization.CultureInfo]::InvariantCulture).LocalDateTime } catch { return $null }
}
function Age([datetime]$when) {
    $s = [int]((Get-Date) - $when).TotalSeconds
    if ($s -lt 120) { return "$s s ago" }
    if ($s -lt 7200) { return "$([int]($s / 60)) min ago" }
    return "$($when.ToString('yyyy-MM-dd HH:mm'))"
}
$ExitCodes = @{
    0 = 'finished normally (or stopped on purpose by Stop-TestCentre)'
    1 = 'crashed: see the service log'
    2 = 'backend\.env has an invalid setting: see logs\<service>-startup-error.log'
    3 = 'its port was already in use (already running, or another program)'
    4 = 'the configured LAN IP is not assigned to this laptop'
    5 = 'HTTPS certificate configuration is not usable: run python -m app.tls check'
    267009 = 'is running'
    267011 = 'has not run yet'
}
$ImportMeaning = @{
    published      = 'live now'
    scheduled      = 'stored; goes live on its exam date'
    no_new_records = 'nothing new (all records were already in that day''s schedule)'
    draft_created  = 'checked; waiting for an Admin to publish it in the Staff Portal'
    duplicate      = 'same file as an earlier draft'
    conflict       = 'REJECTED: conflicts with that day''s schedule; nothing was changed'
    rejected       = 'REJECTED: the workbook cannot be used; nothing was changed'
    refused        = 'REFUSED: not a usable .xlsx file (too large, not a workbook...)'
    past_date      = 'REFUSED: that folder''s date has already passed'
    error          = 'FAILED unexpectedly; retried automatically every 5 minutes'
}
$GoodImports = @('published', 'scheduled', 'no_new_records', 'draft_created', 'duplicate')

$config = Read-KioskConfig
$now = Get-Date
Write-Host ""
Write-Host "Test Centre health report - $($now.ToString('yyyy-MM-dd HH:mm:ss')) on $env:COMPUTERNAME" -ForegroundColor Cyan
Write-Host "Project: $script:ProjectRoot"
Write-Host ""

# ------------------------------------------------------------------ configuration
Write-Host "Configuration" -ForegroundColor Cyan
if (-not $config.EnvFileFound) { Report WARN "backend\.env not found: defaults in use." }
Report INFO "Mode: KIOSK_ENV=$($config.Env), staff sign-in=$($config.AdminAuth), automatic dated publishing=$($config.AutoDated)"
if ($config.AdminAuth -eq 'development') { Report WARN "Development sign-in is ON: testing only, not approved for real student data." }
if ($config.AdminAuth -eq 'none') { Report WARN "Staff sign-in is not configured: the Staff Portal refuses every request (docs/authentication.md)." }
if ($config.AdminAuth -eq 'entra') {
    # Read-only: settings and credential file only. Never prints the secret or key.
    if (Test-Path -LiteralPath $script:VenvPython) {
        Push-Location $script:BackendDir
        try { $entraOut = @(& $script:VenvPython -m app.admin.entra check 2>&1 | ForEach-Object { "$_" }) } finally { Pop-Location }
        if ($LASTEXITCODE -eq 0) {
            Report OK "Microsoft Entra ID sign-in is configured (settings and credential usable)."
        } else {
            Report FAIL "Microsoft Entra ID sign-in is NOT usable: the Staff Portal will not start. Details:"
        }
        foreach ($line in $entraOut) { Write-Host "         $line" }
    } else {
        Report WARN "Microsoft Entra ID sign-in is selected, but the Python environment was not found to check it."
    }
}
if ($config.HttpsEnabled) {
    Report INFO "Secure LAN mode (HTTPS) is ON: the kiosk serves https://$($config.HttpsHostname):$($config.KioskPort)/ only."
    if ($config.LanEnabled) { Report FAIL "KIOSK_LAN_ENABLED and KIOSK_HTTPS_ENABLED are both true: the services refuse to start. Set KIOSK_LAN_ENABLED=false." }
}
if ($config.ScheduleOverride) { Report FAIL "KIOSK_SCHEDULE_PATH is set: the kiosk would ignore publications. Remove it from backend\.env." }
foreach ($svc in 'kiosk', 'staff') {
    $err = Join-Path $script:ProjectRoot "logs\$svc-startup-error.log"
    if (Test-Path -LiteralPath $err) {
        Report FAIL "$svc could not start because of its configuration:"
        Get-Content -LiteralPath $err | ForEach-Object { Write-Host "         $_" }
    }
}
if (Test-Path -LiteralPath (Get-StopFlag $config)) {
    Report WARN "Services were STOPPED on purpose (Stop-TestCentre). Run Start-TestCentre.cmd to start them."
}
Write-Host ""

# ------------------------------------------------------------------ services
$kioskStatus = Read-Json (Join-Path $config.LogDir 'kiosk-status.json')
$staffStatus = Read-Json (Join-Path $config.LogDir 'staff-status.json')
$checks = @(
    @{ Svc = $script:Services[0]; Host = $config.KioskBindHost; Port = $config.KioskPort; Status = $kioskStatus },
    @{ Svc = $script:Services[1]; Host = '127.0.0.1';           Port = $config.AdminPort; Status = $staffStatus }
)
foreach ($c in $checks) {
    $svc = $c.Svc
    Write-Host $svc.Name -ForegroundColor Cyan
    $owners = @(Get-PortOwner $c.Port)
    $ours = @($owners | Where-Object { Test-IsOurServer $_ $svc })
    if ($ours.Count -eq 0 -and $owners.Count -gt 0) {
        Report FAIL "Port $($c.Port) is used by another program (process $($owners[0].ProcessId)), not the $($svc.Name)."
    } elseif ($ours.Count -eq 0) {
        Report FAIL "Not running (nothing is listening on port $($c.Port))."
    } else {
        $addresses = ($ours | ForEach-Object { $_.Address } | Sort-Object -Unique) -join ', '
        Report OK "Running (process $($ours[0].ProcessId)), listening on $addresses`:$($c.Port)"
        if ($svc.Key -eq 'staff' -and @($ours | Where-Object { $_.Address -ne '127.0.0.1' }).Count -gt 0) {
            Report FAIL "Staff Portal is listening on a non-local address. It must be 127.0.0.1 only."
        }
        if ($svc.Key -eq 'kiosk' -and @($ours | Where-Object { $_.Address -in @('0.0.0.0', '::') }).Count -gt 0) {
            Report FAIL "Kiosk is listening on ALL addresses. It must use only KIOSK_LAN_HOST or 127.0.0.1."
        }
        if ($svc.Key -eq 'kiosk' -and $config.HttpsEnabled -and @($ours | Where-Object { $_.Address -ne $config.HttpsBindHost }).Count -gt 0) {
            Report FAIL "HTTPS mode, but the kiosk listens on $addresses instead of KIOSK_HTTPS_BIND_HOST ($($config.HttpsBindHost)): it is running with old settings. Run Stop-TestCentre.cmd, then Start-TestCentre.cmd."
        }
    }
    if ($svc.Key -eq 'kiosk' -and $config.HttpsEnabled) {
        $https = Test-HttpsHealth $config
        if ($https.Ok) { Report OK "Answering over HTTPS with a certificate this laptop trusts: $($https.Detail)" }
        elseif ($ours.Count -gt 0) { Report FAIL "Not answering over HTTPS: $($https.Detail)" }
        if ($ours.Count -gt 0) {
            if (Test-PlainHttpRefused $config) { Report OK "Plain HTTP on port $($c.Port) gets no answer (HTTPS only)." }
            else { Report FAIL "Plain HTTP on port $($c.Port) is answered: the kiosk is NOT in HTTPS mode. Restart the services." }
        }
    } elseif (Test-Health $c.Host $c.Port) {
        Report OK "Answering: http://$($c.Host):$($c.Port)/api/health"
    } elseif ($ours.Count -gt 0) {
        Report FAIL "Listening but not answering http://$($c.Host):$($c.Port)/api/health. Check logs\$($svc.Key).log."
    }
    $st = $c.Status
    if ($st -eq 'damaged') {
        Report WARN "Status file is unreadable."
    } elseif ($null -eq $st) {
        Report WARN "No status file yet in $($config.LogDir) (service never started with this version, or uses another log folder)."
    } else {
        $updated = To-Local $st.updated_at
        if ($st.state -eq 'stopped') {
            Report INFO "Last stopped cleanly $(Age $updated)."
        } elseif ($updated -and ((Get-Date) - $updated).TotalSeconds -gt 90) {
            Report WARN "Status last updated $(Age $updated): the service may have stopped or crashed."
        }
        if ($svc.Key -eq 'kiosk') {
            if ($config.HttpsEnabled -and $st.state -eq 'running' -and -not ($st.PSObject.Properties.Name -contains 'https_enabled' -and $st.https_enabled)) {
                Report FAIL "The running kiosk was started WITHOUT HTTPS mode. Run Stop-TestCentre.cmd, then Start-TestCentre.cmd."
            }
            if ($st.frontend_build_found) { Report OK "Student web pages found." } else { Report FAIL "Student web pages missing ($($st.frontend_dist)): run 'npm run build' in frontend\." }
            if ($st.schedule_override) { Report FAIL "Kiosk is using the KIOSK_SCHEDULE_PATH development override." }
            if (-not ($st.PSObject.Properties.Name -contains 'uploads_importer_enabled')) {
                Report WARN "The running kiosk is an older version without the uploads folder. Run Stop-TestCentre.cmd, then Start-TestCentre.cmd."
            } elseif (-not $st.uploads_importer_enabled) {
                Report WARN "Uploads folder importing is turned OFF (KIOSK_UPLOADS_AUTO_IMPORT=false)."
            } elseif ($st.state -eq 'running') {
                $scan = To-Local $st.uploads_last_scan_at
                if (-not $st.uploads_importer_running) { Report FAIL "Uploads folder importer has stopped. Restart the services." }
                elseif ($scan -and ((Get-Date) - $scan).TotalSeconds -le 60) { Report OK "Uploads folder importer running (last looked $(Age $scan))." }
                elseif ($scan) { Report WARN "Uploads folder importer last looked $(Age $scan)." }
                if ($st.uploads_last_scan_error) { Report WARN "Last uploads scan failed ($($st.uploads_last_scan_error)); see logs\kiosk.log." }
            }
        } else {
            if ($st.portal_build_found) { Report OK "Staff portal pages found." } else { Report FAIL "Staff portal pages missing: run 'npm run build' in staff-portal\." }
            if (-not $st.importer_enabled) {
                Report WARN "Folder importer is turned OFF (KIOSK_STAFF_FOLDER_IMPORT=false)."
            } elseif ($st.state -eq 'running') {
                $scan = To-Local $st.importer_last_scan_at
                if (-not $st.importer_running) { Report FAIL "Folder importer has stopped. Restart the services." }
                elseif ($scan -and ((Get-Date) - $scan).TotalSeconds -le 60) { Report OK "Folder importer running (last looked $(Age $scan))." }
                elseif ($scan) { Report WARN "Folder importer last looked $(Age $scan)." }
                if ($st.importer_last_scan_error) { Report WARN "Last folder scan failed ($($st.importer_last_scan_error)); see logs\staff.log." }
            }
        }
    }
    $task = Get-ScheduledTask -TaskPath $script:TaskPath -TaskName $svc.Task -ErrorAction SilentlyContinue
    if ($task) {
        $info = Get-ScheduledTaskInfo -TaskPath $script:TaskPath -TaskName $svc.Task
        $meaning = $ExitCodes[[int]$info.LastTaskResult]
        if (-not $meaning) { $meaning = "code $($info.LastTaskResult)" }
        $repeat = @($task.Triggers | Where-Object { $_.Repetition -and $_.Repetition.Interval }).Count -gt 0
        Report INFO "Startup task: $($task.State); last run $($info.LastRunTime): $meaning; restart check: $repeat"
        if ($task.Actions[0].Execute -ne $script:VenvPythonW) { Report WARN "Startup task runs '$($task.Actions[0].Execute)', not this project's Python. Reinstall the task." }
    } else {
        Report INFO "No startup task installed (start manually with Start-TestCentre.cmd)."
    }
    Write-Host ""
}

# ------------------------------------------------------------------ same data folder
Write-Host "Data folder" -ForegroundColor Cyan
Report INFO "Configured: $($config.DataDir)"
if (-not (Test-Path -LiteralPath $config.DataDir)) { Report FAIL "The data folder does not exist." }
$dirs = @(@($kioskStatus, $staffStatus) | Where-Object { $_ -and $_ -ne 'damaged' } | ForEach-Object { $_.data_dir })
if ($dirs.Count -eq 2 -and $dirs[0] -ne $dirs[1]) {
    Report FAIL "Kiosk and Staff Portal use DIFFERENT data folders:`n         kiosk: $($dirs[0])`n         staff: $($dirs[1])"
} elseif ($dirs.Count -ge 1 -and @($dirs | Where-Object { $_ -ne $config.DataDir }).Count -gt 0) {
    Report WARN "A running service uses $($dirs[0]), not the configured folder. Restart the services."
} elseif ($dirs.Count -eq 2) {
    Report OK "Both services use the same data folder."
}
Write-Host ""

# ------------------------------------------------------------------ live schedule
Write-Host "Live schedule" -ForegroundColor Cyan
$active = Read-Json (Join-Path $config.DataDir 'publish\active.json')
if ($active -eq 'damaged') {
    Report FAIL "active.json is damaged. An Admin must roll back to a known version in the Staff Portal."
} elseif ($null -eq $active) {
    Report WARN "Nothing has been published yet: iPads show 'Exam information is not available right now'."
} else {
    $when = To-Local $active.activated_at
    Report INFO "Active version $($active.version_id) ($($active.action) $(Age $when))"
    if ($active.exam_date) {
        if ($active.exam_date -eq $now.ToString('yyyy-MM-dd')) {
            Report OK "Exam date $($active.exam_date) = today: students are being served."
        } else {
            Report WARN "Active schedule is for $($active.exam_date), not today: iPads show 'Exam information is not available right now'."
        }
    } else {
        Report INFO "Admin-published schedule (no exam date): served every day until replaced."
    }
    if ($kioskStatus -and $kioskStatus -ne 'damaged' -and $kioskStatus.state -eq 'running') {
        if ($kioskStatus.serving_version -eq $active.version_id) {
            Report OK "The kiosk is serving this version."
        } elseif (-not ($active.exam_date -and $active.exam_date -ne $now.ToString('yyyy-MM-dd'))) {
            Report WARN "The kiosk is serving '$($kioskStatus.serving_version)' (last check: $($kioskStatus.last_check_result)). It retries every few seconds; if this persists see logs\kiosk.log."
        }
    }
}
$datedDir = Join-Path $config.DataDir 'publish\dated'
if (Test-Path -LiteralPath $datedDir) {
    $upcoming = @(Get-ChildItem -LiteralPath $datedDir -Filter '*.json' | Where-Object { $_.BaseName -gt $now.ToString('yyyy-MM-dd') } | Sort-Object BaseName | Select-Object -First 5)
    foreach ($u in $upcoming) { Report INFO "Scheduled for a future day: $($u.BaseName)" }
}
Write-Host ""

# ------------------------------------------------------------------ imports
Write-Host "Excel imports: uploads folder (data\uploads)" -ForegroundColor Cyan
$UploadMeaning = @{
    detected              = 'found; waiting for the copy to finish'
    waiting               = 'waiting: still being copied or open in Excel'
    processing            = 'being imported'
    retrying              = 'temporary file-access problem; retried automatically'
    published             = 'imported for its day, loaded and verified by the kiosk'
    published_unconfirmed = 'published, but the kiosk has NOT confirmed it yet'
    no_new_records        = 'already imported (nothing new)'
    conflict              = 'REJECTED: conflicts with records already published; nothing changed'
    rejected              = 'REJECTED: the workbook cannot be used; nothing changed'
    failed                = 'FAILED: needs attention (see data\uploads\IMPORT-STATUS.txt)'
}
$uploadsLedger = Read-Json (Join-Path $config.DataDir 'publish\uploads-ledger.json')
if ($uploadsLedger -eq 'damaged') {
    Report FAIL "The uploads record (data\publish\uploads-ledger.json) is unreadable. Imports continue, but workbooks still in data\uploads may be imported again for today: ask IT (docs/publishing.md)."
} elseif ($null -eq $uploadsLedger -or $null -eq $uploadsLedger.entries) {
    Report INFO "No workbooks have been copied into data\uploads yet."
} else {
    $recent = @($uploadsLedger.entries.PSObject.Properties | ForEach-Object { $_.Value } |
        Where-Object { -not $_.missing } | Sort-Object { $_.at } -Descending | Select-Object -First 10)
    foreach ($u in $recent) {
        $meaning = $UploadMeaning[$u.status]; if (-not $meaning) { $meaning = $u.status }
        $level = switch ($u.status) {
            { $_ -in 'published', 'no_new_records' } { 'OK' }
            { $_ -in 'conflict', 'rejected', 'failed' } { 'FAIL' }
            { $_ -in 'waiting', 'retrying', 'published_unconfirmed' } { 'WARN' }
            default { 'INFO' }
        }
        Report $level "$($u.file) (exam day $($u.exam_date)) $(Age (To-Local $u.at)) - $meaning [$($u.detail)]"
    }
}
Write-Host ""
Write-Host "Excel imports: incoming folder (advanced: drafts and dated folders)" -ForegroundColor Cyan
$ledger = Read-Json (Join-Path $config.DataDir 'publish\import-ledger.json')
if ($ledger -eq 'damaged') {
    Report WARN "The import record is unreadable (imports still work; it is rebuilt)."
} elseif ($null -eq $ledger -or $null -eq $ledger.entries) {
    Report INFO "No files have been imported from the incoming folder yet."
} else {
    $entries = @($ledger.entries.PSObject.Properties | ForEach-Object { $_.Value } | Sort-Object { $_.at } -Descending)
    $lastGood = $entries | Where-Object { $GoodImports -contains $_.status } | Select-Object -First 1
    $lastBad = $entries | Where-Object { $GoodImports -notcontains $_.status } | Select-Object -First 1
    if ($lastGood) { Report OK "Last successful: $($lastGood.file) $(Age (To-Local $lastGood.at)) - $($ImportMeaning[$lastGood.status])" }
    if ($entries.Count -gt 0 -and $GoodImports -notcontains $entries[0].status) {
        Report FAIL "MOST RECENT import failed: $($entries[0].file) - $($ImportMeaning[$entries[0].status]) [$($entries[0].detail)]. Details: Staff Portal > Validation results."
    } elseif ($lastBad) {
        Report INFO "Last failure (older): $($lastBad.file) $(Age (To-Local $lastBad.at)) - $($ImportMeaning[$lastBad.status])"
    }
}
Write-Host ""

# ------------------------------------------------------------------ network
Write-Host "Network (iPads)" -ForegroundColor Cyan
if ($config.HttpsEnabled) {
    $assigned = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -eq $config.HttpsBindHost })
    if ($assigned.Count -gt 0) {
        Report OK "KIOSK_HTTPS_BIND_HOST $($config.HttpsBindHost) is assigned to '$($assigned[0].InterfaceAlias)'. iPad address: https://$($config.HttpsHostname):$($config.KioskPort)/"
    } else {
        Report FAIL "KIOSK_HTTPS_BIND_HOST $($config.HttpsBindHost) is NOT assigned to this laptop. The laptop's IP changed or Wi-Fi is off: ask IT (the DNS name must point to the new address too)."
    }
    try {
        $dns = @(Resolve-DnsName -Name $config.HttpsHostname -Type A -ErrorAction Stop | Where-Object { $_.IPAddress } | ForEach-Object { $_.IPAddress })
        if ($dns -contains $config.HttpsBindHost) { Report OK "DNS: $($config.HttpsHostname) -> $($dns -join ', ')" }
        else { Report FAIL "DNS: $($config.HttpsHostname) points to $($dns -join ', '), not $($config.HttpsBindHost). Ask IT to update the DNS record." }
    } catch {
        Report FAIL "DNS: $($config.HttpsHostname) does not resolve on this network. Ask IT to create the DNS record."
    }
    if (Test-Path -LiteralPath $script:VenvPython) {
        Push-Location $script:BackendDir
        try { $tls = @(& $script:VenvPython -m app.tls check 2>&1 | ForEach-Object { "$_" }); $tlsCode = $LASTEXITCODE } finally { Pop-Location }
        if ($tlsCode -eq 0) { Report OK "Certificate configuration is usable." } else { Report FAIL "Certificate configuration is NOT usable:" }
        $tls | Where-Object { $_ -match '^(WARN|FAIL)' } | ForEach-Object { Write-Host "         $_" }
        if (@($tls | Where-Object { $_ -match '^WARN' }).Count -gt 0) { $script:Warns++ }
    }
    $rules = @(Get-NetFirewallRule -DisplayName 'Exam Kiosk*' -ErrorAction SilentlyContinue)
    if ($rules.Count -eq 0) { Report WARN "No 'Exam Kiosk' firewall rule found: iPads may be blocked on TCP $($config.KioskPort) (IT installs it)." }
    else { foreach ($r in $rules) { Report INFO "Firewall rule present: $($r.DisplayName) (enabled: $($r.Enabled))" } }
    $blocks = @(Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*python*' })
    if ($blocks.Count -gt 0) { Report WARN "$($blocks.Count) inbound BLOCK rule(s) for Python exist; they override allow rules (ask IT)." }
} elseif (-not $config.LanEnabled) {
    Report INFO "LAN mode is OFF: the kiosk is only reachable on this laptop (http://127.0.0.1:$($config.KioskPort)/)."
} else {
    $assigned = @(Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -eq $config.LanHost })
    if ($assigned.Count -gt 0) {
        Report OK "KIOSK_LAN_HOST $($config.LanHost) is assigned to '$($assigned[0].InterfaceAlias)'. iPad address: http://$($config.LanHost):$($config.KioskPort)/"
    } else {
        $current = (Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue | Where-Object { $_.IPAddress -notlike '127.*' -and $_.IPAddress -notlike '169.254.*' } | ForEach-Object { "$($_.IPAddress) ($($_.InterfaceAlias))" }) -join ', '
        Report FAIL "KIOSK_LAN_HOST $($config.LanHost) is NOT assigned to this laptop (now: $current). The laptop's IP changed or Wi-Fi is off: see the staff guide."
    }
    $rules = @(Get-NetFirewallRule -DisplayName 'Exam Kiosk LAN test*' -ErrorAction SilentlyContinue)
    if ($rules.Count -eq 0) { Report WARN "No 'Exam Kiosk LAN test' firewall rule found: iPads may be blocked (IT installs it)." }
    else { Report INFO "Firewall rule present: $($rules[0].DisplayName) (enabled: $($rules[0].Enabled))" }
    $blocks = @(Get-NetFirewallRule -Direction Inbound -Action Block -Enabled True -ErrorAction SilentlyContinue | Where-Object { $_.DisplayName -like '*python*' })
    if ($blocks.Count -gt 0) { Report WARN "$($blocks.Count) inbound BLOCK rule(s) for Python exist; they override allow rules (ask IT)." }
}
Write-Host ""

# ------------------------------------------------------------------ recent errors
Write-Host "Recent errors in the logs" -ForegroundColor Cyan
$found = $false
foreach ($svc in 'kiosk', 'staff') {
    $log = Join-Path $config.LogDir "$svc.log"
    if (Test-Path -LiteralPath $log) {
        $errors = @(Get-Content -LiteralPath $log -Tail 400 | Where-Object { $_ -match ' (ERROR|CRITICAL) ' } | Select-Object -Last 3)
        foreach ($e in $errors) { Write-Host "         [$svc] $e"; $found = $true }
    }
}
if (-not $found) { Report OK "No recent errors." }
Write-Host ""

# ------------------------------------------------------------------ summary
if ($script:Fails -gt 0) {
    Write-Host "RESULT: $($script:Fails) problem(s) need attention, $($script:Warns) warning(s). See the staff guide's troubleshooting table." -ForegroundColor Red
} elseif ($script:Warns -gt 0) {
    Write-Host "RESULT: working, with $($script:Warns) warning(s) to read above." -ForegroundColor Yellow
} else {
    Write-Host "RESULT: everything looks healthy." -ForegroundColor Green
}
