"""REAL Caddy + REAL kiosk, synthetic data only. Skipped unless Caddy is available:

    set KIOSK_TEST_CADDY_EXE=C:\\Program Files\\Caddy\\caddy.exe   (or caddy.exe on PATH)
    .venv\\Scripts\\python -m pytest tests/test_caddy_integration.py -v

Runs the project's own deploy/caddy/Caddyfile on 127.0.0.1 (a free port) with a
throwaway CA and certificate created in a temp folder. Nothing is installed or trusted
system-wide, no firewall rule is needed, and nothing listens on the network.
"""

from __future__ import annotations

import http.client
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Iterator
from datetime import time as clock
from pathlib import Path

import pytest
import uvicorn

from app.main import create_app
from app.proxy import caddy_command
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import ACCOMMODATION_SENTINEL, SyntheticRow, write_workbook
from tests.conftest import make_settings
from tests.tls_factory import HOSTNAME, Ca, make_ca, make_server_cert

CADDY = os.environ.get("KIOSK_TEST_CADDY_EXE") or shutil.which("caddy")
pytestmark = pytest.mark.skipif(not CADDY, reason="Caddy not installed (set KIOSK_TEST_CADDY_EXE)")
STUDENT = "999300001"  # reserved synthetic range


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_for_port(port: int, seconds: float = 15) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.2)
    raise AssertionError(f"nothing listening on 127.0.0.1:{port}")


class _Conn(http.client.HTTPSConnection):
    """Connect to 127.0.0.1 but present ``sni`` (what DNS would do for real)."""

    def __init__(self, port: int, ctx: ssl.SSLContext, sni: str) -> None:
        super().__init__(sni, port, context=ctx, timeout=5)
        self._ctx, self._sni = ctx, sni

    def connect(self) -> None:
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.sock = self._ctx.wrap_socket(raw, server_hostname=self._sni)


def https(port: int, ctx: ssl.SSLContext, path: str, body: str | None = None, sni: str = HOSTNAME):
    conn = _Conn(port, ctx, sni)
    headers = {"Content-Type": "application/json"} if body else {}
    conn.request("POST" if body else "GET", path, body=body, headers=headers)
    response = conn.getresponse()
    return response.status, dict(response.getheaders()), response.read().decode()


@pytest.fixture(scope="module")
def stack(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[int, int, Ca]]:
    tmp = tmp_path_factory.mktemp("caddy")
    ca = make_ca(tmp / "ca")
    cert, key = make_server_cert(tmp / "server", ca)

    workbook = tmp / "synthetic.xlsx"
    write_workbook(
        [
            SyntheticRow(
                begin=clock(9),
                end=clock(12),
                student_number=int(STUDENT),
                last_name="Mockwell",
                first_name="Jordan",
                subject="MATH",
                code_title="1020U Calculus II",
                test_room="SHA 356",
                seat="Seat 7",
                faculty="Instructor B",
                accommodation=ACCOMMODATION_SENTINEL,
            )
        ],
        workbook,
    )
    store = ScheduleStore()
    store.load(workbook)
    kiosk_port, https_port = _free_port(), _free_port()
    # The real kiosk app, configured exactly as in secure LAN mode, but on a test port.
    settings = make_settings(
        env="production",
        frontend_dist=tmp / "none",
        port=kiosk_port,
        https_enabled=True,
        https_hostname=HOSTNAME,
        https_bind_host="10.150.34.72",
        https_port=https_port,
        tls_cert_file=cert,
        tls_key_file=key,
    )
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings, schedule_store=store),
            host="127.0.0.1",
            port=kiosk_port,
            log_config=None,
            proxy_headers=False,
        )
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    _wait_for_port(kiosk_port)

    env = {
        **os.environ,
        "KIOSK_HTTPS_HOSTNAME": HOSTNAME,
        "KIOSK_HTTPS_BIND_HOST": "127.0.0.1",  # test only: the app itself refuses loopback
        "KIOSK_HTTPS_PORT": str(https_port),
        "KIOSK_PORT": str(kiosk_port),
        "KIOSK_TLS_CERT_FILE": cert.as_posix(),
        "KIOSK_TLS_KEY_FILE": key.as_posix(),
        "KIOSK_CADDY_LOG": (tmp / "caddy.log").as_posix(),
    }
    caddy = subprocess.Popen(  # noqa: S603
        caddy_command(Path(str(CADDY))),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for_port(https_port)
        yield https_port, kiosk_port, ca
    finally:
        caddy.kill()
        caddy.wait(10)
        server.should_exit = True
        thread.join(10)


def trusting(ca: Ca) -> ssl.SSLContext:
    return ssl.create_default_context(cafile=str(ca.path))  # full verification


def test_https_reaches_the_kiosk_api(stack: tuple[int, int, Ca]) -> None:
    port, _, ca = stack
    status, headers, body = https(port, trusting(ca), "/api/health")
    assert status == 200, body
    assert headers.get("Cache-Control") == "no-store"
    assert "Strict-Transport-Security" in headers
    assert "Server" not in headers


def test_synthetic_lookup_through_https(stack: tuple[int, int, Ca]) -> None:
    port, _, ca = stack
    status, _, body = https(
        port, trusting(ca), "/api/v1/lookup", f'{{"student_number":"{STUDENT}"}}'
    )
    assert status == 200
    assert "MATH" in body


def test_untrusted_certificate_rejected_by_client(stack: tuple[int, int, Ca]) -> None:
    port, _, _ = stack
    with pytest.raises(ssl.SSLCertVerificationError):
        https(port, ssl.create_default_context(), "/api/health")  # system trust only


def test_wrong_hostname_rejected(stack: tuple[int, int, Ca]) -> None:
    port, _, ca = stack
    with pytest.raises((ssl.SSLError, OSError)):
        https(port, trusting(ca), "/api/health", sni="other.testcentre.example")


def test_plain_http_to_https_port_is_not_served(stack: tuple[int, int, Ca]) -> None:
    port, _, _ = stack
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    conn.request("GET", "/api/health", headers={"Host": HOSTNAME})
    assert conn.getresponse().status != 200


def test_staff_portal_is_not_proxied(stack: tuple[int, int, Ca]) -> None:
    port, _, ca = stack
    status, _, _ = https(port, trusting(ca), "/api/v1/auth/session")
    assert status == 404
