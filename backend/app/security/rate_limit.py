"""In-memory rate limiting for the student lookup (final, 2026-11-23).

ONE rule: at most ``max_requests`` lookups per rolling ``window_seconds``
(default 30 per 60 s) for the whole kiosk.

Why only one rule:
  * Every request comes from the kiosk's own browser (127.0.0.1), so students cannot
    be told apart. Any extra "failed lookups" lockout would punish the NEXT student for
    the previous person's typos. Students must be able to correct a number and retry
    immediately.
  * 30 per minute comfortably exceeds a real queue (a student needs ~10-20 s at the
    keypad) while still capping automated enumeration at one request every two seconds
    on a supervised, single-device kiosk. Refusals are logged (without any student
    data) so staff can notice unusual activity.

Every ADMITTED request counts, whether it found a student, found nothing, or was
invalid. Refused requests are not recorded, so hammering the API while limited never
extends the wait: the limit always clears as soon as the oldest request is 60 s old.
There is no lockout state at all.

Timestamps come from time.monotonic(), which never jumps when the Windows clock is
changed or synced.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from collections.abc import Callable


class RateLimitExceededError(Exception):
    def __init__(self, retry_after: float) -> None:
        # Retry-After must be a whole number of seconds and at least 1.
        self.retry_after_seconds = max(1, math.ceil(retry_after))
        super().__init__(f"rate limit exceeded; retry after {self.retry_after_seconds}s")


class LookupRateLimiter:
    def __init__(
        self,
        *,
        max_requests: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = max_requests
        self._window = window_seconds
        self._clock = clock
        self._events: deque[float] = deque()  # admission times, oldest first
        # FastAPI may run handlers on several threads; the deque is shared state.
        self._lock = threading.Lock()

    def acquire(self) -> None:
        """Admit one lookup request, or raise RateLimitExceededError with a delay."""
        with self._lock:
            now = self._clock()
            while self._events and now - self._events[0] >= self._window:
                self._events.popleft()  # older than the window: no longer counts
            if len(self._events) >= self._limit:
                raise RateLimitExceededError(self._events[0] + self._window - now)
            self._events.append(now)  # refused requests are NOT recorded
