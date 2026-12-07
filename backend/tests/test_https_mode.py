"""Secure LAN mode (Phase 8): the kiosk itself serves HTTPS only, on one private address.

Synthetic data only. Certificates are throwaway ones made in pytest temp folders by
tests/tls_factory.py; nothing is installed or trusted system-wide.
"""

from __future__ import annotations

import http.client
import json
import socket
import ssl
import threading
from datetime import time as clock
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from uvicorn.config import create_ssl_context

import app.__main__ as kiosk_entry
import app.admin.__main__ as admin_entry
from app.admin.main import create_admin_app
from app.config import PROJECT_ROOT, Settings
from app.main import create_app
from app.schedule.store import ScheduleStore
from app.tls import check_tls_files, hostname_matches
from devtools.synthetic_schedule import ACCOMMODATION_SENTINEL, SyntheticRow, write_workbook
from tests.conftest import make_settings
from tests.https_server import running_kiosk
from tests.tls_factory import HOSTNAME, Ca, make_ca, make_server_cert

BIND_IP = "10.150.34.72"  # synthetic
STUDENT = "999300001"  # reserved synthetic range


@pytest.fixture
def ca(tmp_path: Path) -> Ca:
    return make_ca(tmp_path / "ca")


@pytest.fixture
def good_files(tmp_path: Path, ca: Ca) -> tuple[Path, Path]:
    return make_server_cert(tmp_path / "server", ca)


def https_settings(cert: Path, key: Path, tmp_path: Path, **overrides: object) -> Settings:
    overrides.setdefault("env", "production")
    overrides.setdefault("frontend_dist", tmp_path / "no-frontend-build")
    overrides.setdefault("https_hostname", HOSTNAME)
    overrides.setdefault("https_bind_host", BIND_IP)
    return make_settings(https_enabled=True, tls_cert_file=cert, tls_key_file=key, **overrides)


