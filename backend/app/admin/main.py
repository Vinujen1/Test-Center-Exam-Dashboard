"""Staff portal application factory (Phase 7A). A SEPARATE app and process from the kiosk.

    python -m app.admin        ->  http://127.0.0.1:8100   (KIOSK_ADMIN_PORT)
        /api/...  staff API (permission-checked)
        /...      static staff portal build (staff-portal/out)

The student kiosk (app.main) imports nothing from here and has no staff routes.
Development arrangement: both apps use the same local data/ folder. In production the
staff backend runs on a university-approved server and the kiosk pulls (Phase 7C).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app import __version__
from app.admin import routes
from app.admin.auth import AuthProvider, DevSessionProvider, NoAuthProvider
from app.admin.entra import build_entra_provider
from app.admin.sessions import SessionStore
from app.api import health
from app.config import ALLOWED_HOST_HEADERS, Settings, get_settings
from app.publishing.backend import PublicationBackend
from app.publishing.errors import (
    IntegrityError,
    InvalidIdError,
    InvalidReasonError,
    MetadataError,
    NotAuthorizedError,
    NotFoundError,
    PublicationBusyError,
    PublishingError,
    SourceRejectedError,
    StateError,
)
from app.publishing.importer import FolderImporter
from app.publishing.service import PublishingService
from app.runtime import StatusFile
from app.schedule import parser as parser_limits
from app.security.headers import SecurityHeadersMiddleware
from app.security.request_guards import BodySizeLimitMiddleware, OriginCheckMiddleware

logger = logging.getLogger(__name__)

SMALL_BODY_LIMIT = 16 * 1024
GENERIC_ERROR = "Something went wrong. Nothing was changed. Please try again or contact IT."


def _publishing_error(exc: PublishingError) -> tuple[int, str]:
    """Translate engine errors into staff-friendly messages (no paths, no traces)."""
    text = str(exc)
    if isinstance(exc, NotFoundError | InvalidIdError):
        return 404, "That item could not be found."
    if isinstance(exc, NotAuthorizedError):
        return 403, "Your role does not allow this action."
    if isinstance(exc, PublicationBusyError):
        return 409, "Another publication is in progress. Please try again in a moment."
    if isinstance(exc, IntegrityError):
        return 409, "A stored schedule failed its integrity check. Nothing was changed."
    if isinstance(exc, StateError):
        # "draft is published; ..." (publish) or "draft was already published" (validate)
        if "already published" in text or text.startswith("draft is published"):
            return 409, "This draft has already been published."
        if "already active" in text:
            return 409, "That version is already the active schedule."
        if "only validated" in text:
            return 409, "Only drafts that passed validation can be published."
        if "acknowledgement required" in text:
            return 409, (
                "This schedule is missing many students who are in the active schedule. "
                "Check it, then tick the confirmation box to publish it anyway."
            )
        return 409, "This action is not possible right now. Nothing was changed."
    if isinstance(exc, SourceRejectedError):
        code = text.split(":", 1)[0]
        from app.admin.schemas import rejection_out

        return 422, rejection_out(code, "").message
    if isinstance(exc, InvalidReasonError):
        return 422, f"Reason not accepted: {text}."
    if isinstance(exc, MetadataError):
        return 500, "A schedule record is damaged. Nothing was changed. Please contact IT."
    return 500, GENERIC_ERROR


def _warn_auto_publishing(settings: Settings) -> None:
    logger.warning(
        "AUTOMATIC PUBLISHING is ON: workbooks copied into data/incoming/YYYY-MM-DD/ go "
        "live without an Admin. Anyone who can write to that folder can change what "
        "students see; it must be restricted to authorised staff (docs/publishing.md)."
    )
    if settings.data_dir_in_project:
        logger.warning(
            "The data folder is inside the project (development layout); real schedules "
            "must use a protected folder outside it."
        )


class RedactQueryStrings(logging.Filter):
    """Access-log lines keep the path but never the query string: the sign-in callback's
    URL carries Microsoft's one-time authorization code (docs/authentication.md R8)."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str):
            path = args[2]
            if "?" in path:
                record.args = (*args[:2], path.split("?", 1)[0] + "?[redacted]", *args[3:])
        return True


def install_access_log_redaction() -> None:
    access = logging.getLogger("uvicorn.access")
    if not any(isinstance(f, RedactQueryStrings) for f in access.filters):
        access.addFilter(RedactQueryStrings())


def _choose_provider(settings: Settings) -> AuthProvider:
    sessions = SessionStore(
        idle_seconds=settings.staff_idle_seconds,
        absolute_seconds=settings.staff_max_session_seconds,
    )
    if settings.admin_auth == "entra":
        # Fails closed: raises (the portal does not start) if anything is unusable.
        provider = build_entra_provider(settings, sessions)
        logger.info("Staff portal: Microsoft Entra ID sign-in (tenant-restricted)")
        return provider
    if settings.admin_auth == "development" and settings.is_development:
        logger.warning(
            "Staff portal: DEVELOPMENT sign-in enabled (test identities, synthetic data only)"
        )
        return DevSessionProvider(sessions)
    logger.warning("Staff portal: no sign-in provider configured; all staff requests refused")
    return NoAuthProvider()


