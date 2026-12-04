"""Optional LAN mode (docs/lan-mode.md): off by default, explicit, student app only."""

from __future__ import annotations

from datetime import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.__main__ as kiosk_entry
import app.admin.__main__ as admin_entry
from app.admin.main import create_admin_app
from app.config import Settings
from app.main import create_app
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import ACCOMMODATION_SENTINEL, SyntheticRow, write_workbook
from tests.conftest import KIOSK_ORIGIN, make_settings

LAN_IP = "10.150.34.72"  # synthetic example; any private IPv4 works


def _synthetic_row(student: str) -> SyntheticRow:
    return SyntheticRow(
        begin=time(9, 0),
        end=time(12, 0),
        student_number=int(student),
        last_name="Mockwell",
        first_name="Jordan",
        subject="MATH",
        code_title="1020U Calculus II",
        test_room="SHA 356",
        seat="Seat 7",
        faculty="Instructor B",
        accommodation=ACCOMMODATION_SENTINEL,
    )


def lan_settings(tmp_path: Path, **overrides: object) -> Settings:
    overrides.setdefault("env", "production")
    overrides.setdefault("frontend_dist", tmp_path / "no-frontend-build")
    return make_settings(lan_enabled=True, lan_host=LAN_IP, **overrides)


def _capture_uvicorn(monkeypatch: pytest.MonkeyPatch, module: Any) -> dict[str, Any]:
    """Record what uvicorn would be started with; skip the real port/address probe."""
    captured: dict[str, Any] = {}
    monkeypatch.setattr(module.uvicorn, "run", lambda *a, **kw: captured.update(kw))
    monkeypatch.setattr(module, "check_bindable", lambda *a, **kw: None)
    return captured


# ------------------------------------------------------------------ defaults


def test_lan_mode_is_off_by_default() -> None:
    settings = make_settings()
    assert settings.lan_enabled is False
    assert settings.lan_host is None
    assert settings.kiosk_bind_host == "127.0.0.1"
    assert settings.kiosk_allowed_hosts == ["127.0.0.1", "localhost"]


def test_lan_host_without_enabling_is_ignored() -> None:
    settings = make_settings(lan_host=LAN_IP)
    assert settings.kiosk_bind_host == "127.0.0.1"
    assert LAN_IP not in settings.kiosk_allowed_hosts


def test_default_kiosk_rejects_lan_host_header(client: TestClient) -> None:
    assert client.get("/api/health", headers={"host": f"{LAN_IP}:8000"}).status_code == 400


def test_kiosk_entrypoint_binds_loopback_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = _capture_uvicorn(monkeypatch, kiosk_entry)
    monkeypatch.setattr(kiosk_entry, "get_settings", make_settings)
    kiosk_entry.main([])
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8000
    assert captured["proxy_headers"] is False


# ------------------------------------------------------------------ explicit LAN mode


def test_lan_mode_reads_from_kiosk_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIOSK_LAN_ENABLED", "true")
    monkeypatch.setenv("KIOSK_LAN_HOST", LAN_IP)
    settings = make_settings()
    assert settings.kiosk_bind_host == LAN_IP
    assert settings.kiosk_allowed_hosts == ["127.0.0.1", "localhost", LAN_IP]
    assert settings.host == "127.0.0.1"  # the loopback setting itself is untouched


def test_kiosk_entrypoint_binds_only_the_configured_lan_address(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured = _capture_uvicorn(monkeypatch, kiosk_entry)
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: lan_settings(tmp_path))
    kiosk_entry.main([])
    assert captured["host"] == LAN_IP
    assert captured["host"] not in {"0.0.0.0", "::"}  # noqa: S104


