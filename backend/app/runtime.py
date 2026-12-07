"""Operational helpers shared by the kiosk (python -m app) and the staff portal
(python -m app.admin): log files, a start-up port check, and a status file.

Nothing here handles student data. Log lines and status files hold only ids, dates,
counts, paths, ports and error TYPES, so they are safe to read when troubleshooting.

Status files (<log_dir>/kiosk-status.json, <log_dir>/staff-status.json) are written by
each running service every STATUS_INTERVAL seconds and read by
scripts/windows/diagnose.ps1. They are local files only: no HTTP endpoint exposes them,
so the student kiosk reveals nothing new to the network.
"""

from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import socket
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_MARK = "_exam_kiosk_handler"
STATUS_INTERVAL = 15.0  # seconds between status-file updates

# Exit codes for a start-up that cannot work. Task Scheduler shows them as "Last Run
# Result"; scripts/windows/diagnose.ps1 explains them.
EXIT_INVALID_CONFIG = 2
EXIT_PORT_IN_USE = 3
EXIT_ALREADY_RUNNING = 0  # our own service already serves the port: nothing to do
EXIT_ADDRESS_UNAVAILABLE = 4
# 5 = HTTPS mode with a certificate that is not usable (app.tls).

_IN_USE = {errno.EADDRINUSE, 10048}  # 10048 = WSAEADDRINUSE (Windows)
_NOT_AVAILABLE = {errno.EADDRNOTAVAIL, 10049}  # 10049 = WSAEADDRNOTAVAIL (Windows)


def configure_logging(settings: Settings, service: str) -> Path | None:
    """INFO logging to <log_dir>/<service>.log (rotated: log_max_bytes x log_backup_count)
    and to the console when there is one (pythonw.exe and Task Scheduler have none).

    Returns the log file path, or None if the folder cannot be written (the service still
    runs; the problem is reported on the console)."""
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for handler in list(root.handlers):  # idempotent: replace only OUR earlier handlers
        if getattr(handler, _MARK, False):
            root.removeHandler(handler)
            handler.close()
    formatter = logging.Formatter(LOG_FORMAT)
    if sys.stderr is not None:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(formatter)
        setattr(console, _MARK, True)
        root.addHandler(console)
    path = settings.log_dir / f"{service}.log"
    try:
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            path,
            maxBytes=settings.log_max_bytes,
            backupCount=settings.log_backup_count,
            encoding="utf-8",
        )
    except OSError as exc:
        logger.error("Cannot write log files in %s (%s)", settings.log_dir, type(exc).__name__)
        return None
    file_handler.setFormatter(formatter)
    setattr(file_handler, _MARK, True)
    root.addHandler(file_handler)
    return path


