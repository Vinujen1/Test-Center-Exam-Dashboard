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
    # Staff sessions (Phase 7B step 1). Secure defaults; bounded so a typo cannot create a
    # day-long idle session. IT policy may shorten them (docs/authentication.md §4).
    staff_idle_minutes: int = Field(default=30, ge=1, le=120)
    staff_max_session_hours: int = Field(default=8, ge=1, le=12)

    @model_validator(mode="after")
    def _development_auth_only_in_development(self) -> Settings:
        if self.admin_auth == "development" and self.env != "development":
            raise ValueError("KIOSK_ADMIN_AUTH=development is refused unless KIOSK_ENV=development")
        return self

    @model_validator(mode="after")
    def _idle_within_absolute(self) -> Settings:
        if self.staff_idle_minutes > self.staff_max_session_hours * 60:
            raise ValueError("KIOSK_STAFF_IDLE_MINUTES cannot exceed KIOSK_STAFF_MAX_SESSION_HOURS")
        return self

    @property
    def staff_idle_seconds(self) -> int:
        return self.staff_idle_minutes * 60

    @property
    def staff_max_session_seconds(self) -> int:
        return self.staff_max_session_hours * 60 * 60

    # Phase 6: all schedule storage lives under this project-local folder (git-ignored):
    #   incoming/  staff drop candidate .xlsx files here
    #   publish/   drafts, immutable versions, active.json pointer, audit log
    data_dir: Path = PROJECT_ROOT / "data"
    # How often the running kiosk checks active.json for a newly published schedule.
    # 0 disables polling (the active publication is then loaded at startup only).
    publish_poll_seconds: int = Field(default=5, ge=0, le=300)

    # Incoming-folder importer (python -m app.publishing watch): scan interval, and how
    # long a file must stay unchanged before it is treated as fully copied.
    import_poll_seconds: float = Field(default=3.0, ge=0.5, le=300)
    # The STAFF app (python -m app.admin) watches incoming/ itself while it runs, so a
    # copied workbook becomes a draft without starting anything else. Drafts only: it
    # never publishes. The kiosk app never watches (it may only read data/publish).
    # A separate `python -m app.publishing watch` can still run; a lock keeps them apart.
    staff_folder_import: bool = True
    # TRUSTED-FOLDER AUTOMATIC PUBLISHING (docs/publishing.md). OFF by default.
    # When on, workbooks in data/incoming/YYYY-MM-DD/ are validated, combined into that
    # exam day's schedule and published WITHOUT an Admin (live at once if the date is
    # today). Enable only after IT has restricted write access to data/incoming to
    # authorised Test Centre staff, and the institution has approved the workflow.
    # Files directly in data/incoming/ always stay on the Admin-approved draft workflow.
    auto_import_dated_folders: bool = False
    import_settle_seconds: float = Field(default=3.0, ge=0, le=300)
    # A draft with fewer exam entries than (1 - ratio) x the active schedule's is flagged and
    # needs explicit acknowledgement to publish (protects against a half-copied export).
    # Entry COUNTS, not student overlap: each exam day is its own schedule, so a new day
    # legitimately has different students.
    significant_drop_ratio: float = Field(default=0.5, gt=0, le=1)
    # Retention: unpublished drafts older than this may be pruned (python -m app.publishing
    # prune-drafts). Published versions are never pruned automatically. 0 = keep forever.
    draft_retention_days: int = Field(default=90, ge=0, le=3650)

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

    @model_validator(mode="after")
    def _data_never_inside_served_folders(self) -> Settings:
        """Schedule files (student data) must never be reachable as static web files."""
        data = self.data_dir.resolve()
        for served in (self.frontend_dist, self.staff_portal_dist):
            root = served.resolve()
            if data == root or data.is_relative_to(root):
                raise ValueError("KIOSK_DATA_DIR must not overlap a folder served to browsers")
        return self

    @property
    def data_dir_in_project(self) -> bool:
        """True when schedule data lives inside the source tree (development layout).
        Real student data must use a protected folder outside it (docs/operations.md)."""
        return self.data_dir.resolve().is_relative_to(PROJECT_ROOT.resolve())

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
