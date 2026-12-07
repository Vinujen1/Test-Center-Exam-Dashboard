"""A second start of a service that is ALREADY running normally (the startup task's
periodic restart check, or Start-TestCentre twice) is not a failure: it exits 0 quietly,
starts nothing, and never competes for the port. Another program on the port is still
reported as an error (exit 3)."""

from __future__ import annotations

import json
import logging
import socket
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.runtime import (
    EXIT_ALREADY_RUNNING,
    EXIT_PORT_IN_USE,
    STATUS_INTERVAL,
    check_bindable,
    running_normally,
)
from tests.conftest import make_settings


@pytest.fixture
def busy_port() -> Iterator[int]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        yield int(listener.getsockname()[1])


def _status(log_dir: Path, *, port: int, state: str = "running", age: float = 1.0) -> None:
    updated = datetime.now(UTC) - timedelta(seconds=age)
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "kiosk-status.json").write_text(
        json.dumps({"state": state, "port": port, "updated_at": updated.isoformat()}),
        encoding="utf-8",
    )


def test_healthy_instance_on_the_port_exits_quietly(
    busy_port: int, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    settings = make_settings(log_dir=tmp_path / "logs")
    _status(settings.log_dir, port=busy_port)
    result = check_bindable(
        "127.0.0.1",
        busy_port,
        already_running=lambda: running_normally(settings, "kiosk", busy_port),
    )
    assert result == EXIT_ALREADY_RUNNING == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.parametrize(
    "status",
    [
        None,  # no status file: not ours (or never started)
        {"state": "stopped"},  # stopped cleanly: whatever holds the port is not us
        {"age": 3 * STATUS_INTERVAL + 30},  # stale: crashed or hung
        {"other_port": True},  # our service, but on a different port
    ],
)
def test_anything_else_on_the_port_is_still_an_error(
    busy_port: int, tmp_path: Path, caplog: pytest.LogCaptureFixture, status: dict[str, object]
) -> None:
    settings = make_settings(log_dir=tmp_path / "logs")
    if status is not None:
        _status(
            settings.log_dir,
            port=busy_port + 1 if status.get("other_port") else busy_port,
            state=str(status.get("state", "running")),
            age=float(status.get("age", 1.0)),  # type: ignore[arg-type]
        )
    result = check_bindable(
        "127.0.0.1",
        busy_port,
        already_running=lambda: running_normally(settings, "kiosk", busy_port),
    )
    assert result == EXIT_PORT_IN_USE
    assert any(r.levelno >= logging.ERROR for r in caplog.records)


def test_damaged_status_file_is_not_trusted(tmp_path: Path) -> None:
    settings = make_settings(log_dir=tmp_path / "logs")
    settings.log_dir.mkdir(parents=True)
    (settings.log_dir / "kiosk-status.json").write_text("{ half", encoding="utf-8")
    assert running_normally(settings, "kiosk", 8000) is False
