"""Start the kiosk server:  python -m app   [--no-reload]

Host and port come from validated settings, so the server cannot be started
on a non-loopback interface by mistake. The only exception is optional LAN mode
(KIOSK_LAN_ENABLED=true + KIOSK_LAN_HOST), which binds to that one private address.
Secure LAN mode (KIOSK_HTTPS_ENABLED=true) keeps this server on loopback: Caddy
(python -m app.proxy) is then the only network-facing service.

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

import uvicorn
from pydantic import ValidationError

from app.config import BACKEND_DIR, get_settings
from app.runtime import (
    check_bindable,
    clear_config_error,
    configure_logging,
    report_config_error,
    stopped_by_staff,
)

logger = logging.getLogger(__name__)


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
        logger.info(
            "SECURE LAN MODE: kiosk on %s only; iPads use https://%s/ through Caddy "
            "(python -m app.proxy)",
            host,
            settings.https_hostname,
        )
    elif settings.lan_enabled:
        logger.warning(
            "LAN MODE: student kiosk listening on http://%s:%s (plain HTTP). Synthetic "
            "test data only until HTTPS, network and security approval are in place.",
            host,
            settings.port,
        )
    wait = settings.lan_wait_seconds if settings.lan_enabled else 0
    problem = check_bindable(host, settings.port, wait_seconds=wait)
    if problem is not None:
        return problem
    reload = settings.is_development and not args.no_reload
    logger.info("Starting kiosk on %s:%s (log file: %s)", host, settings.port, log_file)
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=host,
        port=settings.port,
        reload=reload,
        reload_dirs=[str(BACKEND_DIR / "app")] if reload else None,
        log_config=None,  # use the handlers above (file + console), not uvicorn's own
        server_header=False,  # don't advertise server software/version
        # Never trust X-Forwarded-*, even behind Caddy: nothing depends on the client address.
        proxy_headers=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