def local_ipv4_addresses() -> list[str]:
    """This computer's IPv4 addresses (for messages only; best effort)."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    return sorted({str(info[4][0]) for info in infos})


def check_bindable(
    host: str,
    port: int,
    *,
    wait_seconds: float = 0,
    poll_seconds: float = 5.0,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    already_running: Callable[[], bool] | None = None,
) -> int | None:
    """Make sure the server can listen on host:port BEFORE starting it.

    Returns None if it can, or an exit code after logging a message staff can act on:
      * port in use by THIS service, which is running normally (``already_running``, e.g.
        the startup task's periodic restart check) -> EXIT_ALREADY_RUNNING, logged as INFO:
        a healthy instance is not a failure
      * port already in use otherwise -> EXIT_PORT_IN_USE
      * address not on this machine -> wait up to ``wait_seconds`` (Wi-Fi still
        connecting), then EXIT_ADDRESS_UNAVAILABLE (the LAN IP changed)
    """
    deadline = monotonic() + wait_seconds
    announced = False
    while True:
        probe = socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET)
        try:
            probe.bind((host, port))
            return None
        except OSError as exc:
            code = exc.errno if exc.errno is not None else getattr(exc, "winerror", None)
            if code in _IN_USE:
                if already_running is not None and already_running():
                    logger.info("Already running normally on port %d; nothing to start", port)
                    return EXIT_ALREADY_RUNNING
                logger.error(
                    "Port %d on %s is already in use. The service is probably already "
                    "running (check with diagnose.ps1); otherwise another program is "
                    "using the port.",
                    port,
                    host,
                )
                return EXIT_PORT_IN_USE
            if code not in _NOT_AVAILABLE:
                raise
            if monotonic() >= deadline:
                logger.error(
                    "The configured address %s is not assigned to this computer (its IPv4 "
                    "addresses now: %s). Reconnect the Wi-Fi, or if the laptop's IP has "
                    "changed, update KIOSK_LAN_HOST (or KIOSK_HTTPS_BIND_HOST) in backend/.env "
                    "and ask IT to update the firewall rule.",
                    host,
                    ", ".join(local_ipv4_addresses()) or "none",
                )
                return EXIT_ADDRESS_UNAVAILABLE
            if not announced:
                logger.warning(
                    "Waiting up to %d s for %s to be assigned (network not ready yet)",
                    int(wait_seconds),
                    host,
                )
                announced = True
            sleep(poll_seconds)
        finally:
            probe.close()


def running_normally(settings: Settings, service: str, port: int) -> bool:
    """True if <log_dir>/<service>-status.json says this service is running on `port` and
    was updated recently (it is rewritten every STATUS_INTERVAL seconds while running).
    Used ONLY when the port is already taken, to tell "already running" from "another
    program". No process is signalled (on Windows, os.kill would terminate it)."""
    try:
        body = json.loads((settings.log_dir / f"{service}-status.json").read_text("utf-8"))
        updated = datetime.fromisoformat(str(body["updated_at"]))
    except (OSError, ValueError, KeyError, TypeError):
        return False
    age = (datetime.now(UTC) - updated).total_seconds()
    return (
        body.get("state") == "running" and body.get("port") == port and age <= 3 * STATUS_INTERVAL
    )


def _json_value(value: object) -> str:
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else str(value)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class StatusFile:
    """<log_dir>/<service>-status.json, replaced atomically so readers never see half."""

    def __init__(self, settings: Settings, service: str) -> None:
        self.path = settings.log_dir / f"{service}-status.json"
        self._base: dict[str, Any] = {
            "service": service,
            "pid": os.getpid(),
            "started_at": _now(),
            "data_dir": str(settings.data_dir.resolve()),
        }
        self._warned = False

    def write(self, state: str, fields: dict[str, Any]) -> None:
        body = {**self._base, **fields, "state": state, "updated_at": _now()}
        tmp = self.path.with_name(f".{self.path.name}.{os.getpid()}.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(body, indent=2, default=_json_value), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError as exc:
            if not self._warned:  # once: a read-only log folder must not flood the log
                logger.warning("Cannot write status file (%s)", type(exc).__name__)
                self._warned = True
            tmp.unlink(missing_ok=True)

    async def run_forever(self, fields: Callable[[], dict[str, Any]]) -> None:
        while True:
            try:
                self.write("running", fields())
            except Exception as exc:  # noqa: BLE001 - status must never stop the service
                logger.warning("Status update failed: %s", type(exc).__name__)
            await asyncio.sleep(STATUS_INTERVAL)


def report_config_error(service: str, exc: ValidationError) -> int:
    """backend/.env is invalid, so there are no settings (and no log folder) yet. Write
    the reasons to <project>/logs/<service>-startup-error.log and the console. Setting
    NAMES and rules only: the submitted values are never included."""
    reasons = []
    for err in exc.errors(include_input=False, include_url=False):
        name = "_".join(str(part) for part in err["loc"]).upper()
        reasons.append(f"  {'KIOSK_' + name if name else 'backend/.env'}: {err['msg']}")
    lines = [
        f"{_now()} {service} did not start: backend/.env has invalid settings.",
        *reasons,
        "Fix backend/.env (see backend/.env.example), then start the service again.",
    ]
    text = "\n".join(lines) + "\n"
    if sys.stderr is not None:
        sys.stderr.write(text)
    try:
        folder = PROJECT_ROOT / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{service}-startup-error.log").write_text(text, encoding="utf-8")
    except OSError:
        pass
    return EXIT_INVALID_CONFIG


def clear_config_error(settings: Settings, service: str) -> None:
    """A successful start removes an old startup-error file so it cannot mislead."""
    (PROJECT_ROOT / "logs" / f"{service}-startup-error.log").unlink(missing_ok=True)
    (settings.log_dir / f"{service}-startup-error.log").unlink(missing_ok=True)


STOP_FLAG = "STOPPED"


def stopped_by_staff(settings: Settings) -> bool:
    """scripts/windows/stop-services.ps1 leaves <log_dir>/STOPPED so that the scheduled
    restart check does not start the services again until start-services.ps1 removes it."""
    return (settings.log_dir / STOP_FLAG).exists()
