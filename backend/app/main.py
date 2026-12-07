"""Application factory.

One process serves two things on one origin (http://127.0.0.1:<port>):

    /api/...   -> the JSON API (a FastAPI sub-application)
    /...       -> the static Next.js export in frontend/out

Because the page and the API share an origin, no CORS configuration exists,
and therefore none can be misconfigured.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from datetime import date
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.api import health, lookup
from app.config import Settings, get_settings
from app.publishing.service import PublishingService
from app.publishing.uploads import UploadsImporter
from app.publishing.watcher import PublicationWatcher, SyncResult
from app.runtime import StatusFile, configure_logging
from app.schedule.models import ScheduleRejectedError
from app.schedule.store import ScheduleStore
from app.security.headers import SecurityHeadersMiddleware
from app.security.rate_limit import LookupRateLimiter

logger = logging.getLogger(__name__)

INVALID_INPUT_TEXT = "Please enter a valid nine-digit student number."


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Replace FastAPI's default 422 body.

    The default lists every error WITH the submitted value (``"input": "99912345"``).
    That would echo student numbers back and into any client-side error logging, so
    this API answers with one fixed sentence instead.
    """
    return JSONResponse(status_code=422, content={"detail": INVALID_INPUT_TEXT})


def _load_override(settings: Settings, store: ScheduleStore) -> None:
    """DEVELOPMENT override: KIOSK_SCHEDULE_PATH bypasses publishing entirely."""
    assert settings.schedule_path is not None  # noqa: S101
    logger.warning("KIOSK_SCHEDULE_PATH override in use: publications are ignored")
    try:
        store.load(settings.schedule_path, exam_date=settings.schedule_exam_date)
    except ScheduleRejectedError as exc:
        # The kiosk still starts and shows "not available"; staff see the reason here.
        logger.error("Startup schedule rejected (%s); lookups will return 503", exc.reason.value)


def _create_api(settings: Settings, store: ScheduleStore, limiter: LookupRateLimiter) -> FastAPI:
    """The JSON API. Unknown /api paths return JSON 404s, never the HTML page."""
    dev = settings.kiosk_api_docs_enabled  # off in LAN mode even when developing
    api = FastAPI(
        title="Exam Kiosk API",
        version=__version__,
        docs_url="/docs" if dev else None,
        redoc_url=None,
        openapi_url="/openapi.json" if dev else None,
    )
    # Shared objects, created once; routes receive them through dependencies.
    api.state.schedule_store = store
    api.state.lookup_limiter = limiter
    api.add_exception_handler(RequestValidationError, _validation_error_handler)
    api.include_router(health.router)
    api.include_router(lookup.router)
    return api


def create_kiosk_app() -> FastAPI:
    """What `python -m app` serves (uvicorn factory). With development auto-reload, uvicorn
    runs the app in a NEW process that does not inherit the log set-up, so without this the
    kiosk's own messages ("Kiosk now serving ...") never reached logs/kiosk.log."""
    settings = get_settings()
    configure_logging(settings, "kiosk")  # idempotent: replaces only our own handlers
    return create_app(settings)


