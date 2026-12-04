"""Secure LAN mode (Phase 8): Caddy faces the network, the kiosk stays on loopback."""

from __future__ import annotations

import socket
import ssl
import threading
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.__main__ as kiosk_entry
import app.admin.__main__ as admin_entry
import app.proxy as proxy
from app.admin.main import create_admin_app
from app.config import PROJECT_ROOT, Settings
from app.main import create_app
from app.tls import check_tls_files, hostname_matches
from tests.conftest import make_settings
from tests.tls_factory import HOSTNAME, make_ca, make_server_cert

BIND_IP = "10.150.34.72"  # synthetic


@pytest.fixture
def good_files(tmp_path: Path) -> tuple[Path, Path, Path]:
    ca = make_ca(tmp_path / "ca")
    cert, key = make_server_cert(tmp_path / "server", ca)
    return cert, key, ca.path


def https_settings(cert: Path, key: Path, tmp_path: Path, **overrides: object) -> Settings:
    overrides.setdefault("env", "production")
    overrides.setdefault("frontend_dist", tmp_path / "no-frontend-build")
    overrides.setdefault("https_hostname", HOSTNAME)
    overrides.setdefault("https_bind_host", BIND_IP)
    return make_settings(https_enabled=True, tls_cert_file=cert, tls_key_file=key, **overrides)


# ------------------------------------------------------------------ settings


def test_https_is_off_by_default() -> None:
    s = make_settings()
    assert s.https_enabled is False
    assert s.kiosk_bind_host == "127.0.0.1"
    assert s.kiosk_allowed_hosts == ["127.0.0.1", "localhost"]


