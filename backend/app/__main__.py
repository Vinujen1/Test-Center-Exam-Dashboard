"""Start the kiosk server:  python -m app   [--no-reload]

Host and port come from validated settings, so the server cannot be started
on a non-loopback interface by mistake. The only exception is optional LAN mode
(KIOSK_LAN_ENABLED=true + KIOSK_LAN_HOST), which binds to that one private address.
Secure LAN mode (KIOSK_HTTPS_ENABLED=true) serves HTTPS ONLY, with uvicorn's own TLS, on
KIOSK_HTTPS_BIND_HOST:KIOSK_PORT. The certificate is checked first (app.tls); if it is
not usable the server does not start (exit code 5). Auto-reload is never used then.

Before starting, the port is checked so a second copy, or a LAN address that is not
(yet) assigned, gives one clear log line and exit code instead of a traceback.
Logs: <project>/logs/kiosk.log (rotated). Unattended starts (Task Scheduler) pass
--no-reload so development auto-reload is never used there.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from typing import Any

import uvicorn
from pydantic import ValidationError

from app.config import BACKEND_DIR, Settings, get_settings
from app.runtime import (
    check_bindable,
    clear_config_error,
    configure_logging,
    report_config_error,
    running_normally,
    stopped_by_staff,
)
from app.tls import EXIT_TLS_INVALID, check_tls_files

logger = logging.getLogger(__name__)

TLS12_CIPHERS = "ECDHE+AESGCM:ECDHE+CHACHA20"


def uvicorn_options(settings: Settings, *, no_reload: bool) -> dict[str, Any]:
    """Everything uvicorn.run gets. One listener: HTTPS only in secure mode (uvicorn has no
    second, plain-HTTP port), plain HTTP otherwise."""
    secure = settings.https_enabled
    reload = settings.is_development and not no_reload and not secure
    options: dict[str, Any] = {
        "factory": True,
        "host": settings.kiosk_bind_host,
        "port": settings.port,
        "reload": reload,
        "reload_dirs": [str(BACKEND_DIR / "app")] if reload else None,
        "log_config": None,  # use our handlers (file + console), not uvicorn's own
        "server_header": False,  # don't advertise server software/version
        # Never trust X-Forwarded-*: there is no proxy, and nothing uses the client address.
        "proxy_headers": False,
    }
    if secure:
        # Python's TLS server context: TLS 1.2 minimum; the whole chain in the file is sent.
        options["ssl_certfile"] = str(settings.tls_cert_file)
        options["ssl_keyfile"] = str(settings.tls_key_file)
        # uvicorn's default ("TLSv1") would REPLACE Python's secure cipher defaults. TLS 1.2:
        # forward secrecy + AEAD only. (TLS 1.3 suites are not affected by this setting.)
        options["ssl_ciphers"] = TLS12_CIPHERS
    return options


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app", description="Student exam kiosk")
    parser.add_argument(
        "--no-reload",
        action="store_true",
        help="never auto-reload on code changes (for unattended/scheduled starts)",
    )
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except ValidationError as exc:
        return report_config_error("kiosk", exc)
    if stopped_by_staff(settings):
        return 0  # stopped on purpose (stop-services.ps1): stay stopped, quietly
    # Application log messages never contain student data (tested).
    log_file = configure_logging(settings, "kiosk")
    clear_config_error(settings, "kiosk")
    host = settings.kiosk_bind_host
    if settings.https_enabled:
        report = check_tls_files(settings)
        for warning in report.warnings:
            logger.warning("TLS: %s", warning)
        if not report.ok:
            for problem in report.problems:
                logger.error("TLS: %s", problem)
            logger.error("HTTPS NOT started: fix the certificate (python -m app.tls check)")
            return EXIT_TLS_INVALID
        logger.info(
            "SECURE LAN MODE: HTTPS only on %s:%s; iPads use https://%s:%s/ (certificate "
            "valid until %s)",
            host,
            settings.port,
            settings.https_hostname,
            settings.port,
            report.summary.get("not_after"),
        )
    elif settings.lan_enabled:
        logger.warning(
            "LAN MODE: student kiosk listening on http://%s:%s (plain HTTP). Synthetic "
            "test data only until HTTPS, network and security approval are in place.",
            host,
            settings.port,
        )
    wait = settings.lan_wait_seconds if settings.network_facing else 0
    bind_error = check_bindable(
        host,
        settings.port,
        wait_seconds=wait,
        already_running=lambda: running_normally(settings, "kiosk", settings.port),
    )
    if bind_error is not None:
        return bind_error
    logger.info("Starting kiosk on %s:%s (log file: %s)", host, settings.port, log_file)
    uvicorn.run("app.main:create_kiosk_app", **uvicorn_options(settings, no_reload=args.no_reload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
