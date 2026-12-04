# ruff: noqa: E501 - embedded PowerShell is kept on one line per object for readability
"""scripts/windows/*.ps1: parse, never bypass TLS checks, and identify OUR processes only.

Runs Windows PowerShell 5.1 (the version the scripts target). Nothing is started, stopped
or changed: process lists are stubbed, and backend/.env is replaced by a temp file.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT
from tests.conftest import make_settings
from tests.https_server import running_kiosk
from tests.tls_factory import HOSTNAME, make_ca, make_server_cert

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


def test_https_config_binds_the_configured_address(tmp_path: Path) -> None:
    result = _probe(
        tmp_path,
        "KIOSK_LAN_ENABLED=false\nKIOSK_LAN_HOST=10.150.34.99\nKIOSK_HTTPS_ENABLED=true\n"
        "KIOSK_HTTPS_HOSTNAME=Kiosk.TestCentre.Example\nKIOSK_HTTPS_BIND_HOST=10.150.34.72\n",
        """$c = Read-KioskConfig
@{ bind = $c.KioskBindHost; https = $c.HttpsEnabled; name = $c.HttpsHostname;
   port = $c.KioskPort; admin = $c.AdminPort;
   services = @($script:Services | ForEach-Object { $_.Key }) } | ConvertTo-Json -Compress""",
    )
    assert result == {
        "bind": "10.150.34.72",
        "https": True,
        "name": "kiosk.testcentre.example",
        "port": 8000,
        "admin": 8100,
        "services": ["kiosk", "staff"],  # no extra process in HTTPS mode
    }


def test_http_modes_unchanged(tmp_path: Path) -> None:
    body = """$c = Read-KioskConfig
@{ bind = $c.KioskBindHost; https = $c.HttpsEnabled } | ConvertTo-Json -Compress"""
    default = _probe(tmp_path, "KIOSK_ENV=development\n", body)
    assert default == {"bind": "127.0.0.1", "https": False}
    lan = _probe(tmp_path, "KIOSK_LAN_ENABLED=true\nKIOSK_LAN_HOST=10.150.34.72\n", body)
    assert lan == {"bind": "10.150.34.72", "https": False}


def test_process_identification(tmp_path: Path) -> None:
    """The listener matching start/stop/diagnose rely on: only OUR two servers."""
    result = _probe(
        tmp_path,
        "",
        r"""
function Owner($cmd) { [pscustomobject]@{ CommandLine = $cmd } }
$kioskCmd = Owner '"C:\Python312\pythonw.exe" -m app --no-reload'
$staffCmd = Owner '"C:\Python312\pythonw.exe" -m app.admin'
$otherCmd = Owner '"C:\Other\node.exe" server.js -m app'
$k = $script:Services[0]; $s = $script:Services[1]
@{
  kiosk = @((Test-IsOurServer $kioskCmd $k), (Test-IsOurServer $kioskCmd $s))
  staff = @((Test-IsOurServer $staffCmd $k), (Test-IsOurServer $staffCmd $s))
  other = @((Test-IsOurServer $otherCmd $k), (Test-IsOurServer $otherCmd $s))
} | ConvertTo-Json -Compress""",
    )
    assert result == {"kiosk": [True, False], "staff": [False, True], "other": [False, False]}


HTTPS_ENV = (
    "KIOSK_HTTPS_ENABLED=true\nKIOSK_HTTPS_HOSTNAME={host}\nKIOSK_HTTPS_BIND_HOST=127.0.0.1\n"
    "KIOSK_PORT={port}\n"
)
SCRIPT_CHECKS = """$c = Read-KioskConfig
$h = Test-HttpsHealth $c
@{ ok = $h.Ok; detail = $h.Detail; plain_refused = (Test-PlainHttpRefused $c);
   kiosk = (Test-KioskHealth $c) } | ConvertTo-Json -Compress"""


def test_script_https_check_never_accepts_an_untrusted_certificate(tmp_path: Path) -> None:
    """A REAL HTTPS kiosk with a test certificate this laptop does not trust: the
    scripts' health check (curl.exe + Windows trust store) must report it, not skip it."""
    ca = make_ca(tmp_path / "ca")
    cert, key = make_server_cert(tmp_path / "server", ca)
    settings = make_settings(
        https_enabled=True,
        https_hostname=HOSTNAME,
        https_bind_host="10.150.34.72",
        tls_cert_file=cert,
        tls_key_file=key,
        frontend_dist=tmp_path / "none",
    )
    with running_kiosk(settings) as port:
        result = _probe(tmp_path, HTTPS_ENV.format(host=HOSTNAME, port=port), SCRIPT_CHECKS)
    assert result["ok"] is False
    assert result["kiosk"] is False
    assert "trusted" in str(result["detail"]) or "handshake" in str(result["detail"])
    assert result["plain_refused"] is True  # the HTTPS listener gave plain HTTP no answer


def test_script_detects_plain_http_listener(tmp_path: Path) -> None:
    """If an old plain-HTTP kiosk were still running on the port, the check reports it."""
    settings = make_settings(frontend_dist=tmp_path / "none")
    with running_kiosk(settings) as port:
        result = _probe(tmp_path, HTTPS_ENV.format(host=HOSTNAME, port=port), SCRIPT_CHECKS)
    assert result["plain_refused"] is False
    assert result["ok"] is False
