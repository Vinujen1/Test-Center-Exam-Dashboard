"""Application settings.

Values come from environment variables prefixed with ``KIOSK_`` (or ``backend/.env``).
Defaults are secure: production mode (API docs disabled) and loopback-only binding.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from ipaddress import IPv4Address, ip_address
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BACKEND_DIR.parent

# DNS labels: letters, digits, inner hyphens; at least two labels (checked separately).
_HOSTNAME = re.compile(
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
)

# Host headers the server will answer. Anything else (e.g. a DNS-rebinding
# attacker's domain pointing at 127.0.0.1) is rejected with HTTP 400.
ALLOWED_HOST_HEADERS: tuple[str, ...] = ("127.0.0.1", "localhost")

# The STAFF portal always binds here, whatever the kiosk's host/LAN settings say.
STAFF_BIND_HOST = "127.0.0.1"

# Microsoft Entra ID (Phase 9): where Entra returns the browser on the staff portal.
ENTRA_CALLBACK_PATH = "/api/v1/auth/callback"
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_ROLE_VALUE = re.compile(r"[A-Za-z0-9._:-]{1,120}")


def _inside(path: Path, root: Path) -> bool:
    return path.resolve().is_relative_to(root.resolve())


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

    # OPTIONAL LAN MODE (student kiosk only; docs/lan-mode.md). OFF by default.
    # When on, the STUDENT app binds to exactly this private IPv4 address (never 0.0.0.0)
    # so iPads on an AUTHORISED network can reach it. Testing with synthetic data only:
    # plain HTTP is not approved for real student records. The staff portal ignores it.
    lan_enabled: bool = False
    lan_host: str | None = None

    # OPTIONAL SECURE LAN MODE (Phase 8, docs/lan-mode.md#secure-lan-mode-https). OFF by
    # default. The student app itself serves HTTPS (uvicorn native TLS) on exactly
    # https_bind_host:port with the IT-issued certificate for https_hostname. ONE listener,
    # HTTPS only: no plain-HTTP port, no reverse proxy. Mutually exclusive with plain-HTTP
    # LAN mode. Fails closed: every value below is required when it is on, and the files are
    # checked (app.tls) before the server starts.
    https_enabled: bool = False
    https_hostname: str | None = None  # IT-approved DNS name, e.g. kiosk.testcentre.example.ca
    https_bind_host: str | None = None  # the laptop's private LAN IPv4 (never 0.0.0.0)
    tls_cert_file: Path | None = None  # PEM: server certificate (+ intermediates), from IT
    tls_key_file: Path | None = None  # PEM: its UNENCRYPTED private key, from IT. Never in git.

    frontend_dist: Path = PROJECT_ROOT / "frontend" / "out"

    # Phase 7A: the STAFF portal is a separate app/process (python -m app.admin) on its
    # own loopback port, serving its own static build. It is never mounted in the kiosk.
    admin_port: int = Field(default=8100, ge=1024, le=65535)
    staff_portal_dist: Path = PROJECT_ROOT / "staff-portal" / "out"
    # How staff sign in. "none" (default) = every staff request is refused (fail closed).
    # "development" = fixed test identities, ONLY allowed with KIOSK_ENV=development.
    # "entra" = Microsoft Entra ID sign-in (Phase 9, docs/authentication.md): every
    # KIOSK_ENTRA_* value below comes from Ontario Tech IT's app registration.
    admin_auth: Literal["none", "development", "entra"] = "none"

    # Microsoft Entra ID (only read when KIOSK_ADMIN_AUTH=entra). No defaults for tenant,
    # client or credential: nothing is guessed, and the staff portal refuses to start
    # until IT has supplied them.
    entra_tenant_id: str | None = None  # directory (tenant) ID: a GUID, never "common"
    entra_client_id: str | None = None  # application (client) ID: a GUID
    # Must EXACTLY match a Web redirect URI on the registration (loopback only).
    entra_redirect_uri: str | None = None  # e.g. http://localhost:8100/api/v1/auth/callback
    # Credential: a certificate (preferred) OR a client secret, never both.
    # PEM file with the PRIVATE KEY and its CERTIFICATE, outside the project folder.
    entra_cert_file: Path | None = None
    entra_client_secret: SecretStr | None = None  # fallback; kept out of logs and repr
    entra_prompt: Literal["select_account", "login"] = "select_account"
    # App-role VALUES as defined on the registration -> the portal's two roles.
    entra_admin_role: str = "ExamSchedule.Admin"
    entra_operator_role: str = "ExamSchedule.Staff"
    # Optional: where Microsoft sends the browser after sign-out (must be registered).
    entra_post_logout_redirect_uri: str | None = None
    # Staff sessions (Phase 7B step 1). Secure defaults; bounded so a typo cannot create a
    # day-long idle session. IT policy may shorten them (docs/authentication.md §4).
    staff_idle_minutes: int = Field(default=30, ge=1, le=120)
    staff_max_session_hours: int = Field(default=8, ge=1, le=12)

    @model_validator(mode="after")
    def _development_auth_only_in_development(self) -> Settings:
        if self.admin_auth == "development" and self.env != "development":
            raise ValueError("KIOSK_ADMIN_AUTH=development is refused unless KIOSK_ENV=development")
        return self

    @field_validator("entra_tenant_id", "entra_client_id")
    @classmethod
    def _entra_ids_are_guids(cls, value: str | None, info: ValidationInfo) -> str | None:
        """Single tenant: a GUID only. "common", "organizations", "consumers" and domain
        names are refused, so tokens from other directories can never be accepted."""
        if value is None or value.strip() == "":
            return None
        value = value.strip().lower()
        if not _GUID.fullmatch(value):
            name = f"KIOSK_{(info.field_name or '').upper()}"
            raise ValueError(f"{name} must be a GUID from the app registration")
        return value

    @field_validator("entra_redirect_uri", "entra_post_logout_redirect_uri")
    @classmethod
    def _entra_uris_are_loopback(cls, value: str | None, info: ValidationInfo) -> str | None:
        """The staff portal only ever listens on loopback, so Microsoft may only send the
        browser back to loopback (plain HTTP is allowed by Entra for loopback only)."""
        if value is None or value.strip() == "":
            return None
        parsed = urlsplit(value.strip())
        name = f"KIOSK_{(info.field_name or '').upper()}"
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"localhost", "127.0.0.1"}
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(f"{name} must be http://localhost:<port>/... or http://127.0.0.1:...")
        return value.strip()

    @field_validator("entra_cert_file")
    @classmethod
    def _entra_cert_path_is_absolute(cls, value: Path | None) -> Path | None:
        if value is not None and not value.is_absolute():
            raise ValueError("KIOSK_ENTRA_CERT_FILE must be an absolute path")
        return value

    @field_validator("entra_admin_role", "entra_operator_role")
    @classmethod
    def _entra_role_is_one_token(cls, value: str) -> str:
        if not _ROLE_VALUE.fullmatch(value):
            raise ValueError("Entra app-role values are 1-120 characters with no spaces")
        return value

    @model_validator(mode="after")
    def _entra_is_complete(self) -> Settings:
        """KIOSK_ADMIN_AUTH=entra fails closed: every value must be present and coherent
        (whether the certificate file is USABLE is checked when the portal starts)."""
        if self.admin_auth != "entra":
            return self
        missing = [
            f"KIOSK_{name.upper()}"
            for name in ("entra_tenant_id", "entra_client_id", "entra_redirect_uri")
            if getattr(self, name) is None
        ]
        if missing:
            raise ValueError(f"KIOSK_ADMIN_AUTH=entra needs {', '.join(missing)}")
        has_secret = (
            self.entra_client_secret is not None
            and self.entra_client_secret.get_secret_value() != ""
        )
        if (self.entra_cert_file is None) == (not has_secret):
            raise ValueError(
                "KIOSK_ADMIN_AUTH=entra needs exactly ONE credential: KIOSK_ENTRA_CERT_FILE "
                "(preferred) or KIOSK_ENTRA_CLIENT_SECRET"
            )
        if self.entra_cert_file is not None and _inside(self.entra_cert_file, PROJECT_ROOT):
            raise ValueError("KIOSK_ENTRA_CERT_FILE must be OUTSIDE the project folder")
        assert self.entra_redirect_uri is not None  # noqa: S101 - checked above
        redirect = urlsplit(self.entra_redirect_uri)
        if redirect.port != self.admin_port or redirect.path != ENTRA_CALLBACK_PATH:
            raise ValueError(
                f"KIOSK_ENTRA_REDIRECT_URI must be http://localhost:{self.admin_port}"
                f"{ENTRA_CALLBACK_PATH} (or 127.0.0.1), matching the app registration"
            )
        if self.entra_post_logout_redirect_uri is not None:
            after = urlsplit(self.entra_post_logout_redirect_uri)
            if after.port != self.admin_port:
                raise ValueError("KIOSK_ENTRA_POST_LOGOUT_REDIRECT_URI must be on the portal port")
        if self.entra_admin_role == self.entra_operator_role:
            raise ValueError("KIOSK_ENTRA_ADMIN_ROLE and KIOSK_ENTRA_OPERATOR_ROLE must differ")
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
    # THE DAY-TO-DAY WORKFLOW (docs/publishing.md, "The uploads folder"). ON by default.
    # The KIOSK watches data/uploads/: each new workbook is validated, combined into
    # TODAY's schedule (local date) and published at once, with the same rules as the
    # dated folders; the kiosk then confirms it serves the new students. Restrict write
    # access to data/uploads to authorised Test Centre staff (docs/windows-deployment.md).
    # Turn off (false) to go back to the Admin-approved workflow only.
    uploads_auto_import: bool = True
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

    # Operations: rotating log files and each service's status file (no student data).
    log_dir: Path = PROJECT_ROOT / "logs"
    log_max_bytes: int = Field(default=1_000_000, ge=10_000, le=50_000_000)
    log_backup_count: int = Field(default=5, ge=1, le=50)
    # LAN and HTTPS modes: how long startup waits for KIOSK_LAN_HOST / KIOSK_HTTPS_BIND_HOST to
    # be assigned (Wi-Fi may connect after Windows starts the kiosk). 0 = fail at once.
    lan_wait_seconds: int = Field(default=180, ge=0, le=3600)

    @field_validator("data_dir", "frontend_dist", "staff_portal_dist", "log_dir", "schedule_path")
    @classmethod
    def _relative_paths_are_relative_to_backend(cls, value: Path | None) -> Path | None:
        """``../data`` means <project>/data whatever folder the process was started from
        (Task Scheduler, a shortcut, another terminal). Otherwise the kiosk and the staff
        portal could silently use DIFFERENT data folders."""
        if value is None or value.is_absolute():
            return value
        return (BACKEND_DIR / value).resolve()

    @model_validator(mode="after")
    def _data_never_inside_served_folders(self) -> Settings:
        """Schedule files (student data) and logs must never be reachable as web files."""
        for private, name in ((self.data_dir, "KIOSK_DATA_DIR"), (self.log_dir, "KIOSK_LOG_DIR")):
            data = private.resolve()
            for served in (self.frontend_dist, self.staff_portal_dist):
                root = served.resolve()
                if data == root or data.is_relative_to(root):
                    raise ValueError(f"{name} must not overlap a folder served to browsers")
        return self

    @model_validator(mode="after")
    def _schedule_override_only_for_local_development(self) -> Settings:
        """KIOSK_SCHEDULE_PATH makes the kiosk IGNORE every publication. Never let a
        forgotten development line do that on a real or iPad-facing kiosk."""
        if self.schedule_path is not None and (not self.is_development or self.network_facing):
            raise ValueError(
                "KIOSK_SCHEDULE_PATH is a development override: it is refused unless "
                "KIOSK_ENV=development and both KIOSK_LAN_ENABLED and KIOSK_HTTPS_ENABLED are "
                "false. Remove it from backend/.env"
            )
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

    @field_validator("lan_host", "https_bind_host")
    @classmethod
    def _lan_address_must_be_private_ipv4(
        cls, value: str | None, info: ValidationInfo
    ) -> str | None:
        name = info.field_name
        if value is None or value.strip() == "":
            return None
        try:
            address = ip_address(value.strip())
        except ValueError as exc:
            raise ValueError(f"{name} must be a literal IPv4 address, e.g. 10.150.34.72") from exc
        if not isinstance(address, IPv4Address):
            raise ValueError(f"{name} must be an IPv4 address")
        if address.is_unspecified or address.is_loopback:
            raise ValueError(f"{name} must be one specific LAN address, not 0.0.0.0 or loopback")
        if address.is_link_local or address.is_multicast or not address.is_private:
            raise ValueError(f"{name} must be a private (RFC 1918) network address")
        return str(address)

    @field_validator("https_hostname")
    @classmethod
    def _hostname_must_be_one_dns_name(cls, value: str | None) -> str | None:
        """One exact, fully qualified DNS name. No wildcards, IPs, ports or schemes: it is
        both the name in the certificate and the only extra Host header the kiosk accepts."""
        if value is None or value.strip() == "":
            return None
        name = value.strip().lower().rstrip(".")
        try:
            ip_address(name)
        except ValueError:
            pass
        else:
            raise ValueError("https_hostname must be a DNS name, not an IP address")
        if not _HOSTNAME.fullmatch(name) or len(name) > 253 or "." not in name:
            raise ValueError(
                "https_hostname must be one fully qualified DNS name such as "
                "kiosk.testcentre.example.ca (letters, digits, hyphens; no wildcard, port or "
                "https://)"
            )
        return name

    @field_validator("tls_cert_file", "tls_key_file")
    @classmethod
    def _tls_paths_must_be_absolute(cls, value: Path | None) -> Path | None:
        if value is None or str(value).strip() in {"", "."}:
            return None
        if not value.is_absolute():
            raise ValueError("must be an absolute path, e.g. C:/ProgramData/TestCentre/tls/...")
        return value

    @model_validator(mode="after")
    def _lan_mode_needs_an_address(self) -> Settings:
        if self.lan_enabled and self.lan_host is None:
            raise ValueError("KIOSK_LAN_ENABLED=true requires KIOSK_LAN_HOST (the laptop's LAN IP)")
        return self

    @model_validator(mode="after")
    def _https_mode_is_complete_and_exclusive(self) -> Settings:
        """HTTPS cannot be half-configured, and never runs beside the plain-HTTP listener.
        File CONTENTS (PEM, key match, expiry, hostname) are checked by app.tls before the
        server starts; here only what the configuration itself can prove."""
        if not self.https_enabled:
            return self
        if self.lan_enabled:
            raise ValueError(
                "KIOSK_HTTPS_ENABLED=true requires KIOSK_LAN_ENABLED=false: the plain-HTTP LAN "
                "listener would remain reachable beside HTTPS"
            )
        missing = [
            env
            for env, val in (
                ("KIOSK_HTTPS_HOSTNAME", self.https_hostname),
                ("KIOSK_HTTPS_BIND_HOST", self.https_bind_host),
                ("KIOSK_TLS_CERT_FILE", self.tls_cert_file),
                ("KIOSK_TLS_KEY_FILE", self.tls_key_file),
            )
            if val is None
        ]
        if missing:
            raise ValueError(f"KIOSK_HTTPS_ENABLED=true requires {', '.join(missing)}")
        project = PROJECT_ROOT.resolve()
        for path, env in (
            (self.tls_cert_file, "KIOSK_TLS_CERT_FILE"),
            (self.tls_key_file, "KIOSK_TLS_KEY_FILE"),
        ):
            assert path is not None  # noqa: S101 - checked above
            if path.resolve().is_relative_to(project):
                raise ValueError(
                    f"{env} must be outside the project folder (so it can never be committed "
                    "or served), e.g. C:/ProgramData/TestCentre/tls/"
                )
        return self

    @property
    def network_facing(self) -> bool:
        """True when iPads can reach the student kiosk (plain-HTTP LAN or HTTPS mode)."""
        return self.lan_enabled or self.https_enabled

    @property
    def kiosk_bind_host(self) -> str:
        """Interface the STUDENT app listens on: exactly one configured private address in
        LAN or HTTPS mode (never 0.0.0.0), otherwise loopback."""
        if self.https_enabled and self.https_bind_host is not None:
            return self.https_bind_host
        if self.lan_enabled and self.lan_host is not None:
            return self.lan_host
        return self.host

    @property
    def kiosk_allowed_hosts(self) -> list[str]:
        """Host headers the STUDENT app answers (DNS-rebinding defence). HTTPS mode answers
        ONLY the approved hostname: the name the certificate proves. Not the IP, not
        localhost (the server is not on loopback then)."""
        if self.https_enabled and self.https_hostname is not None:
            return [self.https_hostname]
        hosts = list(ALLOWED_HOST_HEADERS)
        if self.lan_enabled and self.lan_host is not None:
            hosts.append(self.lan_host)
        return hosts

    @property
    def kiosk_api_docs_enabled(self) -> bool:
        """Development API docs on the student app: never while it is reachable on the LAN."""
        return self.is_development and not self.network_facing

    @property
    def is_development(self) -> bool:
        return self.env == "development"


@lru_cache
def get_settings() -> Settings:
    """Load settings once per process."""
    return Settings()
