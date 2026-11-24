"""LookupRateLimiter with a fake clock: deterministic, no sleeping."""

from __future__ import annotations

import pytest

from app.security.rate_limit import LookupRateLimiter, RateLimitExceededError


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _limiter(clock: FakeClock, max_requests: int = 30) -> LookupRateLimiter:
    return LookupRateLimiter(max_requests=max_requests, window_seconds=60, clock=clock)


def _retry_after(limiter: LookupRateLimiter) -> int:
    with pytest.raises(RateLimitExceededError) as excinfo:
        limiter.acquire()
    return excinfo.value.retry_after_seconds


def test_thirty_lookups_allowed_and_the_31st_refused() -> None:
    clock = FakeClock()
    limiter = _limiter(clock)
    for _ in range(30):
        limiter.acquire()
    assert _retry_after(limiter) == 60


def test_window_rolls_rather_than_resetting_in_blocks() -> None:
    clock = FakeClock()
    limiter = _limiter(clock)
    for _ in range(10):
        limiter.acquire()  # t=1000
    clock.now += 30
    for _ in range(20):
        limiter.acquire()  # t=1030
    clock.now += 29  # t=1059: all 30 still inside the window
    assert _retry_after(limiter) == 1
    clock.now += 1  # t=1060: the first 10 have aged out
    for _ in range(10):
        limiter.acquire()
    assert _retry_after(limiter) == 30  # next slot frees when the t=1030 batch expires


def test_recovers_fully_after_the_window_expires() -> None:
    clock = FakeClock()
    limiter = _limiter(clock)
    for _ in range(30):
        limiter.acquire()
    clock.now += 60
    for _ in range(30):
        limiter.acquire()


def test_refused_requests_never_extend_the_wait() -> None:
    clock = FakeClock()
    limiter = _limiter(clock, max_requests=3)
    for _ in range(3):
        limiter.acquire()
    for _ in range(100):  # hammering while limited is not recorded
        with pytest.raises(RateLimitExceededError):
            limiter.acquire()
    clock.now += 60
    limiter.acquire()  # no lockout: available exactly when the window rolls


def test_retry_after_is_rounded_up_and_at_least_one_second() -> None:
    clock = FakeClock()
    limiter = _limiter(clock, max_requests=1)
    limiter.acquire()
    clock.now += 59.5
    assert _retry_after(limiter) == 1  # 0.5 s left -> "1", never "0"
    assert RateLimitExceededError(-5).retry_after_seconds == 1


def test_no_failure_state_exists() -> None:
    """The limiter has no notion of failed lookups: nothing to lock a student out with."""
    limiter = _limiter(FakeClock())
    assert not hasattr(limiter, "record_not_found")
    assert not hasattr(limiter, "record_found")
