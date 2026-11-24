"""Request-level guards for the STAFF app (raw ASGI middleware).

BodySizeLimitMiddleware
    Refuses oversized request bodies with 413 BEFORE the application reads them:
    first by Content-Length, then by counting bytes as they stream in (a client can
    lie about, or omit, Content-Length). Uploads get the workbook limit; every other
    request gets a small limit.

OriginCheckMiddleware
    Defence in depth against cross-site requests: a state-changing request whose
    Origin header names another site, or that the browser marks Sec-Fetch-Site:
    cross-site, is refused with 403. (The CSRF token and SameSite=Strict cookie are
    the primary defences.)
"""

from __future__ import annotations

import json
from collections.abc import Iterable

from starlette.types import ASGIApp, Message, Receive, Scope, Send

TOO_LARGE = "This file is larger than the allowed limit."
CROSS_SITE = "This request was refused because it did not come from the staff portal."
_UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})


async def _send_json(send: Send, status_code: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                (b"cache-control", b"no-store"),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


class _BodyTooLargeError(Exception):
    pass


class BodySizeLimitMiddleware:
    def __init__(
        self, app: ASGIApp, *, default_limit: int, route_limits: dict[tuple[str, str], int]
    ) -> None:
        self.app = app
        self.default_limit = default_limit
        self.route_limits = route_limits

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self.route_limits.get((scope["method"], scope["path"]), self.default_limit)
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None and (not declared.isdigit() or int(declared) > limit):
            await _send_json(send, 413, TOO_LARGE)
            return

        received = 0
        started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise _BodyTooLargeError
            return message

        async def tracking_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLargeError:
            if not started:
                await _send_json(send, 413, TOO_LARGE)


class OriginCheckMiddleware:
    def __init__(self, app: ASGIApp, *, allowed_origins: Iterable[str]) -> None:
        self.app = app
        self.allowed = frozenset(o.encode() for o in allowed_origins)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] in _UNSAFE:
            headers = dict(scope.get("headers") or [])
            origin = headers.get(b"origin")
            cross_site = headers.get(b"sec-fetch-site") == b"cross-site"
            if (origin is not None and origin not in self.allowed) or cross_site:
                await _send_json(send, 403, CROSS_SITE)
                return
        await self.app(scope, receive, send)
