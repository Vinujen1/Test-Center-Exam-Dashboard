# ruff: noqa: E501 - embedded PowerShell is kept on one line per object for readability
"""scripts/windows/*.ps1: parse, never bypass TLS checks, and identify OUR processes only.

Runs Windows PowerShell 5.1 (the version the scripts target). Nothing is started, stopped
or changed: process lists are stubbed, and backend/.env is replaced by a temp file.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT

SCRIPTS = PROJECT_ROOT / "scripts" / "windows"
POWERSHELL = shutil.which("powershell.exe")
pytestmark = pytest.mark.skipif(POWERSHELL is None, reason="Windows PowerShell not available")


def run_ps(code: str, tmp_path: Path) -> str:
    script = tmp_path / "probe.ps1"
    script.write_text(code, encoding="utf-8-sig")
    result = subprocess.run(  # noqa: S603 - fixed interpreter, our own temp script
        [str(POWERSHELL), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_scripts_parse_and_are_ascii(tmp_path: Path) -> None:
    out = run_ps(
        f"""
$bad = @()
foreach ($f in Get-ChildItem -LiteralPath '{SCRIPTS}' -Filter *.ps1) {{
  $t = $null; $e = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($f.FullName, [ref]$t, [ref]$e)
  foreach ($x in $e) {{ $bad += "$($f.Name): $($x.Message)" }}
}}
$bad -join "`n"
""",
        tmp_path,
    )
    assert out.strip() == ""
    for path in SCRIPTS.iterdir():
        assert path.read_bytes().isascii(), path.name


@pytest.mark.parametrize(
    "forbidden",
    [
        "--insecure",
        " -k ",
        "--ssl-no-revoke",
        "SkipCertificateCheck",
        "ServerCertificateValidationCallback",
        "TrustAllCerts",
    ],
)
def test_scripts_never_skip_certificate_validation(forbidden: str) -> None:
    for path in list(SCRIPTS.glob("*.ps1")) + list(SCRIPTS.glob("*.cmd")):
        assert forbidden not in path.read_text(encoding="ascii"), f"{forbidden} in {path.name}"


COMMON = SCRIPTS / "_common.ps1"


def _probe(tmp_path: Path, env_lines: str, body: str) -> dict[str, object]:
    env = tmp_path / "test.env"
    env.write_text(env_lines, encoding="ascii")
    out = run_ps(f". '{COMMON}'\n$script:EnvFile = '{env}'\n{body}", tmp_path)
    return json.loads(out)  # type: ignore[no-any-return]


def test_https_config_keeps_kiosk_on_loopback_and_adds_proxy(tmp_path: Path) -> None:
    result = _probe(
        tmp_path,
        "KIOSK_LAN_ENABLED=false\nKIOSK_LAN_HOST=10.150.34.72\nKIOSK_HTTPS_ENABLED=true\n"
        "KIOSK_HTTPS_HOSTNAME=Kiosk.TestCentre.Example\nKIOSK_HTTPS_BIND_HOST=10.150.34.72\n",
        """$c = Read-KioskConfig
@{ bind = $c.KioskBindHost; https = $c.HttpsEnabled; name = $c.HttpsHostname;
   port = $c.HttpsPort; admin = $c.AdminPort;
   services = @(Get-Services $c | ForEach-Object { $_.Key }) } | ConvertTo-Json -Compress""",
    )
    assert result == {
        "bind": "127.0.0.1",
        "https": True,
        "name": "kiosk.testcentre.example",
        "port": 443,
        "admin": 8100,
        "services": ["kiosk", "staff", "proxy"],
    }


def test_http_modes_unchanged(tmp_path: Path) -> None:
    body = """$c = Read-KioskConfig
@{ bind = $c.KioskBindHost; services = @(Get-Services $c | ForEach-Object { $_.Key }) } | ConvertTo-Json -Compress"""
    default = _probe(tmp_path, "KIOSK_ENV=development\n", body)
    assert default == {"bind": "127.0.0.1", "services": ["kiosk", "staff"]}
    lan = _probe(tmp_path, "KIOSK_LAN_ENABLED=true\nKIOSK_LAN_HOST=10.150.34.72\n", body)
    assert lan == {"bind": "10.150.34.72", "services": ["kiosk", "staff"]}


def test_process_identification(tmp_path: Path) -> None:
    """Listener matching, and the command-line searches stop-services.ps1 relies on."""
    backend = PROJECT_ROOT / "backend"
    caddyfile = PROJECT_ROOT / "deploy" / "caddy" / "Caddyfile"
    result = _probe(
        tmp_path,
        "",
        f"""
