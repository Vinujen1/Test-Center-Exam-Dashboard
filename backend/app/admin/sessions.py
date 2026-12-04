"""Server-side staff sessions, shared by every sign-in provider (development and Entra).

    sign-in  -> SessionStore.create()  -> NEW random id (256 bits) in an HttpOnly cookie;
                                          only sha256(id) is kept, in memory
    request  -> SessionStore.touch(id) -> None if unknown or expired (and the record is
                                          deleted); otherwise the idle deadline moves on
    sign-out -> SessionStore.revoke(id)

Two limits, both checked on the server for EVERY authenticated request:
    idle      ends after `idle_seconds` with no authenticated request     (default 30 min)
    absolute  ends `absolute_seconds` after sign-in, whatever the activity (default 8 h)
Activity moves the idle deadline forward but never past the absolute deadline.

Clock: ``time.monotonic``. Changing the system time cannot extend or end a session, and on
Windows it is GetTickCount64, which keeps counting while the laptop sleeps, so a session
cannot survive an overnight sleep. Clients are told REMAINING seconds, never timestamps,
so client and server clocks never need to agree.

Sessions live in memory: a restart signs everyone out (fails closed).
"""

from __future__ import annotations

import hashlib
import math
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace

DEFAULT_IDLE_SECONDS = 30 * 60
DEFAULT_ABSOLUTE_SECONDS = 8 * 60 * 60


@dataclass(frozen=True)
class SessionExpiry:
    """What the client may know about its session's lifetime (whole seconds remaining)."""

    idle_timeout_seconds: int
    idle_expires_in_seconds: int
    expires_in_seconds: int


@dataclass(frozen=True)
class StaffSession:
    identity: str
    csrf_token: str
    created_at: float
    idle_expires_at: float
    absolute_expires_at: float
    # Set by providers that verify identity elsewhere (Entra: from the validated ID token,
    # read ONCE at sign-in). Empty for the development provider, which looks them up.
    display_name: str = ""
    roles: frozenset[str] = frozenset()

    def expired(self, now: float) -> bool:
        return now >= self.idle_expires_at or now >= self.absolute_expires_at


class SessionStore:
    def __init__(
        self,
        *,
        idle_seconds: float = DEFAULT_IDLE_SECONDS,
        absolute_seconds: float = DEFAULT_ABSOLUTE_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if idle_seconds <= 0 or absolute_seconds <= 0:
            raise ValueError("session lifetimes must be positive")
        if idle_seconds > absolute_seconds:
            raise ValueError("idle timeout cannot exceed the absolute session lifetime")
        self.idle_seconds = idle_seconds
        self.absolute_seconds = absolute_seconds
        self._clock = clock
        self._sessions: dict[str, StaffSession] = {}  # sha256(session id) -> session
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()  # never store the raw id

    def create(
        self, identity: str, *, display_name: str = "", roles: frozenset[str] = frozenset()
    ) -> tuple[str, StaffSession]:
        """A brand-new session. The caller sends `token` to the browser and forgets it."""
        token = secrets.token_urlsafe(32)
        now = self._clock()
        absolute = now + self.absolute_seconds
        session = StaffSession(
            identity=identity,
            csrf_token=secrets.token_urlsafe(32),
            created_at=now,
            idle_expires_at=min(now + self.idle_seconds, absolute),
            absolute_expires_at=absolute,
            display_name=display_name,
            roles=roles,
        )
        with self._lock:
            self._purge_locked(now)  # opportunistic cleanup keeps memory bounded
            self._sessions[self._key(token)] = session
        return token, session

    def peek(self, token: str | None) -> StaffSession | None:
        """Validate `token` WITHOUT recording activity (used before the CSRF check, so a
        refused request never extends the session). Expired sessions are removed."""
        if not token:
            return None
        key = self._key(token)
        now = self._clock()
        with self._lock:
            session = self._sessions.get(key)
            if session is not None and session.expired(now):
                del self._sessions[key]  # rejected AND removed
                return None
            return session

    def touch(self, token: str | None) -> StaffSession | None:
        """Validate `token` for an accepted authenticated request and record the activity."""
        if not token:
            return None
        key = self._key(token)
        now = self._clock()
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if session.expired(now):
                del self._sessions[key]  # rejected AND removed
                return None
            session = replace(
                session,
                idle_expires_at=min(now + self.idle_seconds, session.absolute_expires_at),
            )
            self._sessions[key] = session
        return session

    def revoke(self, token: str | None) -> None:
        if token:
            with self._lock:
                self._sessions.pop(self._key(token), None)

    def purge_expired(self) -> int:
        with self._lock:
            return self._purge_locked(self._clock())

    def _purge_locked(self, now: float) -> int:
        expired = [key for key, s in self._sessions.items() if s.expired(now)]
        for key in expired:
            del self._sessions[key]
        return len(expired)

    def expiry(self, session: StaffSession) -> SessionExpiry:
        now = self._clock()
        return SessionExpiry(
            idle_timeout_seconds=math.floor(self.idle_seconds),
            idle_expires_in_seconds=max(0, math.floor(session.idle_expires_at - now)),
            expires_in_seconds=max(0, math.floor(session.absolute_expires_at - now)),
        )

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)
