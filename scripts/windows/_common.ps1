# Shared helpers for the Test Centre Windows scripts. Dot-sourced; does nothing by itself.
# Windows PowerShell 5.1 compatible. ASCII only.

Set-StrictMode -Version 2.0

$script:ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$script:BackendDir  = Join-Path $script:ProjectRoot 'backend'
$script:VenvPythonW = Join-Path $script:BackendDir '.venv\Scripts\pythonw.exe'
$script:VenvPython  = Join-Path $script:BackendDir '.venv\Scripts\python.exe'
$script:EnvFile     = Join-Path $script:BackendDir '.env'
$script:TaskPath    = '\TestCentre\'

# The two services. Arguments must match what install-startup-tasks.ps1 registers.
# Exe + Pattern identify the process that LISTENS on the service's port. In secure LAN
# mode the kiosk itself serves HTTPS (no extra program), so the list never changes.
$script:Services = @(
    [pscustomobject]@{ Key = 'kiosk'; Name = 'Student kiosk'; Task = 'Kiosk';       Args = '-m app --no-reload'; Exe = 'python'; Pattern = '-m app( |$|")(?!\.admin)' },
    [pscustomobject]@{ Key = 'staff'; Name = 'Staff Portal';  Task = 'StaffPortal'; Args = '-m app.admin';       Exe = 'python'; Pattern = '-m app\.admin' }
)
function Read-KioskConfig {
    <# Reads ONLY the non-secret KIOSK_* settings these scripts need from backend\.env,
       applying the same defaults and relative-path rule as the application. #>
    $values = @{}
    if (Test-Path -LiteralPath $script:EnvFile) {
        foreach ($line in Get-Content -LiteralPath $script:EnvFile) {
            if ($line -match '^\s*(KIOSK_[A-Z_]+)\s*=\s*(.*?)\s*$') {
                $values[$Matches[1]] = $Matches[2].Trim('"').Trim("'")
            }
        }
    }
    function Get-Value([string]$name, [string]$default) {
        if ($values.ContainsKey($name) -and $values[$name] -ne '') { return $values[$name] }
        return $default
    }
    function Resolve-AppPath([string]$value) {
        if ([System.IO.Path]::IsPathRooted($value)) { return [System.IO.Path]::GetFullPath($value) }
        return [System.IO.Path]::GetFullPath((Join-Path $script:BackendDir $value))
    }
    $lan = (Get-Value 'KIOSK_LAN_ENABLED' 'false') -match '^(1|true|yes|on)$'
    $lanHost = Get-Value 'KIOSK_LAN_HOST' ''
    $kioskHost = Get-Value 'KIOSK_HOST' '127.0.0.1'
    $https = (Get-Value 'KIOSK_HTTPS_ENABLED' 'false') -match '^(1|true|yes|on)$'
    $httpsBind = Get-Value 'KIOSK_HTTPS_BIND_HOST' ''
    $bind = $kioskHost
    # One configured private address in LAN or HTTPS mode (the app refuses both together).
    if ($https -and $httpsBind) { $bind = $httpsBind }
    elseif ($lan -and $lanHost) { $bind = $lanHost }
    [pscustomobject]@{
        EnvFileFound   = Test-Path -LiteralPath $script:EnvFile
        Env            = Get-Value 'KIOSK_ENV' 'production'
        AdminAuth      = Get-Value 'KIOSK_ADMIN_AUTH' 'none'
        LanEnabled     = $lan
        LanHost        = $lanHost
        KioskBindHost  = $bind
        HttpsEnabled   = $https
        HttpsHostname  = (Get-Value 'KIOSK_HTTPS_HOSTNAME' '').ToLower().TrimEnd('.')
        HttpsBindHost  = $httpsBind
        KioskPort      = [int](Get-Value 'KIOSK_PORT' '8000')
        AdminPort      = [int](Get-Value 'KIOSK_ADMIN_PORT' '8100')
        DataDir        = Resolve-AppPath (Get-Value 'KIOSK_DATA_DIR' '..\data')
        LogDir         = Resolve-AppPath (Get-Value 'KIOSK_LOG_DIR' '..\logs')
        FrontendDist   = Resolve-AppPath (Get-Value 'KIOSK_FRONTEND_DIST' '..\frontend\out')
        PortalDist     = Resolve-AppPath (Get-Value 'KIOSK_STAFF_PORTAL_DIST' '..\staff-portal\out')
        AutoDated      = (Get-Value 'KIOSK_AUTO_IMPORT_DATED_FOLDERS' 'false') -match '^(1|true|yes|on)$'
        ScheduleOverride = $values.ContainsKey('KIOSK_SCHEDULE_PATH') -and $values['KIOSK_SCHEDULE_PATH'] -ne ''
    }
}

