"""Shared pytest fixtures."""

from __future__ import annotations

import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

# TestClient's default host is "testserver", which TrustedHostMiddleware would
# (correctly) reject. Use the same origin the kiosk browser will use.
KIOSK_ORIGIN = "http://127.0.0.1"


def make_settings(**overrides: object) -> Settings:
    """Settings isolated from any developer backend/.env file AND from the real data/
    folder: unless a test says otherwise it gets a fresh, empty data directory and no
    background publication polling."""
    overrides.setdefault("data_dir", Path(tempfile.mkdtemp(prefix="kiosk-test-")))
    overrides.setdefault("publish_poll_seconds", 0)
    overrides.setdefault("staff_folder_import", False)  # background watcher: opt in per test
    overrides.setdefault("uploads_auto_import", False)  # kiosk uploads importer: opt in
    # Status files and logs go to a temporary folder, never the project's logs/.
    overrides.setdefault("log_dir", Path(tempfile.mkdtemp(prefix="kiosk-logs-")))
    return Settings(_env_file=None, **overrides)  # type: ignore[call-arg]


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return make_settings(env="production", frontend_dist=tmp_path / "no-frontend-build")


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as test_client:
        yield test_client