def test_https_mode_keeps_kiosk_on_loopback(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    s = https_settings(cert, key, tmp_path, env="development")
    assert s.kiosk_bind_host == "127.0.0.1"
    assert s.kiosk_allowed_hosts == ["127.0.0.1", "localhost", HOSTNAME]
    assert BIND_IP not in s.kiosk_allowed_hosts
    assert s.kiosk_api_docs_enabled is False


@pytest.mark.parametrize(
    "missing", ["https_hostname", "https_bind_host", "tls_cert_file", "tls_key_file"]
)
def test_https_fails_closed_when_incomplete(good_files: Any, tmp_path: Path, missing: str) -> None:
    cert, key, _ = good_files
    values: dict[str, object] = {
        "https_hostname": HOSTNAME,
        "https_bind_host": BIND_IP,
        "tls_cert_file": cert,
        "tls_key_file": key,
    }
    values[missing] = None
    with pytest.raises(ValidationError, match="requires"):
        make_settings(https_enabled=True, **values)


def test_https_refuses_plain_http_lan_listener(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    with pytest.raises(ValidationError, match="KIOSK_LAN_ENABLED=false"):
        https_settings(cert, key, tmp_path, lan_enabled=True, lan_host=BIND_IP)


@pytest.mark.parametrize(
    "name",
    [
        "*.example.ca",
        "10.0.0.5",
        "kiosk",
        "https://kiosk.example.ca",
        "kiosk.example.ca:443",
        "kiosk_.example.ca",
        "-bad.example.ca",
    ],
)
def test_invalid_hostnames_rejected(good_files: Any, tmp_path: Path, name: str) -> None:
    cert, key, _ = good_files
    with pytest.raises(ValidationError, match="https_hostname"):
        https_settings(cert, key, tmp_path, https_hostname=name)


@pytest.mark.parametrize("bind", ["0.0.0.0", "127.0.0.1", "8.8.8.8", "169.254.1.1", "laptop"])  # noqa: S104
def test_invalid_bind_hosts_rejected(good_files: Any, tmp_path: Path, bind: str) -> None:
    cert, key, _ = good_files
    with pytest.raises(ValidationError, match="https_bind_host"):
        https_settings(cert, key, tmp_path, https_bind_host=bind)


def test_tls_files_inside_project_refused(tmp_path: Path) -> None:
    inside = PROJECT_ROOT / "backend" / "key.pem"  # never created; path check only
    with pytest.raises(ValidationError, match="outside the project"):
        https_settings(inside, inside, tmp_path)


def test_relative_tls_path_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="absolute"):
        https_settings(Path("cert.pem"), Path("key.pem"), tmp_path)


def test_https_port_cannot_collide(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    with pytest.raises(ValidationError, match="KIOSK_HTTPS_PORT"):
        https_settings(cert, key, tmp_path, https_port=8000)


def test_schedule_override_refused_in_https_mode(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    with pytest.raises(ValidationError, match="KIOSK_SCHEDULE_PATH"):
        https_settings(cert, key, tmp_path, env="development", schedule_path=tmp_path / "x.xlsx")


# ------------------------------------------------------------------ binding and hosts


def _capture(monkeypatch: pytest.MonkeyPatch, module: Any) -> dict[str, Any]:
    captured: dict[str, Any] = {}
    monkeypatch.setattr(module.uvicorn, "run", lambda *a, **kw: captured.update(kw))
    monkeypatch.setattr(module, "check_bindable", lambda *a, **kw: None)
    return captured


def test_kiosk_entrypoint_binds_loopback_in_https_mode(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key, _ = good_files
    captured = _capture(monkeypatch, kiosk_entry)
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: https_settings(cert, key, tmp_path))
    kiosk_entry.main([])
    assert captured["host"] == "127.0.0.1"
    assert captured["proxy_headers"] is False


def test_staff_entrypoint_binds_loopback_in_https_mode(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key, _ = good_files
    captured = _capture(monkeypatch, admin_entry)
    monkeypatch.setattr(admin_entry, "get_settings", lambda: https_settings(cert, key, tmp_path))
    admin_entry.main([])
    assert captured["host"] == "127.0.0.1"


@pytest.mark.parametrize("host", [HOSTNAME, f"{HOSTNAME}:443", "127.0.0.1:8000"])
def test_proxied_requests_reach_the_api(good_files: Any, tmp_path: Path, host: str) -> None:
    """What Caddy forwards: original Host header plus X-Forwarded-* (ignored)."""
    cert, key, _ = good_files
    app = create_app(https_settings(cert, key, tmp_path))
    with TestClient(app, base_url=f"https://{HOSTNAME}") as client:
        r = client.get(
            "/api/health",
            headers={"host": host, "x-forwarded-for": "10.150.34.99", "x-forwarded-proto": "https"},
        )
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.parametrize(
    "host", [BIND_IP, f"{HOSTNAME}.evil.example", "evil.example", f"x{HOSTNAME}"]
)
def test_other_host_headers_rejected(good_files: Any, tmp_path: Path, host: str) -> None:
    cert, key, _ = good_files
    with TestClient(
        create_app(https_settings(cert, key, tmp_path)), base_url=f"https://{HOSTNAME}"
    ) as c:
        assert c.get("/api/health", headers={"host": host}).status_code == 400


def test_staff_app_rejects_public_hostname(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    s = https_settings(cert, key, tmp_path, staff_portal_dist=tmp_path / "no-portal")
    with TestClient(create_admin_app(s), base_url="http://127.0.0.1:8100") as client:
        assert client.get("/api/health", headers={"host": HOSTNAME}).status_code == 400


def test_kiosk_not_reachable_on_lan_address_in_https_mode(good_files: Any, tmp_path: Path) -> None:
    """A real listener on the configured bind host refuses connections from LAN addresses."""
    cert, key, _ = good_files
    host = https_settings(cert, key, tmp_path).kiosk_bind_host
    server = socket.socket()
    server.bind((host, 0))
    server.listen()
    port = server.getsockname()[1]
    try:
        lan = [
            ip
            for ip in socket.gethostbyname_ex(socket.gethostname())[2]
            if not ip.startswith("127.")
        ]
        if not lan:
            pytest.skip("no non-loopback IPv4 address on this machine")
        with pytest.raises(OSError):
            socket.create_connection((lan[0], port), timeout=2).close()
    finally:
        server.close()


# ------------------------------------------------------------------ Caddyfile


def test_caddyfile_only_proxies_kiosk_over_https() -> None:
    text = proxy.CADDYFILE.read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    assert "admin off" in code
    assert "bind {$KIOSK_HTTPS_BIND_HOST}" in code
    assert "reverse_proxy 127.0.0.1:{$KIOSK_PORT}" in code
    assert "https://{$KIOSK_HTTPS_HOSTNAME}" in code
    for forbidden in (
        "ADMIN_PORT",
        "8100",
        "http://",
        "tls internal",
        "insecure_skip_verify",
        "0.0.0.0",  # noqa: S104
    ):
        assert forbidden not in code


# ------------------------------------------------------------------ certificate pre-flight


def test_valid_certificate_passes(good_files: Any, tmp_path: Path) -> None:
    cert, key, _ = good_files
    report = check_tls_files(https_settings(cert, key, tmp_path))
    assert report.ok, report.problems
    assert "PRIVATE" not in str(report.summary)
    assert report.summary["hostname"] == HOSTNAME


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"names": ("other.example",)}, "not valid for"),
        ({"valid_from": timedelta(days=-10), "valid_for": timedelta(days=5)}, "EXPIRED"),
        ({"valid_from": timedelta(days=5)}, "not valid until"),
        ({"server_auth": False}, "server authentication"),
        ({"key_password": b"synthetic-pass"}, "password-protected"),
    ],
)
def test_bad_certificates_rejected(tmp_path: Path, kwargs: dict[str, Any], message: str) -> None:
    ca = make_ca(tmp_path / "ca")
    cert, key = make_server_cert(tmp_path / "server", ca, **kwargs)
    report = check_tls_files(https_settings(cert, key, tmp_path))
    assert not report.ok
    assert any(message in p for p in report.problems), report.problems


def test_mismatched_key_rejected(tmp_path: Path) -> None:
    ca = make_ca(tmp_path / "ca")
    cert, _ = make_server_cert(tmp_path / "a", ca)
    _, other_key = make_server_cert(tmp_path / "b", ca)
    report = check_tls_files(https_settings(cert, other_key, tmp_path))
    assert any("does not belong" in p for p in report.problems)


def test_missing_and_non_pem_files_rejected(tmp_path: Path) -> None:
    junk = tmp_path / "junk.pem"
    junk.write_text("not a certificate", encoding="utf-8")
    assert not check_tls_files(https_settings(tmp_path / "nope.pem", junk, tmp_path)).ok
    assert not check_tls_files(https_settings(junk, junk, tmp_path)).ok


def test_self_signed_warns(tmp_path: Path) -> None:
    cert, key = make_server_cert(tmp_path / "s", None)
    report = check_tls_files(https_settings(cert, key, tmp_path))
    assert report.ok
    assert any("self-signed" in w for w in report.warnings)


@pytest.mark.parametrize(
    ("host", "pattern", "ok"),
    [
        ("kiosk.example.ca", "kiosk.example.ca", True),
        ("kiosk.example.ca", "*.example.ca", True),
        ("a.kiosk.example.ca", "*.example.ca", False),
        ("example.ca", "*.example.ca", False),
        ("kiosk.example.ca", "*.ca", False),
    ],
)
def test_hostname_matching(host: str, pattern: str, ok: bool) -> None:
    assert hostname_matches(host, pattern) is ok


def _handshake(port: int, ctx: ssl.SSLContext, server_name: str) -> None:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with ctx.wrap_socket(raw, server_hostname=server_name):
            pass


@pytest.mark.parametrize("case", ["untrusted", "wrong_name", "expired"])
def test_real_tls_clients_reject_invalid_certificates(tmp_path: Path, case: str) -> None:
    """What the pre-flight rejects, a real validating TLS client rejects too."""
    ca = make_ca(tmp_path / "ca")
    if case == "untrusted":
        cert, key = make_server_cert(tmp_path / "s", None)
    elif case == "wrong_name":
        cert, key = make_server_cert(tmp_path / "s", ca, names=("other.example",))
    else:
        cert, key = make_server_cert(
            tmp_path / "s", ca, valid_from=timedelta(days=-10), valid_for=timedelta(days=5)
        )
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert, key)
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen()
    port = listener.getsockname()[1]

    def serve() -> None:
        conn, _ = listener.accept()
        try:
            server_ctx.wrap_socket(conn, server_side=True).close()
        except (ssl.SSLError, OSError):
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client_ctx = ssl.create_default_context(cafile=str(ca.path))  # verification ON
    try:
        with pytest.raises(ssl.SSLCertVerificationError):
            _handshake(port, client_ctx, HOSTNAME)
    finally:
        thread.join(5)
        listener.close()