function Get-PortOwner([int]$port) {
    <# Listening sockets on a port, with the owning process and its command line. #>
    $conns = @(Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
    foreach ($c in $conns) {
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$($c.OwningProcess)" -ErrorAction SilentlyContinue
        [pscustomobject]@{
            Address     = $c.LocalAddress
            Port        = $c.LocalPort
            ProcessId   = $c.OwningProcess
            CommandLine = if ($proc) { $proc.CommandLine } else { '' }
            ParentId    = if ($proc) { $proc.ParentProcessId } else { 0 }
        }
    }
}

function Test-IsOurServer($owner, $service) {
    <# True if the listening process is this project's server (python ... -m app / -m app.admin).
       On Windows the venv's python(w).exe is a launcher: the listener is the base
       interpreter, so the command line is checked, not the executable path. #>
    return ($owner.CommandLine -match $service.Exe -and $owner.CommandLine -match $service.Pattern)
}

function Test-HttpsHealth($config) {
    <# GET https://<hostname>:<KIOSK_PORT>/api/health, connecting to KIOSK_HTTPS_BIND_HOST, with
       FULL certificate validation by Windows (curl.exe + Schannel, Windows trust store).
       Certificate errors are reported, never ignored (no option that skips them). Revocation:
       best effort, because an internal CA's revocation list may be unreachable from here. #>
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    if (-not (Test-Path -LiteralPath $curl)) { return [pscustomobject]@{ Ok = $false; Detail = 'curl.exe not found (Windows 10 1803+ includes it)' } }
    $name = $config.HttpsHostname; $port = $config.KioskPort
    $url = "https://${name}:${port}/api/health"
    $output = & $curl --silent --show-error --max-time 5 --ssl-revoke-best-effort `
        --resolve "${name}:${port}:$($config.HttpsBindHost)" --output NUL --write-out '%{http_code}' $url 2>&1
    $code = $LASTEXITCODE
    $text = ($output | ForEach-Object { "$_" }) -join ' '
    if ($code -eq 0 -and $text -match '200$') { return [pscustomobject]@{ Ok = $true; Detail = $url } }
    $hint = switch ($code) {
        7  { 'nothing is answering on that address and port' }
        28 { 'timed out' }
        35 { 'TLS handshake failed (certificate not trusted by this laptop, or not usable)' }
        52 { 'the server answered without TLS (is HTTPS mode really on? restart the services)' }
        60 { 'certificate NOT trusted by this laptop, or issued for another name' }
        default { "curl exit code $code" }
    }
    return [pscustomobject]@{ Ok = $false; Detail = "$url - $hint $text".Trim() }
}

function Test-PlainHttpRefused($config) {
    <# Secure mode must have NO plain-HTTP listener: an http:// request to the kiosk port
       must not get a normal answer (the TLS listener drops it). True = correctly refused. #>
    $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
    if (-not (Test-Path -LiteralPath $curl)) { return $true }
    $out = & $curl --silent --max-time 5 --output NUL --write-out '%{http_code}' `
        "http://$($config.HttpsBindHost):$($config.KioskPort)/api/health" 2>&1
    $status = (($out | ForEach-Object { "$_" }) -join '').Trim()  # curl prints 000 when no HTTP answer
    return ($status -notmatch '^[1-5]\d\d$')
}

function Test-KioskHealth($config) {
    <# The kiosk's own health check in its current mode: HTTPS (certificate verified) or HTTP. #>
    if ($config.HttpsEnabled) { return (Test-HttpsHealth $config).Ok }
    return (Test-Health $config.KioskBindHost $config.KioskPort)
}

function Test-Health([string]$hostName, [int]$port) {
    try {
        $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri "http://${hostName}:${port}/api/health"
        return ($r.StatusCode -eq 200)
    } catch {
        return $false
    }
}

function Get-StopFlag($config) { Join-Path $config.LogDir 'STOPPED' }

function Write-Line([string]$level, [string]$text) {
    $color = @{ OK = 'Green'; WARN = 'Yellow'; FAIL = 'Red'; INFO = 'Gray' }[$level]
    Write-Host ('[{0,-4}] ' -f $level) -ForegroundColor $color -NoNewline
    Write-Host $text
}