@pytest.mark.parametrize("host", [LAN_IP, f"{LAN_IP}:8000", "127.0.0.1:8000", "localhost"])
def test_lan_kiosk_accepts_configured_hosts(tmp_path: Path, host: str) -> None:
    with TestClient(create_app(lan_settings(tmp_path)), base_url=KIOSK_ORIGIN) as client:
        assert client.get("/api/health", headers={"host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    ["10.150.34.73", "10.150.34.72.evil.example", "evil.example", "192.168.1.50", "0.0.0.0"],  # noqa: S104
)
def test_lan_kiosk_rejects_other_host_headers(tmp_path: Path, host: str) -> None:
    with TestClient(create_app(lan_settings(tmp_path)), base_url=KIOSK_ORIGIN) as client:
        response = client.get("/api/health", headers={"host": host})
    assert response.status_code == 400
    assert response.headers["x-content-type-options"] == "nosniff"


def test_lan_kiosk_keeps_privacy_headers_and_no_cors(tmp_path: Path) -> None:
    with TestClient(create_app(lan_settings(tmp_path)), base_url=f"http://{LAN_IP}:8000") as c:
        response = c.get("/api/health", headers={"origin": "http://evil.example"})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert "access-control-allow-origin" not in response.headers


def test_lan_kiosk_never_serves_api_docs_even_in_development(tmp_path: Path) -> None:
    settings = lan_settings(tmp_path, env="development")
    assert settings.kiosk_api_docs_enabled is False
    with TestClient(create_app(settings), base_url=f"http://{LAN_IP}:8000") as client:
        assert client.get("/api/docs").status_code == 404
        assert client.get("/api/openapi.json").status_code == 404
        # And the CSP is not relaxed for the docs paths.
        assert "content-security-policy" in client.get("/api/docs").headers


def test_development_docs_still_work_on_localhost_without_lan(tmp_path: Path) -> None:
    settings = make_settings(env="development", frontend_dist=tmp_path / "none")
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as client:
        assert client.get("/api/openapi.json").status_code == 200


def test_lan_kiosk_serves_frontend_and_not_data_files(tmp_path: Path) -> None:
    dist = tmp_path / "out"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>kiosk</title>", encoding="utf-8")
    settings = lan_settings(tmp_path, frontend_dist=dist, data_dir=tmp_path / "data")
    with TestClient(create_app(settings), base_url=f"http://{LAN_IP}:8000") as client:
        assert "kiosk" in client.get("/").text
        for path in ("/data/publish/active.json", "/.env", "/backend/.env", "/../data"):
            assert client.get(path).status_code == 404


def test_lan_kiosk_lookup_and_rate_limit_unchanged(tmp_path: Path) -> None:
    """A synthetic student is found from an iPad-style origin; the shared limit still holds."""
    workbook = tmp_path / "synthetic-day.xlsx"
    write_workbook([_synthetic_row("999200001")], workbook)
    store = ScheduleStore()
    store.load(workbook)
    settings = lan_settings(tmp_path, lookup_max_requests=2, lookup_window_seconds=60)
    app = create_app(settings, schedule_store=store)
    with TestClient(app, base_url=f"http://{LAN_IP}:8000") as client:
        found = client.post("/api/v1/lookup", json={"student_number": "999200001"})
        missing = client.post("/api/v1/lookup", json={"student_number": "999299999"})
        limited = client.post("/api/v1/lookup", json={"student_number": "999200001"})
    assert found.status_code == 200
    assert found.json()["exams"][0]["course_code"].startswith("MATH")
    assert found.headers["cache-control"] == "no-store"
    assert missing.status_code == 200
    assert missing.json()["exams"] == []
    assert limited.status_code == 429
    assert "retry-after" in limited.headers


# ------------------------------------------------------------------ invalid config


@pytest.mark.parametrize(
    "lan_host",
    [
        "0.0.0.0",  # noqa: S104  unrestricted bind
        "127.0.0.1",  # loopback is not a LAN address
        "8.8.8.8",  # public internet address
        "169.254.10.20",  # link-local (no DHCP lease)
        "224.0.0.1",  # multicast
        "fd00::1",  # IPv6 not supported in LAN mode
        "laptop.local",  # names are not accepted
        "10.150.34.72:8000",  # port belongs in KIOSK_PORT
        "10.150.34",
    ],
)
def test_invalid_lan_host_is_rejected(lan_host: str) -> None:
    with pytest.raises(ValidationError, match="lan_host"):
        make_settings(lan_enabled=True, lan_host=lan_host)


def test_enabling_lan_without_an_address_fails_closed() -> None:
    with pytest.raises(ValidationError, match="KIOSK_LAN_HOST"):
        make_settings(lan_enabled=True)


def test_blank_lan_host_counts_as_missing() -> None:
    with pytest.raises(ValidationError, match="KIOSK_LAN_HOST"):
        make_settings(lan_enabled=True, lan_host="  ")


def test_kiosk_host_setting_still_refuses_non_loopback() -> None:
    """LAN mode is the ONLY way off loopback; KIOSK_HOST keeps its old guard."""
    with pytest.raises(ValidationError, match="loopback"):
        make_settings(lan_enabled=True, lan_host=LAN_IP, host=LAN_IP)


# ------------------------------------------------------------------ staff portal


def test_staff_entrypoint_binds_loopback_even_in_lan_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    captured = _capture_uvicorn(monkeypatch, admin_entry)
    monkeypatch.setattr(admin_entry, "get_settings", lambda: lan_settings(tmp_path))
    admin_entry.main([])
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 8100


@pytest.mark.parametrize("host", [LAN_IP, f"{LAN_IP}:8100"])
def test_staff_app_rejects_lan_host_header_in_lan_mode(tmp_path: Path, host: str) -> None:
    settings = lan_settings(tmp_path, staff_portal_dist=tmp_path / "no-portal")
    app = create_admin_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:8100") as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health", headers={"host": host}).status_code == 400