function Get-CimInstance {{  # stub: a fixed process table, nothing real is touched
  @(
    [pscustomobject]@{{ ProcessId = 10; ParentProcessId = 1; CommandLine = '"{backend}\\.venv\\Scripts\\pythonw.exe" -m app.proxy' }},
    [pscustomobject]@{{ ProcessId = 11; ParentProcessId = 10; CommandLine = '"C:\\Python312\\pythonw.exe" -m app.proxy' }},
    [pscustomobject]@{{ ProcessId = 12; ParentProcessId = 1; CommandLine = '"C:\\Other\\pythonw.exe" -m app.proxy' }},
    [pscustomobject]@{{ ProcessId = 20; ParentProcessId = 11; CommandLine = '"C:\\Program Files\\Caddy\\caddy.exe" run --config {caddyfile} --adapter caddyfile' }},
    [pscustomobject]@{{ ProcessId = 21; ParentProcessId = 1; CommandLine = 'caddy.exe run --config C:\\elsewhere\\Caddyfile' }}
  )
}}
function Owner($cmd) {{ [pscustomobject]@{{ CommandLine = $cmd }} }}
$kioskCmd = Owner '"C:\\Python312\\pythonw.exe" -m app --no-reload'
$staffCmd = Owner '"C:\\Python312\\pythonw.exe" -m app.admin'
$proxyCmd = Owner '"C:\\Python312\\pythonw.exe" -m app.proxy'
$caddyCmd = Owner ('"C:\\Program Files\\Caddy\\caddy.exe" run --config {caddyfile} --adapter caddyfile')
$k = $script:Services[0]; $s = $script:Services[1]; $p = $script:ProxyService
@{{
  kiosk = @((Test-IsOurServer $kioskCmd $k), (Test-IsOurServer $kioskCmd $s), (Test-IsOurServer $kioskCmd $p))
  staff = @((Test-IsOurServer $staffCmd $k), (Test-IsOurServer $staffCmd $s))
  launcher_is_kiosk = (Test-IsOurServer $proxyCmd $k)
  caddy = @((Test-IsOurServer $caddyCmd $p), (Test-IsOurServer $caddyCmd $k))
  project_caddy = @(Get-ProjectCaddy | ForEach-Object {{ $_.ProcessId }})
  launchers = @(Get-ProxyLaunchers | ForEach-Object {{ $_.ProcessId }})
}} | ConvertTo-Json -Compress""",
    )
    assert result["kiosk"] == [True, False, False]
    assert result["staff"] == [False, True]
    assert result["launcher_is_kiosk"] is False
    assert result["caddy"] == [True, False]
    assert result["project_caddy"] == [20]  # never another project's Caddy
    assert sorted(result["launchers"]) == [10, 11]  # never another project's launcher


@pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")
def test_killed_launcher_never_leaves_an_orphan(tmp_path: Path) -> None:
    """The launcher ties Caddy to itself: kill -9 the launcher and the child goes too."""
    pid_file = tmp_path / "child.pid"
    launcher = tmp_path / "launcher.py"
    launcher.write_text(
        f"""
import subprocess, sys, time
from pathlib import Path
from app.proxy import bind_child_lifetime
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
assert bind_child_lifetime(child) is not None
Path({str(pid_file)!r}).write_text(str(child.pid))
time.sleep(60)
""",
        encoding="utf-8",
    )
    parent = subprocess.Popen(  # noqa: S603
        [sys.executable, str(launcher)], cwd=PROJECT_ROOT / "backend"
    )
    try:
        for _ in range(100):
            if pid_file.exists() and pid_file.read_text():
                break
            subprocess.run([sys.executable, "-c", "import time; time.sleep(0.1)"], check=True)  # noqa: S603
        child_pid = int(pid_file.read_text())
        parent.kill()  # TerminateProcess: no Python cleanup runs, like Stop-Process -Force
        parent.wait(10)
        alive = run_ps(
            f"if (Get-Process -Id {child_pid} -ErrorAction SilentlyContinue) {{ Start-Sleep 2 }}\n"
            f"[bool](Get-Process -Id {child_pid} -ErrorAction SilentlyContinue)",
            tmp_path,
        )
        assert alive.strip() == "False"
    finally:
        if parent.poll() is None:
            parent.kill()