def _create_api(settings: Settings, backend: PublicationBackend, provider: AuthProvider) -> FastAPI:
    dev = settings.is_development
    api = FastAPI(
        title="Exam Kiosk STAFF API",
        version=__version__,
        docs_url="/docs" if dev else None,
        redoc_url=None,
        openapi_url="/openapi.json" if dev else None,
    )
    api.state.publishing = backend
    api.state.auth_provider = provider

    @api.exception_handler(PublishingError)
    async def _on_publishing_error(_: Request, exc: PublishingError) -> JSONResponse:
        code, message = _publishing_error(exc)
        logger.warning("Staff request failed: %s", type(exc).__name__)
        return JSONResponse(status_code=code, content={"detail": message})

    @api.exception_handler(RequestValidationError)
    async def _on_invalid(_: Request, __: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": "The request was not valid."})

    @api.exception_handler(Exception)
    async def _on_unexpected(_: Request, exc: Exception) -> JSONResponse:
        logger.error("Unexpected staff API error: %s", type(exc).__name__)
        return JSONResponse(status_code=500, content={"detail": GENERIC_ERROR})

    api.include_router(health.router)
    api.include_router(routes.router)
    return api


def create_admin_app(
    settings: Settings | None = None,
    *,
    publishing: PublicationBackend | None = None,
    auth_provider: AuthProvider | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    backend = publishing or PublishingService(
        settings.data_dir, significant_drop_ratio=settings.significant_drop_ratio
    )
    provider = auth_provider or _choose_provider(settings)
    install_access_log_redaction()

    # Incoming-folder watcher: the existing FolderImporter (drafts only, never publishes),
    # on a background thread for as long as the staff app runs. Its file lock keeps it
    # from clashing with a separately started `python -m app.publishing watch`.
    importer: FolderImporter | None = None
    if settings.staff_folder_import and isinstance(backend, PublishingService):
        importer = FolderImporter(
            backend,
            settle_seconds=settings.import_settle_seconds,
            auto_dated=settings.auto_import_dated_folders,
        )
        if settings.auto_import_dated_folders:
            _warn_auto_publishing(settings)

    status = StatusFile(settings, "staff")
    portal_ok = (settings.staff_portal_dist / "index.html").is_file()

    def status_fields() -> dict[str, Any]:
        """Local status file only: flags and times, no student data, no session data."""
        return {
            "port": settings.admin_port,
            "auth_mode": settings.admin_auth,
            "portal_build_found": portal_ok,
            "importer_enabled": importer is not None,
            "auto_publish_dated_folders": settings.auto_import_dated_folders,
            "importer_running": thread is not None and thread.is_alive(),
            "importer_last_scan_at": importer.last_scan_at if importer else None,
            "importer_last_scan_error": importer.last_scan_error if importer else None,
        }

    thread: threading.Thread | None = None

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        nonlocal thread
        stop = threading.Event()
        if importer is not None:
            thread = threading.Thread(
                target=importer.run_forever,
                args=(settings.import_poll_seconds, stop),
                name="incoming-folder-import",
                daemon=True,  # never keeps a stopping server alive
            )
            thread.start()
            logger.info("Staff portal: watching the incoming folder (drafts only)")
        status_task = asyncio.create_task(status.run_forever(status_fields))
        try:
            yield
        finally:
            status_task.cancel()
            with suppress(asyncio.CancelledError):
                await status_task
            stop.set()
            if thread is not None:
                thread.join(timeout=10)
            status.write("stopped", status_fields())

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.settings = settings
    app.state.folder_importer = importer
    app.mount("/api", _create_api(settings, backend, provider), name="api")
    if settings.staff_portal_dist.is_dir():
        app.mount("/", StaticFiles(directory=settings.staff_portal_dist, html=True), name="portal")
    else:
        logger.warning("Staff portal build not found; run `npm run build` in staff-portal/.")

    origins = [f"http://127.0.0.1:{settings.admin_port}", f"http://localhost:{settings.admin_port}"]
    if settings.is_development:  # `next dev` for the portal proxies from port 3100
        origins += ["http://127.0.0.1:3100", "http://localhost:3100"]

    # Last added = outermost. Order (outer -> inner): headers, host, origin, body limit.
    app.add_middleware(
        BodySizeLimitMiddleware,
        default_limit=SMALL_BODY_LIMIT,
        route_limits={("POST", routes.UPLOAD_PATH): parser_limits.MAX_FILE_BYTES},
    )
    app.add_middleware(OriginCheckMiddleware, allowed_origins=origins)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(ALLOWED_HOST_HEADERS))
    app.add_middleware(SecurityHeadersMiddleware, relax_csp_for_docs=settings.is_development)
    return app
