"""Start the STAFF portal:  python -m app.admin   (http://127.0.0.1:8100)

Separate process from the kiosk (python -m app). Loopback only. For local development
sign-in set KIOSK_ENV=development and KIOSK_ADMIN_AUTH=development.
"""

from __future__ import annotations

import logging

import uvicorn

from app.config import get_settings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
    settings = get_settings()  # refuses development sign-in outside development
    uvicorn.run(
        "app.admin.main:create_admin_app",
        factory=True,
        host=settings.host,
        port=settings.admin_port,
        server_header=False,
        proxy_headers=False,
    )


if __name__ == "__main__":
    main()
