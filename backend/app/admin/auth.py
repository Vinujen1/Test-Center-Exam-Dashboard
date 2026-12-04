"""Staff authentication (WHO is calling) and authorisation (MAY they do this).

    request --AuthProvider.authenticate--> Principal (identity + server-assigned roles)
            --require(Permission.X)------> 403 unless one of the roles grants X

Providers (swap without touching any endpoint):
  NoAuthProvider       default. Every staff request is refused: FAIL CLOSED.
  DevSessionProvider   Phase 7A, KIOSK_ENV=development only. Two FIXED test identities;
                       the server, not the browser, decides their roles.
  EntraProvider        KIOSK_ADMIN_AUTH=entra (app.admin.entra, docs/authentication.md).
                       Server-side Microsoft sign-in; the ID token is validated once, its
                       identity and app roles copied into the session, then discarded.

Every provider that signs people in keeps them signed in with the SAME SessionStore
(app.admin.sessions): a new random id per sign-in in an HttpOnly, SameSite=Strict cookie,
30-minute idle and 8-hour absolute limits, and a CSRF token that must accompany every
state-changing request.

Roles map to permissions in app.publishing.auth.ROLE_PERMISSIONS, the same table the
publishing service enforces, so the API and the engine can never disagree.
"""

from __future__ import annotations

import hmac
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request, Response, status

from app.admin.sessions import SessionExpiry, SessionStore, StaffSession
from app.publishing.auth import Actor, Permission

SESSION_COOKIE = "staff_session"
CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

NOT_CONFIGURED = "Staff sign-in is not configured on this server. Please contact IT."
SIGN_IN_REQUIRED = "Please sign in to continue."
SESSION_ENDED = "Your session has ended. Please sign in again."
CSRF_FAILED = "Your session could not be verified. Please reload the page and try again."
FORBIDDEN = "Your role does not allow this action."


@dataclass(frozen=True)
class Principal:
    identity: str
    display_name: str
    roles: frozenset[str]
    kind: str  # "dev-session" | "entra"
    csrf_token: str | None  # None for bearer-token clients (no cookie => no CSRF risk)
    expiry: SessionExpiry | None = None  # remaining lifetime, for cookie sessions
    actor_name: str | None = None  # name in the audit log (default: identity)

    def actor(self) -> Actor:
        return Actor(kind=self.kind, name=self.actor_name or self.identity, roles=self.roles)

    def permissions(self) -> list[str]:
        actor = self.actor()
        return [p.value for p in Permission if actor.can(p)]


class AuthProvider(Protocol):
    """`authenticate` only CHECKS the caller (it must not extend anything);
    `record_activity` is called once the request has passed every check (including
    CSRF) and may refresh the session. Both return None when the caller is not signed in."""

    mode: str

    def authenticate(self, request: Request) -> Principal | None: ...

    def record_activity(self, request: Request) -> Principal | None: ...


class NoAuthProvider:
    """Default: nobody is authenticated, ever."""

    mode = "none"

    def authenticate(self, request: Request) -> Principal | None:
        return None

    def record_activity(self, request: Request) -> Principal | None:
        return None


# Fixed development identities. The browser may only say WHICH test identity to use;
# the roles below are decided here, on the server.
DEV_IDENTITIES: dict[str, tuple[str, frozenset[str]]] = {
    "dev-staff": ("Test Staff (development)", frozenset({"ExamSchedule.Staff"})),
    "dev-admin": ("Test Admin (development)", frozenset({"ExamSchedule.Admin"})),
}


class DevSessionProvider:
    """Development-only sign-in. Sessions live in memory and end on restart."""

    mode = "development"

    def __init__(self, store: SessionStore | None = None) -> None:
        # `is not None`, not `or`: an EMPTY store is falsy (it has __len__).
        self.sessions = store if store is not None else SessionStore()

    def sign_in(self, identity: str, *, previous_token: str | None = None) -> tuple[str, Principal]:
        """Always a NEW session id; any session the browser already had is ended first,
        so an id planted before sign-in (session fixation) is never promoted."""
        if identity not in DEV_IDENTITIES:
            raise KeyError(identity)
        self.sessions.revoke(previous_token)
        token, session = self.sessions.create(identity)
        return token, self._principal(session)

    def sign_out(self, token: str | None) -> None:
        self.sessions.revoke(token)

    def authenticate(self, request: Request) -> Principal | None:
        session = self.sessions.peek(request.cookies.get(SESSION_COOKIE))
        return None if session is None else self._principal(session)

    def record_activity(self, request: Request) -> Principal | None:
        session = self.sessions.touch(request.cookies.get(SESSION_COOKIE))
        return None if session is None else self._principal(session)

    def _principal(self, session: StaffSession) -> Principal:
        name, roles = DEV_IDENTITIES[session.identity]
        return Principal(
            session.identity,
            name,
            roles,
            "dev-session",
            session.csrf_token,
            self.sessions.expiry(session),
        )


# ------------------------------------------------------------------ FastAPI dependencies
def get_provider(request: Request) -> AuthProvider:
    provider: AuthProvider = request.app.state.auth_provider
    return provider


def clear_session_cookie_header() -> str:
    """The Set-Cookie value that deletes the session cookie (same attributes it was set
    with, so the browser matches and removes it)."""
    response = Response()
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    return response.headers["set-cookie"]


def _not_signed_in(request: Request) -> HTTPException:
    """401. If the browser sent a session cookie that is expired or unknown, tell it to
    delete the cookie, and say the session ENDED (vs. never signed in)."""
    if SESSION_COOKIE in request.cookies:
        return HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            SESSION_ENDED,
            headers={"Set-Cookie": clear_session_cookie_header()},
        )
    return HTTPException(status.HTTP_401_UNAUTHORIZED, SIGN_IN_REQUIRED)


def current_principal(
    request: Request, provider: Annotated[AuthProvider, Depends(get_provider)]
) -> Principal:
    """Order matters: check the session, then CSRF, and only THEN record activity, so a
    request that fails CSRF (e.g. a forged one) never extends the idle deadline."""
    if provider.mode == "none":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_CONFIGURED)
    principal = provider.authenticate(request)
    if principal is None:
        raise _not_signed_in(request)
    if request.method not in SAFE_METHODS and principal.csrf_token is not None:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, principal.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, CSRF_FAILED)
    refreshed = provider.record_activity(request)
    if refreshed is None:  # expired in the instant between the two calls
        raise _not_signed_in(request)
    return refreshed


def require(permission: Permission) -> Callable[..., Principal]:
    """Dependency factory: the endpoint runs only if the caller's roles grant it."""

    def dependency(
        request: Request, principal: Annotated[Principal, Depends(current_principal)]
    ) -> Principal:
        if not principal.actor().can(permission):
            # Record the refusal (who, what) - never any student data.
            request.app.state.publishing.record_event(
                "access_denied", principal.actor(), permission=permission.value
            )
            raise HTTPException(status.HTTP_403_FORBIDDEN, FORBIDDEN)
        return principal

    return dependency
