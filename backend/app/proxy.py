"""Start the HTTPS reverse proxy (Caddy) for secure LAN mode:  python -m app.proxy

Only when KIOSK_HTTPS_ENABLED=true (docs/lan-mode.md (secure LAN mode)). In that mode Caddy is the
ONLY network-facing web service; the kiosk (python -m app) stays on 127.0.0.1.

Order of checks, each with one clear log line and exit code (shown by Task Scheduler
and explained by scripts/windows/diagnose.ps1):
  1. backend/.env valid and HTTPS mode on          else 2
  2. certificate files usable for the hostname    else 5 (app.tls)
  3. caddy.exe found                              else 6
  4. bind address assigned, port free             else 4 / 3
Then Caddy runs with deploy/caddy/Caddyfile until it stops; its exit code is returned.

Caddy gets its settings only through KIOSK_* environment variables for its own process.
Nothing is written to disk except logs/proxy.log, logs/caddy.log and the status file.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from pydantic import ValidationError

from app.config import PROJECT_ROOT, Settings, get_settings
from app.runtime import (
    EXIT_INVALID_CONFIG,
    StatusFile,
    check_bindable,
    clear_config_error,
    configure_logging,
    report_config_error,
    stopped_by_staff,
)
from app.tls import EXIT_TLS_INVALID, check_tls_files

logger = logging.getLogger(__name__)

CADDYFILE = PROJECT_ROOT / "deploy" / "caddy" / "Caddyfile"
EXIT_CADDY_MISSING = 6
STATUS_SECONDS = 15


def find_caddy(settings: Settings) -> Path | None:
    if settings.caddy_exe is not None:
        return settings.caddy_exe if settings.caddy_exe.is_file() else None
    found = shutil.which("caddy")
    return Path(found) if found else None


def _slashes(path: Path) -> str:
    """Caddyfile tokens: forward slashes are valid on Windows and need no escaping."""
    return str(path).replace("\\", "/")


def caddy_environment(settings: Settings) -> dict[str, str]:
    """The placeholders deploy/caddy/Caddyfile uses. Paths, names and ports only."""
    assert settings.tls_cert_file and settings.tls_key_file  # noqa: S101 - Settings checked
    return {
        "KIOSK_HTTPS_HOSTNAME": str(settings.https_hostname),
        "KIOSK_HTTPS_BIND_HOST": str(settings.https_bind_host),
        "KIOSK_HTTPS_PORT": str(settings.https_port),
        "KIOSK_PORT": str(settings.port),
        "KIOSK_TLS_CERT_FILE": _slashes(settings.tls_cert_file),
        "KIOSK_TLS_KEY_FILE": _slashes(settings.tls_key_file),
        "KIOSK_CADDY_LOG": _slashes(settings.log_dir / "caddy.log"),
    }


def caddy_command(caddy: Path) -> list[str]:
    return [str(caddy), "run", "--config", str(CADDYFILE), "--adapter", "caddyfile"]


def bind_child_lifetime(process: subprocess.Popen[bytes]) -> int | None:
    """Windows: put Caddy in a job object that is closed (and Caddy ended) when THIS
    process ends for any reason, including Stop-Process -Force or Task Scheduler "End".
    Without it a killed launcher would leave an orphaned Caddy still serving. Returns the
    job handle (keep it referenced), or None elsewhere / if Windows refuses (logged; the
    stop script also ends any Caddy started with this project's Caddyfile)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class _Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.OpenProcess.restype = wintypes.HANDLE
    job = kernel32.CreateJobObjectW(None, None)
    info = _Extended()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    handle = kernel32.OpenProcess(0x0001 | 0x0100, False, process.pid)  # TERMINATE|SET_QUOTA
    ok = (
        job
        and handle
        and kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        and kernel32.AssignProcessToJobObject(job, handle)
    )
    if handle:
        kernel32.CloseHandle(handle)
    if not ok:
        logger.warning(
            "Could not tie Caddy's lifetime to the launcher (Windows error %s)",
            ctypes.get_last_error(),
        )
        return None
    return int(job)


def main(argv: Sequence[str] | None = None) -> int:
    del argv  # no options
    try:
        settings = get_settings()
    except ValidationError as exc:
        return report_config_error("proxy", exc)
    if stopped_by_staff(settings):
        return 0
    configure_logging(settings, "proxy")
    clear_config_error(settings, "proxy")
    if not settings.https_enabled:
        logger.error("Secure LAN mode is off (KIOSK_HTTPS_ENABLED is not true); proxy not started")
        return EXIT_INVALID_CONFIG

    report = check_tls_files(settings)
    for warning in report.warnings:
        logger.warning("TLS: %s", warning)
    if not report.ok:
        for problem in report.problems:
            logger.error("TLS: %s", problem)
        logger.error(
            "HTTPS NOT started: fix the certificate configuration (python -m app.tls check)"
        )
        return EXIT_TLS_INVALID

    caddy = find_caddy(settings)
    if caddy is None:
        logger.error(
            "caddy.exe not found (KIOSK_CADDY_EXE or PATH). IT installs Caddy: see "
            "docs/lan-mode.md (secure LAN mode)"
        )
        return EXIT_CADDY_MISSING

    host, port = str(settings.https_bind_host), settings.https_port
    bind_error = check_bindable(host, port, wait_seconds=settings.https_wait_seconds)
    if bind_error is not None:
        return bind_error

    status = StatusFile(settings, "proxy")
    fields = {
        "url": f"https://{settings.https_hostname}:{port}/",
        "bind_host": host,
        "https_port": port,
        "upstream": f"127.0.0.1:{settings.port}",
        "caddy_exe": str(caddy),
        "cert_not_after": report.summary.get("not_after"),
        "cert_sha256": report.summary.get("sha256"),
    }
    logger.info(
        "Starting Caddy: https://%s:%s/ on %s -> 127.0.0.1:%s",
        settings.https_hostname,
        port,
        host,
        settings.port,
    )
    env = {**os.environ, **caddy_environment(settings)}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # Caddy reports start-up errors (bad Caddyfile, unreadable key) on stderr before its own
    # log file is configured: keep them, appended, in logs/caddy-console.log.
    console = settings.log_dir / "caddy-console.log"
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    with (
        console.open("ab") as out,
        subprocess.Popen(  # noqa: S603 - fixed argv, no shell, executable chosen by staff/IT
            caddy_command(caddy),
            env=env,
            cwd=PROJECT_ROOT,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
        ) as process,
    ):
        job = bind_child_lifetime(process)  # noqa: F841 - must stay referenced while Caddy runs
        try:
            while True:
                status.write("running", {**fields, "caddy_pid": process.pid})
                try:
                    code = process.wait(timeout=STATUS_SECONDS)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if process.poll() is None:  # launcher interrupted: never leave Caddy behind
                process.kill()
                process.wait()
    status.write("stopped", {**fields, "caddy_exit_code": code})
    (logger.info if code == 0 else logger.error)(
        "Caddy stopped (exit code %s); see logs/caddy.log", code
    )
    return code


if __name__ == "__main__":
    sys.exit(main())
