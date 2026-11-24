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
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.api import health, lookup
from app.config import ALLOWED_HOST_HEADERS, Settings, get_settings
from app.publishing.service import PublishingService
from app.publishing.watcher import PublicationWatcher, SyncResult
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
    dev = settings.is_development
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


def create_app(
    settings: Settings | None = None, *, schedule_store: ScheduleStore | None = None
) -> FastAPI:
    """Build the app. Tests pass ``schedule_store`` to inject synthetic data.

    Schedule source, in order:
      1. ``schedule_store`` injected by tests;
      2. KIOSK_SCHEDULE_PATH development override (no publication polling);
      3. otherwise the ACTIVE PUBLICATION (data/publish/active.json), loaded now and
         re-checked every KIOSK_PUBLISH_POLL_SECONDS while the server runs.
    The kiosk only READS the publish folder; it has no way to publish.
    """
    settings = settings or get_settings()
    store = schedule_store if schedule_store is not None else ScheduleStore()
    limiter = LookupRateLimiter(
        max_requests=settings.lookup_max_requests,
        window_seconds=settings.lookup_window_seconds,
    )

    watcher: PublicationWatcher | None = None
    if schedule_store is None and settings.schedule_path is not None:
        _load_override(settings, store)
    else:
        watcher = PublicationWatcher(
            PublishingService(settings.data_dir), store, interval=settings.publish_poll_seconds
        )
        if watcher.sync_once() is SyncResult.NONE and schedule_store is None:
            logger.warning("No schedule has been published yet; lookups will return 503")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = None
        if watcher is not None and settings.publish_poll_seconds > 0:
            task = asyncio.create_task(watcher.run_forever())
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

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
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(ALLOWED_HOST_HEADERS))
    app.add_middleware(SecurityHeadersMiddleware, relax_csp_for_docs=settings.is_development)

    return app
