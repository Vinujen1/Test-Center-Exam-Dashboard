from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app import __version__
from app.main import create_app
from tests.conftest import KIOSK_ORIGIN, make_settings


def test_health_returns_ok_and_version(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_health_is_never_cached(client: TestClient) -> None:
    response = client.get("/api/health")

    assert response.headers["cache-control"] == "no-store"


def test_health_rejects_wrong_method(client: TestClient) -> None:
    assert client.post("/api/health").status_code == 405


def test_unknown_api_path_is_json_404_not_html(client: TestClient) -> None:
    response = client.get("/api/does-not-exist")

    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/json")


def test_api_docs_disabled_in_production(client: TestClient) -> None:
    assert client.get("/api/docs").status_code == 404
    assert client.get("/api/openapi.json").status_code == 404


def test_api_docs_enabled_in_development(tmp_path: Path) -> None:
    settings = make_settings(env="development", frontend_dist=tmp_path / "none")
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as dev_client:
        assert dev_client.get("/api/openapi.json").status_code == 200
        assert dev_client.get("/api/docs").status_code == 200
