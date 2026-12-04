"""HTTP security headers added to every response the kiosk server sends."""

from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response
from starlette.types import ASGIApp

# The page may only load code, styles, images and data from its own origin.
# 'unsafe-inline' for scripts is required by Next.js static export, which inlines
# small bootstrap scripts; it is acceptable here because the app renders no
# user-supplied HTML. Revisit with hashes/nonces in Phase 8.
CONTENT_SECURITY_POLICY = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self' 'unsafe-inline'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
    ]
)

BASE_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
}

# Secure LAN mode only (the server itself speaks HTTPS): browsers then refuse a plain-HTTP
# version of the approved hostname for a year. Not includeSubDomains, not preload.
HSTS = "max-age=31536000"

# Swagger UI loads assets from a CDN, so its CSP is relaxed in development only.
_DEV_DOCS_PATHS = ("/api/docs", "/api/openapi.json")


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    def __init__(
        self, app: ASGIApp, *, relax_csp_for_docs: bool = False, hsts: bool = False
    ) -> None:
        super().__init__(app)
        self._relax_csp_for_docs = relax_csp_for_docs
        self._hsts = hsts

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        path = request.url.path

        for name, value in BASE_HEADERS.items():
            response.headers.setdefault(name, value)

        if not (self._relax_csp_for_docs and path.startswith(_DEV_DOCS_PATHS)):
            response.headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)

        if self._hsts:
            response.headers["Strict-Transport-Security"] = HSTS

        # API responses may carry student data in later phases: never cache them
        # in the browser, on disk, or in any intermediary.
        if path == "/api" or path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"

        return response
