from __future__ import annotations

import pytest
from pydantic import ValidationError

from tests.conftest import make_settings


def test_defaults_are_secure() -> None:
    settings = make_settings()

    assert settings.env == "production"
    assert settings.host == "127.0.0.1"
    assert settings.is_development is False


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1"])
def test_loopback_hosts_are_allowed(host: str) -> None:
    assert make_settings(host=host).host == host


REJECTED_HOSTS = ["0.0.0.0", "192.168.1.10", "10.0.0.5", "localhost", "example.com"]  # noqa: S104


@pytest.mark.parametrize("host", REJECTED_HOSTS)
def test_non_loopback_or_non_ip_hosts_are_rejected(host: str) -> None:
    with pytest.raises(ValidationError, match="loopback"):
        make_settings(host=host)


@pytest.mark.parametrize("port", [0, 80, 443, 70000])
def test_privileged_or_invalid_ports_are_rejected(port: int) -> None:
    with pytest.raises(ValidationError):
        make_settings(port=port)


def test_unknown_env_value_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_settings(env="staging")


def test_rate_limit_defaults() -> None:
    settings = make_settings()
    assert (settings.lookup_max_requests, settings.lookup_window_seconds) == (30, 60)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("lookup_max_requests", 0),
        ("lookup_max_requests", 601),
        ("lookup_window_seconds", 0),
        ("lookup_window_seconds", 301),  # a window can never become a long lockout
    ],
)
def test_rate_limit_bounds_are_enforced(field: str, value: int) -> None:
    with pytest.raises(ValidationError):
        make_settings(**{field: value})


def test_rate_limits_read_from_kiosk_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KIOSK_LOOKUP_MAX_REQUESTS", "45")
    monkeypatch.setenv("KIOSK_LOOKUP_WINDOW_SECONDS", "90")
    settings = make_settings()
    assert (settings.lookup_max_requests, settings.lookup_window_seconds) == (45, 90)


def test_removed_cooldown_settings_have_no_effect(monkeypatch: pytest.MonkeyPatch) -> None:
    """Old KIOSK_LOOKUP_COOLDOWN_* variables left in a .env must not break startup."""
    monkeypatch.setenv("KIOSK_LOOKUP_COOLDOWN_BASE_SECONDS", "10")
    monkeypatch.setenv("KIOSK_LOOKUP_FAILURE_THRESHOLD", "5")
    settings = make_settings()
    assert not hasattr(settings, "lookup_cooldown_base_seconds")


def test_settings_are_immutable() -> None:
    settings = make_settings()
    with pytest.raises(ValidationError):
        settings.host = "0.0.0.0"  # type: ignore[misc]  # noqa: S104
