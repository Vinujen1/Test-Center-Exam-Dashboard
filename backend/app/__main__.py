"""Start the kiosk server:  python -m app

Host and port come from validated settings, so the server cannot be started
on a non-loopback interface by mistake.
"""

from __future__ import annotations

import logging

import uvicorn

from app.config import BACKEND_DIR, get_settings


def main() -> None:
    # Show the application's own INFO messages (e.g. "Kiosk now serving v-..."), not
    # only uvicorn's. Application log messages never contain student data (tested).
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
    settings = get_settings()
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=settings.host,
        port=settings.port,
        reload=settings.is_development,
        reload_dirs=[str(BACKEND_DIR / "app")] if settings.is_development else None,
        server_header=False,  # don't advertise server software/version
        proxy_headers=False,  # no reverse proxy exists; never trust X-Forwarded-*
    )


if __name__ == "__main__":
    main()
