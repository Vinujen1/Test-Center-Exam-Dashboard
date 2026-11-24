"""The FastAPI process serves the static Next.js export on the same origin as /api."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import create_app
from tests.conftest import KIOSK_ORIGIN, make_settings


def _client_with_build(tmp_path: Path) -> TestClient:
    dist = tmp_path / "out"
    dist.mkdir()
    (dist / "index.html").write_text("<!doctype html><title>Kiosk</title>", encoding="utf-8")
    # A file OUTSIDE the build directory that must never be served.
    (tmp_path / "secret.txt").write_text("do-not-serve", encoding="utf-8")
    settings = make_settings(frontend_dist=dist)
    return TestClient(create_app(settings), base_url=KIOSK_ORIGIN)


def test_root_serves_index_html_with_csp(tmp_path: Path) -> None:
    with _client_with_build(tmp_path) as client:
        response = client.get("/")

    assert response.status_code == 200
    assert "<title>Kiosk</title>" in response.text
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_api_is_not_shadowed_by_static_mount(tmp_path: Path) -> None:
    with _client_with_build(tmp_path) as client:
        response = client.get("/api/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_path_traversal_outside_build_is_blocked(tmp_path: Path) -> None:
    with _client_with_build(tmp_path) as client:
        for path in ("/%2e%2e/secret.txt", "/..%2fsecret.txt", "/%2e%2e%2fsecret.txt"):
            response = client.get(path)
            assert response.status_code == 404, path
            assert "do-not-serve" not in response.text


def test_missing_build_serves_api_only(client: TestClient) -> None:
    assert client.get("/").status_code == 404
    assert client.get("/api/health").status_code == 200
