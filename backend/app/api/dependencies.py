"""FastAPI dependencies: how a route gets the objects it needs.

A route declares a parameter like ``store: Annotated[ScheduleStore, Depends(get_schedule_store)]``.
For every request FastAPI calls ``get_schedule_store(request)`` and passes the
result in. The route never imports a global or builds its own store, so:

  * tests hand the app a store loaded with synthetic data (``create_app(..., schedule_store=)``)
  * the same route code later works with a store fed by SharePoint sync (Phase 7C)

The objects themselves are created once in ``create_app`` and kept on the API
application's ``state``; these functions only fetch them.
"""

from __future__ import annotations

import logging

from fastapi import HTTPException, Request, status

from app.schedule.store import ScheduleStore
from app.security.rate_limit import LookupRateLimiter, RateLimitExceededError

logger = logging.getLogger(__name__)

RATE_LIMITED_TEXT = "Too many lookups. Please wait a moment or see Test Centre staff."


def get_schedule_store(request: Request) -> ScheduleStore:
    store = request.app.state.schedule_store
    if not isinstance(store, ScheduleStore):  # a wiring bug, never user input
        raise RuntimeError("schedule store is not configured")
    return store


def get_lookup_limiter(request: Request) -> LookupRateLimiter:
    limiter = request.app.state.lookup_limiter
    if not isinstance(limiter, LookupRateLimiter):
        raise RuntimeError("lookup rate limiter is not configured")
    return limiter


def enforce_lookup_rate_limit(request: Request) -> LookupRateLimiter:
    """Count this request against the limit BEFORE any lookup work happens.

    FastAPI resolves dependencies before it validates the request body, so
    malformed-but-JSON requests are counted too: a script cannot probe for free.
    """
    limiter = get_lookup_limiter(request)
    try:
        limiter.acquire()
    except RateLimitExceededError as exc:
        # No student data: only the fact of the refusal and the wait.
        logger.warning("Lookup rate limit reached; retry after %ss", exc.retry_after_seconds)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=RATE_LIMITED_TEXT,
            headers={"Retry-After": str(exc.retry_after_seconds)},
        ) from exc
    return limiter