def synthetic_store(tmp_path: Path) -> ScheduleStore:
    workbook = tmp_path / "synthetic.xlsx"
    row = SyntheticRow(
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
    write_workbook([row], workbook)
    store = ScheduleStore()
    store.load(workbook)
    return store


# ------------------------------------------------------------------ settings


def test_https_is_off_by_default_and_http_unchanged() -> None:
    s = make_settings()
    assert s.https_enabled is False
    assert s.kiosk_bind_host == "127.0.0.1"
    assert s.kiosk_allowed_hosts == ["127.0.0.1", "localhost"]
    assert "ssl_certfile" not in kiosk_entry.uvicorn_options(s, no_reload=False)


def test_https_binds_only_the_configured_address(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    s = https_settings(cert, key, tmp_path, env="development")
    assert s.kiosk_bind_host == BIND_IP
    assert s.kiosk_allowed_hosts == [HOSTNAME]  # not the IP, not localhost
    assert s.kiosk_api_docs_enabled is False


@pytest.mark.parametrize(
    "missing", ["https_hostname", "https_bind_host", "tls_cert_file", "tls_key_file"]
)
def test_https_fails_closed_when_incomplete(good_files: Any, missing: str) -> None:
    cert, key = good_files
    values: dict[str, object] = {
        "https_hostname": HOSTNAME,
        "https_bind_host": BIND_IP,
        "tls_cert_file": cert,
        "tls_key_file": key,
    }
    values[missing] = None
    with pytest.raises(ValidationError, match="requires"):
        make_settings(https_enabled=True, **values)


def test_https_refuses_plain_http_lan_mode(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    with pytest.raises(ValidationError, match="KIOSK_LAN_ENABLED=false"):
        https_settings(cert, key, tmp_path, lan_enabled=True, lan_host=BIND_IP)


@pytest.mark.parametrize(
    "name",
    [
        "*.example.ca",
        "10.0.0.5",
        "kiosk",
        "https://kiosk.example.ca",
        "kiosk.example.ca:8000",
        "kiosk_.example.ca",
        "-bad.example.ca",
    ],
)
def test_invalid_hostnames_rejected(good_files: Any, tmp_path: Path, name: str) -> None:
    cert, key = good_files
    with pytest.raises(ValidationError, match="https_hostname"):
        https_settings(cert, key, tmp_path, https_hostname=name)


@pytest.mark.parametrize(
    "bind",
    ["0.0.0.0", "127.0.0.1", "8.8.8.8", "169.254.1.1", "fd00::1", "laptop"],  # noqa: S104
)
def test_invalid_bind_hosts_rejected(good_files: Any, tmp_path: Path, bind: str) -> None:
    cert, key = good_files
    with pytest.raises(ValidationError, match="https_bind_host"):
        https_settings(cert, key, tmp_path, https_bind_host=bind)


def test_tls_files_inside_project_refused(tmp_path: Path) -> None:
    inside = PROJECT_ROOT / "backend" / "key.pem"  # never created; path check only
    with pytest.raises(ValidationError, match="outside the project"):
        https_settings(inside, inside, tmp_path)


def test_relative_tls_path_refused(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="absolute"):
        https_settings(Path("cert.pem"), Path("key.pem"), tmp_path)


def test_schedule_override_refused_in_https_mode(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    with pytest.raises(ValidationError, match="KIOSK_SCHEDULE_PATH"):
        https_settings(cert, key, tmp_path, env="development", schedule_path=tmp_path / "x.xlsx")


# ------------------------------------------------------------------ entry points


def test_uvicorn_options_https(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    options = kiosk_entry.uvicorn_options(
        https_settings(cert, key, tmp_path, env="development"), no_reload=False
    )
    assert options["host"] == BIND_IP
    assert options["port"] == 8000
    assert options["ssl_certfile"] == str(cert)
    assert options["ssl_keyfile"] == str(key)
    assert options["reload"] is False  # never auto-reload in secure mode, even in development
    assert options["proxy_headers"] is False
    assert options["server_header"] is False


def test_development_http_mode_still_reloads() -> None:
    options = kiosk_entry.uvicorn_options(make_settings(env="development"), no_reload=False)
    assert options["reload"] is True
    assert options["host"] == "127.0.0.1"


def _capture(monkeypatch: pytest.MonkeyPatch, module: Any) -> tuple[dict[str, Any], list[Any]]:
    captured: dict[str, Any] = {}
    bound: list[Any] = []
    monkeypatch.setattr(module.uvicorn, "run", lambda *a, **kw: captured.update(kw))
    monkeypatch.setattr(module, "check_bindable", lambda h, p, **kw: bound.append((h, p, kw)))
    return captured, bound


def test_kiosk_starts_https_with_valid_certificate(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key = good_files
    captured, bound = _capture(monkeypatch, kiosk_entry)
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: https_settings(cert, key, tmp_path))
    assert kiosk_entry.main([]) == 0
    assert captured["host"] == BIND_IP
    assert captured["ssl_certfile"] == str(cert)
    [(host, port, options)] = bound
    assert (host, port, options["wait_seconds"]) == (BIND_IP, 8000, 180)
    assert callable(options["already_running"])  # a healthy instance is not a failure


@pytest.mark.parametrize(
    "kwargs",
    [
        {"names": ("other.example",)},
        {"valid_from": timedelta(days=-10), "valid_for": timedelta(days=5)},
        {"valid_from": timedelta(days=5)},
        {"server_auth": False},
        {"key_password": b"synthetic-pass"},
    ],
    ids=["wrong-name", "expired", "not-yet-valid", "not-server-auth", "encrypted-key"],
)
def test_kiosk_refuses_to_start_with_bad_certificate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ca: Ca, kwargs: dict[str, Any]
) -> None:
    cert, key = make_server_cert(tmp_path / "bad", ca, **kwargs)
    captured, bound = _capture(monkeypatch, kiosk_entry)
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: https_settings(cert, key, tmp_path))
    assert kiosk_entry.main([]) == 5
    assert captured == {}
    assert bound == []  # nothing was bound or started


def test_kiosk_refuses_mismatched_key_and_missing_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, ca: Ca
) -> None:
    cert, _ = make_server_cert(tmp_path / "a", ca)
    _, other_key = make_server_cert(tmp_path / "b", ca)
    captured, _ = _capture(monkeypatch, kiosk_entry)
    for c, k in ((cert, other_key), (tmp_path / "nope.pem", other_key)):
        monkeypatch.setattr(
            kiosk_entry, "get_settings", lambda c=c, k=k: https_settings(c, k, tmp_path)
        )
        assert kiosk_entry.main([]) == 5
    assert captured == {}


def test_invalid_config_prevents_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIOSK_HTTPS_ENABLED", "true")  # nothing else set
    monkeypatch.setattr(kiosk_entry, "get_settings", make_settings)
    captured, _ = _capture(monkeypatch, kiosk_entry)
    assert kiosk_entry.main([]) == 2
    assert captured == {}


def test_staff_entrypoint_stays_on_loopback_in_https_mode(
    monkeypatch: pytest.MonkeyPatch, good_files: Any, tmp_path: Path
) -> None:
    cert, key = good_files
    captured, _ = _capture(monkeypatch, admin_entry)
    monkeypatch.setattr(admin_entry, "get_settings", lambda: https_settings(cert, key, tmp_path))
    admin_entry.main([])
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8100
    assert "ssl_certfile" not in captured


# ------------------------------------------------------------------ Host header + headers


@pytest.mark.parametrize("host", [HOSTNAME, f"{HOSTNAME}:8000"])
def test_approved_hostname_accepted(good_files: Any, tmp_path: Path, host: str) -> None:
    cert, key = good_files
    app = create_app(https_settings(cert, key, tmp_path))
    with TestClient(app, base_url=f"https://{HOSTNAME}") as c:
        r = c.get("/api/health", headers={"host": host})
    assert r.status_code == 200
    assert r.headers["strict-transport-security"] == "max-age=31536000"


@pytest.mark.parametrize(
    "host", [BIND_IP, f"{BIND_IP}:8000", "localhost", "127.0.0.1", f"{HOSTNAME}.evil.example"]
)
def test_other_host_headers_rejected(good_files: Any, tmp_path: Path, host: str) -> None:
    cert, key = good_files
    app = create_app(https_settings(cert, key, tmp_path))
    with TestClient(app, base_url=f"https://{HOSTNAME}") as c:
        assert c.get("/api/health", headers={"host": host}).status_code == 400


def test_http_mode_sends_no_hsts(client: TestClient) -> None:
    assert "strict-transport-security" not in client.get("/api/health").headers


def test_staff_app_rejects_public_hostname(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    s = https_settings(cert, key, tmp_path, staff_portal_dist=tmp_path / "no-portal")
    with TestClient(create_admin_app(s), base_url="http://127.0.0.1:8100") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"host": HOSTNAME}).status_code == 400


# ------------------------------------------------------------------ certificate check


def test_valid_certificate_passes(good_files: Any, tmp_path: Path) -> None:
    cert, key = good_files
    report = check_tls_files(https_settings(cert, key, tmp_path))
    assert report.ok, report.problems
    assert "PRIVATE" not in str(report.summary)


def test_self_signed_warns_but_is_allowed(tmp_path: Path) -> None:
    cert, key = make_server_cert(tmp_path / "s", None)
    report = check_tls_files(https_settings(cert, key, tmp_path))
    assert report.ok
    assert any("self-signed" in w for w in report.warnings)


def test_non_pem_files_rejected(tmp_path: Path) -> None:
    junk = tmp_path / "junk.pem"
    junk.write_text("not a certificate", encoding="utf-8")
    assert not check_tls_files(https_settings(junk, junk, tmp_path)).ok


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


def test_tls_context_is_modern(good_files: Any, tmp_path: Path) -> None:
    """The context uvicorn builds from our options: TLS 1.2+ and forward-secret AEAD only."""
    cert, key = good_files
    o = kiosk_entry.uvicorn_options(https_settings(cert, key, tmp_path), no_reload=True)
    ctx = create_ssl_context(
        o["ssl_certfile"],
        o["ssl_keyfile"],
        None,
        ssl.PROTOCOL_TLS_SERVER,
        ssl.CERT_NONE,
        None,
        o["ssl_ciphers"],
    )
    assert ctx.minimum_version >= ssl.TLSVersion.TLSv1_2
    tls12 = [c for c in ctx.get_ciphers() if c["protocol"] == "TLSv1.2"]
    assert tls12
    assert all(c["aead"] and c["kea"] == "kx-ecdhe" for c in tls12)


# ------------------------------------------------------------------ real HTTPS server


class _Conn(http.client.HTTPSConnection):
    """Connect to 127.0.0.1 but present ``sni`` as the name (what DNS would do for real)."""

    def __init__(self, port: int, ctx: ssl.SSLContext, sni: str) -> None:
        super().__init__(sni, port, context=ctx, timeout=5)
        self._ctx, self._sni = ctx, sni

    def connect(self) -> None:
        raw = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        self.sock = self._ctx.wrap_socket(raw, server_hostname=self._sni)


def https(
    port: int,
    ctx: ssl.SSLContext,
    path: str,
    body: dict[str, str] | None = None,
    sni: str = HOSTNAME,
    host: str | None = None,
) -> tuple[int, dict[str, str], str]:
    conn = _Conn(port, ctx, sni)
    headers = {"Host": host or f"{HOSTNAME}:{port}"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    conn.request("POST" if body else "GET", path, json.dumps(body) if body else None, headers)
    r = conn.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read().decode()


@pytest.fixture
def live_https(good_files: Any, tmp_path: Path, ca: Ca) -> Any:
    cert, key = good_files
    with running_kiosk(https_settings(cert, key, tmp_path), synthetic_store(tmp_path)) as port:
        yield port, ssl.create_default_context(cafile=str(ca.path))  # full verification


def test_real_https_health_and_lookup(live_https: Any) -> None:
    port, trusted = live_https
    status, headers, _ = https(port, trusted, "/api/health")
    assert status == 200
    assert headers["strict-transport-security"] == "max-age=31536000"
    assert headers["cache-control"] == "no-store"
    assert "server" not in headers
    status, _, body = https(port, trusted, "/api/v1/lookup", {"student_number": STUDENT})
    assert status == 200
    assert json.loads(body)["exams"][0]["course_code"].startswith("MATH")
    status, _, body = https(port, trusted, "/api/v1/lookup", {"student_number": "999399999"})
    assert status == 200
    assert json.loads(body)["exams"] == []


def test_real_https_rejects_ip_host_header(live_https: Any) -> None:
    port, trusted = live_https
    assert https(port, trusted, "/api/health", host=BIND_IP)[0] == 400


def test_real_https_untrusted_by_default_clients(live_https: Any) -> None:
    port, _ = live_https
    with pytest.raises(ssl.SSLCertVerificationError):
        https(port, ssl.create_default_context(), "/api/health")  # system trust only


def test_real_https_wrong_name_rejected_by_client(live_https: Any) -> None:
    port, trusted = live_https
    with pytest.raises(ssl.SSLCertVerificationError):
        https(port, trusted, "/api/health", sni="other.testcentre.example")


def test_plain_http_cannot_talk_to_https_listener(live_https: Any) -> None:
    port, _ = live_https
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    with pytest.raises((http.client.HTTPException, OSError)):
        conn.request("GET", "/api/health", headers={"Host": HOSTNAME})
        conn.getresponse()


def test_real_http_development_mode_still_serves(tmp_path: Path) -> None:
    settings = make_settings(env="development", frontend_dist=tmp_path / "none")
    with running_kiosk(settings, synthetic_store(tmp_path)) as port:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request(
            "POST",
            "/api/v1/lookup",
            json.dumps({"student_number": STUDENT}),
            {"Content-Type": "application/json", "Host": "127.0.0.1"},
        )
        r = conn.getresponse()
        assert r.status == 200
        assert json.loads(r.read())["exams"][0]["course_code"].startswith("MATH")


@pytest.mark.parametrize("case", ["untrusted", "wrong_name", "expired"])
def test_real_clients_reject_invalid_certificates(tmp_path: Path, ca: Ca, case: str) -> None:
    """Even if a bad certificate were served, a validating client refuses it."""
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

    def serve() -> None:
        conn, _ = listener.accept()
        try:
            server_ctx.wrap_socket(conn, server_side=True).close()
        except (ssl.SSLError, OSError):
            conn.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    client_ctx = ssl.create_default_context(cafile=str(ca.path))
    try:
        raw = socket.create_connection(listener.getsockname(), timeout=5)
        with pytest.raises(ssl.SSLCertVerificationError):
            client_ctx.wrap_socket(raw, server_hostname=HOSTNAME)
        raw.close()
    finally:
        thread.join(5)
        listener.close()
