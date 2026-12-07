"""Start the STAFF portal:  python -m app.admin   (http://127.0.0.1:8100)

Separate process from the kiosk (python -m app). Always 127.0.0.1: the kiosk's
KIOSK_HOST / KIOSK_LAN_* settings never change where the staff portal listens.
For local development sign-in set KIOSK_ENV=development and KIOSK_ADMIN_AUTH=development.
Microsoft sign-in: KIOSK_ADMIN_AUTH=entra plus the KIOSK_ENTRA_* settings from IT
(docs/authentication.md). If they are missing or unusable the portal does NOT start
(exit code 2): it never falls back to another sign-in.
Logs: <project>/logs/staff.log (rotated).
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Sequence

import uvicorn
from pydantic import ValidationError

from app.admin.entra import check_entra_ready
from app.admin.main import install_access_log_redaction
from app.config import STAFF_BIND_HOST, get_settings
from app.runtime import (
    EXIT_INVALID_CONFIG,
    check_bindable,
    clear_config_error,
    configure_logging,
    report_config_error,
    running_normally,
    stopped_by_staff,
)

logger = logging.getLogger(__name__)


def main(argv: Sequence[str] | None = None) -> int:
    del argv  # no options; accepted for symmetry with python -m app
    try:
        settings = get_settings()  # refuses development sign-in outside development
    except ValidationError as exc:
        return report_config_error("staff", exc)
    if stopped_by_staff(settings):
        return 0  # stopped on purpose (stop-services.ps1): stay stopped, quietly
    log_file = configure_logging(settings, "staff")
    if settings.admin_auth == "entra":
        report = check_entra_ready(settings)
        for problem_text in report.problems:
            logger.error("Microsoft sign-in is not usable: %s", problem_text)
        if report.problems:
            logger.error("Staff portal NOT started (fails closed). See docs/authentication.md.")
            return EXIT_INVALID_CONFIG
        for note in report.warnings:
            logger.warning("Microsoft sign-in: %s", note)
    clear_config_error(settings, "staff")
    install_access_log_redaction()
    problem = check_bindable(
        STAFF_BIND_HOST,
        settings.admin_port,
        already_running=lambda: running_normally(settings, "staff", settings.admin_port),
    )
    if problem is not None:
        return problem
    logger.info(
        "Starting staff portal on %s:%s (log file: %s)",
        STAFF_BIND_HOST,
        settings.admin_port,
        log_file,
    )
    uvicorn.run(
        "app.admin.main:create_admin_app",
        factory=True,
        host=STAFF_BIND_HOST,
        port=settings.admin_port,
        log_config=None,
        server_header=False,
        proxy_headers=False,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
