"""Phase 7B step 1: the provider-independent SessionStore and its settings.

Every expiry test uses a controllable clock, so nothing waits in real time.
"""

from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from app.admin.sessions import SessionStore
from tests.conftest import make_settings

MIN = 60
HOUR = 60 * MIN


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0  # arbitrary: monotonic clocks do not start at zero

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def store(clock: FakeClock) -> SessionStore:
    return SessionStore(idle_seconds=30 * MIN, absolute_seconds=8 * HOUR, clock=clock)


# ===================================================================== creation
def test_defaults_are_30_minutes_idle_and_8_hours_absolute() -> None:
    store = SessionStore()
    assert store.idle_seconds == 30 * MIN
    assert store.absolute_seconds == 8 * HOUR


def test_each_session_gets_a_new_high_entropy_id(store: SessionStore) -> None:
    tokens = {store.create("dev-staff")[0] for _ in range(50)}
    assert len(tokens) == 50
    assert all(len(t) >= 43 for t in tokens)  # token_urlsafe(32): 256 bits


def test_only_the_hash_of_the_session_id_is_stored(store: SessionStore) -> None:
    token, _ = store.create("dev-staff")
    keys = list(store._sessions)  # noqa: SLF001 - inspecting storage is the point
    assert keys == [hashlib.sha256(token.encode()).hexdigest()]
    assert token not in keys
    assert all(token not in repr(s) for s in store._sessions.values())  # noqa: SLF001


def test_each_session_has_its_own_csrf_token(store: SessionStore) -> None:
    (_, a), (_, b) = store.create("dev-staff"), store.create("dev-staff")
    assert a.csrf_token != b.csrf_token


def test_unknown_or_missing_ids_are_rejected(store: SessionStore) -> None:
    store.create("dev-staff")
    assert store.touch("not-a-session") is None
    assert store.touch("") is None
    assert store.touch(None) is None


# ===================================================================== idle timeout
def test_session_survives_just_under_the_idle_timeout(
    store: SessionStore, clock: FakeClock
) -> None:
    token, _ = store.create("dev-staff")
    clock.advance(30 * MIN - 1)
    assert store.touch(token) is not None


def test_session_expires_after_30_minutes_of_inactivity(
    store: SessionStore, clock: FakeClock
) -> None:
    token, _ = store.create("dev-staff")
    clock.advance(30 * MIN)
    assert store.touch(token) is None
    assert len(store) == 0  # rejected AND removed


def test_activity_refreshes_the_idle_deadline(store: SessionStore, clock: FakeClock) -> None:
    token, _ = store.create("dev-staff")
    for _ in range(5):  # 5 x 20 minutes = 100 minutes, well past one idle window
        clock.advance(20 * MIN)
        assert store.touch(token) is not None
    clock.advance(30 * MIN)  # then silence
    assert store.touch(token) is None


# ===================================================================== absolute lifetime
def test_session_ends_after_8_hours_even_with_continuous_activity(
    store: SessionStore, clock: FakeClock
) -> None:
    token, first = store.create("dev-staff")
    absolute = first.absolute_expires_at
    while clock.now + 10 * MIN < absolute:
        clock.advance(10 * MIN)
        session = store.touch(token)
        assert session is not None
        assert session.absolute_expires_at == absolute  # activity never extends it
    clock.now = absolute - 1
    assert store.touch(token) is not None
    clock.now = absolute
    assert store.touch(token) is None
    assert len(store) == 0


def test_idle_deadline_never_passes_the_absolute_deadline(
    store: SessionStore, clock: FakeClock
) -> None:
    token, first = store.create("dev-staff")
    while clock.now + 20 * MIN < first.absolute_expires_at - 5 * MIN:  # stay active
        clock.advance(20 * MIN)
        assert store.touch(token) is not None
    clock.now = first.absolute_expires_at - 5 * MIN
    session = store.touch(token)
    assert session is not None
    assert session.idle_expires_at == first.absolute_expires_at  # capped, not now + 30 min


def test_expiry_reports_whole_seconds_remaining(store: SessionStore, clock: FakeClock) -> None:
    token, session = store.create("dev-staff")
    assert store.expiry(session).idle_expires_in_seconds == 30 * MIN
    assert store.expiry(session).expires_in_seconds == 8 * HOUR
    clock.advance(10 * MIN + 0.5)
    refreshed = store.touch(token)
    assert refreshed is not None
    expiry = store.expiry(refreshed)
    assert expiry.idle_timeout_seconds == 30 * MIN
    assert expiry.idle_expires_in_seconds == 30 * MIN  # just refreshed
    assert expiry.expires_in_seconds == 8 * HOUR - 10 * MIN - 1  # floor, never rounds up


# ===================================================================== cleanup / revoke
def test_revoked_session_is_rejected(store: SessionStore) -> None:
    token, _ = store.create("dev-staff")
    store.revoke(token)
    assert store.touch(token) is None
    store.revoke(token)  # idempotent
    store.revoke(None)


def test_expired_sessions_are_purged(store: SessionStore, clock: FakeClock) -> None:
    old, _ = store.create("dev-staff")
    clock.advance(31 * MIN)
    fresh, _ = store.create("dev-admin")  # creating also sweeps expired sessions
    assert len(store) == 1
    assert store.touch(old) is None
    assert store.touch(fresh) is not None
    clock.advance(31 * MIN)
    assert store.purge_expired() == 1
    assert len(store) == 0


@pytest.mark.parametrize(("idle", "absolute"), [(0, HOUR), (MIN, 0), (-1, HOUR), (2 * HOUR, HOUR)])
def test_invalid_lifetimes_are_refused(idle: float, absolute: float) -> None:
    with pytest.raises(ValueError, match="session"):
        SessionStore(idle_seconds=idle, absolute_seconds=absolute)


# ===================================================================== settings
def test_session_settings_have_secure_defaults() -> None:
    settings = make_settings()
    assert settings.staff_idle_seconds == 30 * MIN
    assert settings.staff_max_session_seconds == 8 * HOUR


def test_session_settings_are_configurable_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KIOSK_STAFF_IDLE_MINUTES", "15")
    monkeypatch.setenv("KIOSK_STAFF_MAX_SESSION_HOURS", "4")
    settings = make_settings()
    assert settings.staff_idle_seconds == 15 * MIN
    assert settings.staff_max_session_seconds == 4 * HOUR


@pytest.mark.parametrize(
    "overrides",
    [
        {"staff_idle_minutes": 0},
        {"staff_idle_minutes": 121},
        {"staff_max_session_hours": 0},
        {"staff_max_session_hours": 13},
        {"staff_idle_minutes": 90, "staff_max_session_hours": 1},  # idle > absolute
    ],
)
def test_unsafe_session_settings_are_refused(overrides: dict[str, int]) -> None:
    with pytest.raises(ValidationError):
        make_settings(**overrides)


def test_peek_validates_without_recording_activity(store: SessionStore, clock: FakeClock) -> None:
    token, _ = store.create("dev-staff")
    clock.advance(20 * MIN)
    assert store.peek(token) is not None  # still valid...
    clock.advance(10 * MIN)
    assert store.peek(token) is None  # ...but peeking did not extend it
    assert len(store) == 0  # and the expired record was removed
    assert store.peek(None) is None
