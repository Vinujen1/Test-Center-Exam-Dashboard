"""Application settings.

Values come from environment variables prefixed with ``KIOSK_`` (or ``backend/.env``).
Defaults are secure: production mode (API docs disabled) and loopback-only binding.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from ipaddress import ip_address
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

# Host headers the server will answer. Anything else (e.g. a DNS-rebinding
# attacker's domain pointing at 127.0.0.1) is rejected with HTTP 400.
ALLOWED_HOST_HEADERS: tuple[str, ...] = ("127.0.0.1", "localhost")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="KIOSK_",
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    env: Literal["development", "production"] = "production"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1024, le=65535)
    frontend_dist: Path = PROJECT_ROOT / "frontend" / "out"

    # Phase 7A: the STAFF portal is a separate app/process (python -m app.admin) on its
    # own loopback port, serving its own static build. It is never mounted in the kiosk.
    admin_port: int = Field(default=8100, ge=1024, le=65535)
    staff_portal_dist: Path = PROJECT_ROOT / "staff-portal" / "out"
    # How staff sign in. "none" (default) = every staff request is refused (fail closed).
    # "development" = fixed test identities, ONLY allowed with KIOSK_ENV=development.
    # Phase 7B adds "entra".
    admin_auth: Literal["none", "development"] = "none"

    @model_validator(mode="after")
    def _development_auth_only_in_development(self) -> Settings:
        if self.admin_auth == "development" and self.env != "development":
            raise ValueError("KIOSK_ADMIN_AUTH=development is refused unless KIOSK_ENV=development")
        return self

    # Phase 6: all schedule storage lives under this project-local folder (git-ignored):
    #   incoming/  staff drop candidate .xlsx files here
    #   publish/   drafts, immutable versions, active.json pointer, audit log
    data_dir: Path = PROJECT_ROOT / "data"
    # How often the running kiosk checks active.json for a newly published schedule.
    # 0 disables polling (the active publication is then loaded at startup only).
    publish_poll_seconds: int = Field(default=5, ge=0, le=300)

    # DEVELOPMENT OVERRIDE (Phase 3): load this exact file at startup instead of the
    # active publication. When set, publication polling is disabled.
    # Unset or rejected -> the server still starts, and lookups answer 503.
    schedule_path: Path | None = None
    schedule_exam_date: date | None = None  # optional staff metadata, never a filter

    # Lookup rate limiting: one rolling window for the whole kiosk (every request comes
    # from 127.0.0.1). No failed-lookup lockouts: see app/security/rate_limit.py.
    # The window is capped at 5 minutes so a limit can never become a long lockout.
    lookup_max_requests: int = Field(default=30, ge=1, le=600)
    lookup_window_seconds: int = Field(default=60, ge=1, le=300)

    @field_validator("host")
    @classmethod
    def _host_must_be_loopback(cls, value: str) -> str:
        try:
            address = ip_address(value)
        except ValueError as exc:
            raise ValueError("host must be a literal loopback IP address, e.g. 127.0.0.1") from exc
        if not address.is_loopback:
            raise ValueError(
                "host must be a loopback address; the kiosk API is never exposed to the network"
            )
        return value

    @property
    def is_development(self) -> bool:
        return self.env == "development"


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process."""
    return Settings()
