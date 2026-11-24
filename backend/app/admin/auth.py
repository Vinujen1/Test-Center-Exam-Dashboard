"""Staff authentication (WHO is calling) and authorisation (MAY they do this).

    request --AuthProvider.authenticate--> Principal (identity + server-assigned roles)
            --require(Permission.X)------> 403 unless one of the roles grants X

Providers (swap without touching any endpoint):
  NoAuthProvider       default. Every staff request is refused: FAIL CLOSED.
  DevSessionProvider   Phase 7A, KIOSK_ENV=development only. Two FIXED test identities;
                       the server, not the browser, decides their roles. A random session
                       id goes in an HttpOnly, SameSite=Strict cookie; a separate CSRF token
                       must accompany every state-changing request.
  EntraProvider        Phase 7B. Validates a Microsoft Entra access token (signature,
                       issuer, audience, expiry) and reads the app roles from the token.

Roles map to permissions in app.publishing.auth.ROLE_PERMISSIONS, the same table the
publishing service enforces, so the API and the engine can never disagree.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request, status

from app.publishing.auth import Actor, Permission

SESSION_COOKIE = "staff_session"
CSRF_HEADER = "X-CSRF-Token"
SESSION_TTL_SECONDS = 8 * 60 * 60  # one working day
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

NOT_CONFIGURED = "Staff sign-in is not configured on this server. Please contact IT."
SIGN_IN_REQUIRED = "Please sign in to continue."
CSRF_FAILED = "Your session could not be verified. Please reload the page and try again."
FORBIDDEN = "Your role does not allow this action."


@dataclass(frozen=True)
class Principal:
    identity: str
    display_name: str
    roles: frozenset[str]
    kind: str  # "dev-session" now; "entra" in Phase 7B
    csrf_token: str | None  # None for bearer-token clients (no cookie => no CSRF risk)

    def actor(self) -> Actor:
        return Actor(kind=self.kind, name=self.identity, roles=self.roles)

    def permissions(self) -> list[str]:
        actor = self.actor()
        return [p.value for p in Permission if actor.can(p)]


class AuthProvider(Protocol):
    mode: str

    def authenticate(self, request: Request) -> Principal | None: ...


class NoAuthProvider:
    """Default: nobody is authenticated, ever."""

    mode = "none"

    def authenticate(self, request: Request) -> Principal | None:
        return None


# Fixed development identities. The browser may only say WHICH test identity to use;
# the roles below are decided here, on the server.
DEV_IDENTITIES: dict[str, tuple[str, frozenset[str]]] = {
    "dev-staff": ("Test Staff (development)", frozenset({"ExamSchedule.Staff"})),
    "dev-admin": ("Test Admin (development)", frozenset({"ExamSchedule.Admin"})),
}


@dataclass(frozen=True)
class _Session:
    identity: str
    csrf_token: str
    expires_at: float


class DevSessionProvider:
    """Development-only sign-in. Sessions live in memory and end on restart."""

    mode = "development"

    def __init__(
        self, *, ttl: float = SESSION_TTL_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._ttl = ttl
        self._clock = clock
        self._sessions: dict[str, _Session] = {}  # sha256(session id) -> session
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()  # never store the raw id

    def sign_in(self, identity: str) -> tuple[str, Principal]:
        if identity not in DEV_IDENTITIES:
            raise KeyError(identity)
        token = secrets.token_urlsafe(32)
        session = _Session(identity, secrets.token_urlsafe(32), self._clock() + self._ttl)
        with self._lock:
            self._sessions[self._key(token)] = session
        return token, self._principal(session)

    def sign_out(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._sessions.pop(self._key(token), None)

    def authenticate(self, request: Request) -> Principal | None:
        token = request.cookies.get(SESSION_COOKIE)
        if not token:
            return None
        key = self._key(token)
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if self._clock() >= session.expires_at:
                del self._sessions[key]
                return None
        return self._principal(session)

    @staticmethod
    def _principal(session: _Session) -> Principal:
        name, roles = DEV_IDENTITIES[session.identity]
        return Principal(session.identity, name, roles, "dev-session", session.csrf_token)


# ------------------------------------------------------------------ FastAPI dependencies
def get_provider(request: Request) -> AuthProvider:
    provider: AuthProvider = request.app.state.auth_provider
    return provider


def current_principal(
    request: Request, provider: Annotated[AuthProvider, Depends(get_provider)]
) -> Principal:
    if provider.mode == "none":
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, NOT_CONFIGURED)
    principal = provider.authenticate(request)
    if principal is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, SIGN_IN_REQUIRED)
    if request.method not in SAFE_METHODS and principal.csrf_token is not None:
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent, principal.csrf_token):
            raise HTTPException(status.HTTP_403_FORBIDDEN, CSRF_FAILED)
    return principal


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