# ------------------------------------------------------------------ proxy launcher


def test_proxy_refuses_when_https_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proxy, "get_settings", make_settings)
    assert proxy.main([]) == 2


def test_proxy_refuses_bad_certificate_without_starting_caddy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    ca = make_ca(tmp_path / "ca")
    cert, key = make_server_cert(tmp_path / "s", ca, names=("other.example",))
    monkeypatch.setattr(proxy, "get_settings", lambda: https_settings(cert, key, tmp_path))
    monkeypatch.setattr(proxy.subprocess, "Popen", lambda *a, **k: pytest.fail("Caddy started"))
    assert proxy.main([]) == 5


def test_proxy_refuses_without_caddy(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key, _ = good_files
    s = https_settings(cert, key, tmp_path, caddy_exe=tmp_path / "missing" / "caddy.exe")
    monkeypatch.setattr(proxy, "get_settings", lambda: s)
    assert proxy.main([]) == 6


def test_proxy_starts_caddy_with_paths_not_secrets(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key, _ = good_files
    fake = tmp_path / "caddy.exe"
    fake.write_bytes(b"")
    s = https_settings(cert, key, tmp_path, caddy_exe=fake)
    monkeypatch.setattr(proxy, "get_settings", lambda: s)
    bound: list[tuple[str, int]] = []
    monkeypatch.setattr(proxy, "check_bindable", lambda h, p, **k: bound.append((h, p)))
    seen: dict[str, Any] = {}

    class FakePopen:
        pid = 1234

        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            seen["argv"], seen["env"] = argv, kwargs["env"]

        def __enter__(self) -> FakePopen:
            return self

        def __exit__(self, *exc: object) -> None:
            return None

        def wait(self, timeout: float) -> int:
            return 0

        def poll(self) -> int:
            return 0

    monkeypatch.setattr(proxy.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(proxy, "bind_child_lifetime", lambda process: None)
    assert proxy.main([]) == 0
    assert bound == [(BIND_IP, 443)]
    assert seen["argv"][1:] == ["run", "--config", str(proxy.CADDYFILE), "--adapter", "caddyfile"]
    env = seen["env"]
    assert env["KIOSK_HTTPS_HOSTNAME"] == HOSTNAME
    assert env["KIOSK_TLS_KEY_FILE"] == str(key).replace("\\", "/")
    assert not any("PRIVATE KEY" in v for v in env.values())