def create_app(
    settings: Settings | None = None,
    *,
    schedule_store: ScheduleStore | None = None,
    today: Callable[[], date] = date.today,
) -> FastAPI:
    """Build the app. Tests pass ``schedule_store`` to inject synthetic data, and ``today``
    (the exam day, LOCAL date) to test day roll-over.

    Schedule source, in order:
      1. ``schedule_store`` injected by tests;
      2. KIOSK_SCHEDULE_PATH development override (no publication polling);
      3. otherwise the ACTIVE PUBLICATION (data/publish/active.json), loaded now and
         re-checked every KIOSK_PUBLISH_POLL_SECONDS while the server runs.
    The kiosk has no HTTP way to publish. Its only writer is the uploads-folder importer
    (KIOSK_UPLOADS_AUTO_IMPORT, app.publishing.uploads): workbooks staff copy into
    data/uploads/ are imported for today, published, and confirmed by this kiosk.
    """
    settings = settings or get_settings()
    store = schedule_store if schedule_store is not None else ScheduleStore()
    limiter = LookupRateLimiter(
        max_requests=settings.lookup_max_requests,
        window_seconds=settings.lookup_window_seconds,
    )

    watcher: PublicationWatcher | None = None
    uploads: UploadsImporter | None = None
    if schedule_store is None and settings.schedule_path is not None:
        _load_override(settings, store)
    else:
        service = PublishingService(
            settings.data_dir, significant_drop_ratio=settings.significant_drop_ratio
        )
        watcher = PublicationWatcher(
            service,
            store,
            interval=settings.publish_poll_seconds,
            today=today,
        )
        if watcher.sync_once() is SyncResult.NONE and schedule_store is None:
            logger.warning("No schedule has been published yet; lookups will return 503")
        if settings.uploads_auto_import:
            # The ONE owner of data/uploads/ (the staff portal never reads it).
            uploads = UploadsImporter(
                service,
                settle_seconds=settings.import_settle_seconds,
                today=today,
                verifier=watcher.confirm_serving,
            )
            try:
                service.paths.uploads.mkdir(parents=True, exist_ok=True)  # visible at once
            except OSError as exc:
                logger.error("Cannot create the uploads folder (%s)", type(exc).__name__)

    frontend_ok = (settings.frontend_dist / "index.html").is_file()
    status = StatusFile(settings, "kiosk")

    def status_fields() -> dict[str, Any]:
        """Local status file only (no endpoint): ids, flags and times, no student data."""
        return {
            "port": settings.port,
            "bind_host": settings.kiosk_bind_host,
            "lan_enabled": settings.lan_enabled,
            "https_enabled": settings.https_enabled,
            "https_hostname": settings.https_hostname,
            "frontend_dist": str(settings.frontend_dist),
            "frontend_build_found": frontend_ok,
            "schedule_override": settings.schedule_path is not None,
            "schedule_loaded": store.active is not None,
            "serving_version": watcher.loaded_version if watcher else None,
            "last_check_result": watcher.last_result if watcher else None,
            "last_checked_at": watcher.last_checked_at if watcher else None,
            "uploads_importer_enabled": uploads is not None,
            "uploads_importer_running": uploads_thread is not None and uploads_thread.is_alive(),
            "uploads_last_scan_at": uploads.last_scan_at if uploads else None,
            "uploads_last_scan_error": uploads.last_scan_error if uploads else None,
        }

    uploads_thread: threading.Thread | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal uploads_thread
        stop = threading.Event()
        if uploads is not None:
            uploads_thread = threading.Thread(
                target=uploads.run_forever,
                args=(settings.import_poll_seconds, stop),
                name="uploads-folder-import",
                daemon=True,  # never keeps a stopping server alive
            )
            uploads_thread.start()
        tasks = [asyncio.create_task(status.run_forever(status_fields))]
        if watcher is not None and settings.publish_poll_seconds > 0:
            tasks.append(asyncio.create_task(watcher.run_forever()))
        try:
            yield
        finally:
            stop.set()
            if uploads_thread is not None:
                # A scan in progress finishes (it is never cut half-way by us); bounded.
                await asyncio.to_thread(uploads_thread.join, 30)
            for task in tasks:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            status.write("stopped", status_fields())

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.publication_watcher = watcher

    # Order matters: /api is matched before the catch-all static mount.
    app.mount("/api", _create_api(settings, store, limiter), name="api")

    if settings.frontend_dist.is_dir():
        app.mount(
            "/",
            StaticFiles(directory=settings.frontend_dist, html=True),
            name="frontend",
        )
    else:
        logger.warning(
            "Frontend build not found; only /api is served. Run `npm run build` in frontend/."
        )

    # add_middleware wraps the app, so the LAST one added runs FIRST (outermost).
    # Security headers are outermost so even Host-rejection responses carry them.
    # Localhost, plus the configured LAN address only when LAN mode is explicitly on.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.kiosk_allowed_hosts)
    app.add_middleware(
        SecurityHeadersMiddleware,
        relax_csp_for_docs=settings.kiosk_api_docs_enabled,
        hsts=settings.https_enabled,
    )

    return app
