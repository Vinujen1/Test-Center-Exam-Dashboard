"""Microsoft Entra ID staff sign-in (KIOSK_ADMIN_AUTH=entra). docs/authentication.md.

    GET /api/v1/auth/login     begin():    MSAL makes state + nonce + PKCE; the flow stays
                                           HERE, keyed by a random single-use cookie
    (Microsoft sign-in, MFA, Conditional Access)
    GET /api/v1/auth/callback  complete(): flow popped (single use) -> MSAL checks state,
                                           redeems code + PKCE verifier -> app validates the
                                           ID token (entra_tokens) -> role check -> ONLY THEN
                                           a new staff session; every token discarded

The browser never holds a Microsoft token: only the opaque session cookie (HttpOnly) and
the CSRF token. No access token, refresh token or token cache is kept, and Microsoft
Graph is never called: the ID token alone says who the person is and which app role IT
assigned them.

This module imports without the optional `entra` extra; msal and PyJWT are loaded by
`build_entra_provider` (and the readiness check), so a server without them fails closed.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import threading
import time
import warnings
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode, urlsplit

from fastapi import Request

from app.admin.auth import SESSION_COOKIE, Principal
from app.admin.sessions import SessionStore, StaffSession
from app.config import Settings

logger = logging.getLogger(__name__)

AUTHORITY_HOST = "login.microsoftonline.com"
FLOW_COOKIE = "staff_signin"
FLOW_COOKIE_PATH = "/api/v1/auth"  # sent only to login/callback, nowhere else
FLOW_TTL_SECONDS = 10 * 60
MAX_PENDING_FLOWS = 50  # bounded memory: unauthenticated callers can start flows
METADATA_TTL_SECONDS = 24 * 60 * 60
HTTP_TIMEOUT_SECONDS = 10
MAX_METADATA_BYTES = 256 * 1024
CERT_EXPIRY_WARNING_DAYS = 30


class Failure(StrEnum):
    """Why a sign-in did not complete, besides the token checks (entra_tokens.Rejection).
    Audit codes only: the person always sees the same generic message."""

    FLOW_MISSING = "flow_missing"  # no/expired/reused flow cookie (or other host, risk R5)
    STATE = "state"  # state mismatch: login CSRF, or a replayed callback
    FLOW_CHECK = "flow_check"  # MSAL's nonce / auth_time checks
    ENTRA_ERROR = "entra_error"  # Entra returned an error (cancelled, not assigned, ...)
    TOKEN_REQUEST = "token_request"  # noqa: S105 - a reason code, not a secret; code redemption failed (network, credential)
    NO_ID_TOKEN = "no_id_token"  # noqa: S105 - a reason code, not a secret
    UNAVAILABLE = "unavailable"  # metadata / signing keys could not be fetched


class SignInFailedError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ------------------------------------------------------------------ configuration
@dataclass(frozen=True)
class EntraConfig:
    tenant_id: str
    client_id: str
    redirect_uri: str
    prompt: str
    role_map: Mapping[str, str]  # Entra app-role value -> portal role
    post_logout_redirect_uri: str | None = None

    @property
    def authority(self) -> str:
        return f"https://{AUTHORITY_HOST}/{self.tenant_id}"

    @property
    def redirect_origin(self) -> str:
        parts = urlsplit(self.redirect_uri)
        return f"{parts.scheme}://{parts.netloc}"

    @classmethod
    def from_settings(cls, settings: Settings) -> EntraConfig:
        from app.admin.entra_tokens import ADMIN_ROLE, OPERATOR_ROLE

        tenant, client = settings.entra_tenant_id, settings.entra_client_id
        redirect = settings.entra_redirect_uri
        if not (tenant and client and redirect):  # Settings already refuses this
            raise ValueError("incomplete Entra settings")
        return cls(
            tenant_id=tenant,
            client_id=client,
            redirect_uri=redirect,
            prompt=settings.entra_prompt,
            role_map={
                settings.entra_admin_role: ADMIN_ROLE,
                settings.entra_operator_role: OPERATOR_ROLE,
            },
            post_logout_redirect_uri=settings.entra_post_logout_redirect_uri,
        )


# ------------------------------------------------------------------ credential (certificate)
_PEM_BLOCK = re.compile(rb"-----BEGIN ([A-Z ]+)-----\r?\n.+?\r?\n-----END \1-----", re.DOTALL)
_KEY_LABELS = {b"PRIVATE KEY", b"RSA PRIVATE KEY", b"EC PRIVATE KEY"}


@dataclass(frozen=True)
class CertificateReport:
    problems: list[str]
    warnings: list[str]
    private_key_pem: str = ""
    certificate_pem: str = ""


def read_certificate_credential(path: Path, *, now: float | None = None) -> CertificateReport:
    """Load the app's certificate credential: ONE PEM file holding the unencrypted private
    key and its certificate. Checks that the key matches the certificate and that the
    certificate is currently valid. Never returns or logs anything about the key except
    whether it is usable."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization
    except ImportError:
        return CertificateReport(["the 'cryptography' package is not installed"], [])
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return CertificateReport([f"certificate file not found: {path}"], [])
    except OSError as exc:
        return CertificateReport([f"certificate file cannot be read ({type(exc).__name__})"], [])
    blocks = {m.group(1): m.group(0) for m in reversed(list(_PEM_BLOCK.finditer(data)))}
    if b"ENCRYPTED PRIVATE KEY" in blocks:
        return CertificateReport(
            [
                "the private key is passphrase-protected; supply it unencrypted, protected by "
                "folder permissions (docs/authentication.md)"
            ],
            [],
        )
    key_pem = next((blocks[label] for label in _KEY_LABELS if label in blocks), None)
    cert_pem = blocks.get(b"CERTIFICATE")
    if key_pem is None or cert_pem is None:
        return CertificateReport(
            ["the file must contain the PRIVATE KEY and its CERTIFICATE (PEM)"], []
        )
    try:
        key = serialization.load_pem_private_key(key_pem, password=None)
        cert = x509.load_pem_x509_certificate(cert_pem)
    except (ValueError, TypeError):
        return CertificateReport(["the private key or certificate could not be read"], [])
    public = serialization.PublicFormat.SubjectPublicKeyInfo
    der = serialization.Encoding.DER
    if key.public_key().public_bytes(der, public) != cert.public_key().public_bytes(der, public):
        return CertificateReport(["the private key does not belong to the certificate"], [])
    moment = time.time() if now is None else now
    not_before = cert.not_valid_before_utc.timestamp()
    not_after = cert.not_valid_after_utc.timestamp()
    if moment < not_before:
        return CertificateReport(["the certificate is not valid yet"], [])
    if moment >= not_after:
        return CertificateReport(["the certificate has EXPIRED; IT must issue a new one"], [])
    notes = []
    days_left = int((not_after - moment) // 86400)
    if days_left < CERT_EXPIRY_WARNING_DAYS:
        notes.append(f"the certificate expires in {days_left} days; ask IT to renew it")
    return CertificateReport([], notes, key_pem.decode("ascii"), cert_pem.decode("ascii"))


def check_entra_ready(settings: Settings) -> CertificateReport:
    """Everything KIOSK_ADMIN_AUTH=entra needs that Settings cannot check: the libraries
    and a usable credential. Problems mean the staff portal must NOT start."""
    problems: list[str] = []
    for module in ("msal", "jwt"):
        try:
            __import__(module)
        except ImportError:
            problems.append(
                f"the '{module}' package is not installed (pip install -e \".[entra]\")"
            )
    if problems:
        return CertificateReport(problems, [])
    if settings.entra_cert_file is not None:
        return read_certificate_credential(settings.entra_cert_file)
    return CertificateReport(
        [], ["using a client SECRET; a certificate credential is preferred (IT)"]
    )


# ------------------------------------------------------------------ MSAL behind a protocol
class OidcClient(Protocol):
    """The two MSAL calls the provider needs. Tests use a fake; nothing reaches the network."""

    def start(self, *, redirect_uri: str, prompt: str) -> dict[str, Any]: ...

    def finish(self, flow: dict[str, Any], auth_response: dict[str, str]) -> dict[str, Any]: ...


class MsalOidcClient:
    """A NEW ConfidentialClientApplication, with a NEW empty token cache, for every call:
    no user's tokens ever accumulate in memory (MSAL caches tokens before its own nonce
    check). Only Microsoft's public discovery documents are shared (`http_cache`)."""

    def __init__(self, config: EntraConfig, credential: Any, *, http_client: Any = None) -> None:
        self._config = config
        self._credential = credential  # private-key dict or secret: never logged
        self._http_cache: dict[Any, Any] = {}
        self._http_client = http_client  # tests only; default: MSAL's own (TLS verified)

    def _app(self) -> Any:
        import msal  # type: ignore[import-untyped]

        extra: dict[str, Any] = {}
        if self._http_client is not None:
            extra = {"http_client": self._http_client, "instance_discovery": False}
        return msal.ConfidentialClientApplication(
            self._config.client_id,
            client_credential=self._credential,
            authority=self._config.authority,  # single tenant, never /common
            token_cache=msal.TokenCache(),
            exclude_scopes=["offline_access"],  # no refresh token is ever requested
            http_cache=self._http_cache,
            **extra,
        )

    def start(self, *, redirect_uri: str, prompt: str) -> dict[str, Any]:
        with warnings.catch_warnings():
            # Query mode is a documented decision (authentication.md §5.5).
            warnings.filterwarnings("ignore", message=".*form_post.*", category=UserWarning)
            flow: dict[str, Any] = self._app().initiate_auth_code_flow(
                scopes=[], redirect_uri=redirect_uri, prompt=prompt
            )
        return flow

    def finish(self, flow: dict[str, Any], auth_response: dict[str, str]) -> dict[str, Any]:
        result: dict[str, Any] = self._app().acquire_token_by_auth_code_flow(flow, auth_response)
        return result


# ------------------------------------------------------------------ Microsoft signing keys
def fetch_json_https(url: str) -> dict[str, Any]:
    """GET a small JSON document from Microsoft over verified HTTPS (default trust store)."""
    from urllib.request import urlopen

    if urlsplit(url).scheme != "https":
        raise ValueError("metadata must be fetched over HTTPS")
    with urlopen(url, timeout=HTTP_TIMEOUT_SECONDS) as response:  # noqa: S310 - https only
        body = response.read(MAX_METADATA_BYTES + 1)
    if len(body) > MAX_METADATA_BYTES:
        raise ValueError("metadata document too large")
    document = json.loads(body)
    if not isinstance(document, dict):
        raise ValueError("metadata is not a JSON object")
    return document


class SigningKeys:
    """Microsoft's OpenID metadata for OUR tenant -> one long-lived PyJWKClient (keys cached
    300 s; an unknown key id refreshes at most every 30 s). Public keys only."""

    def __init__(
        self,
        tenant_id: str,
        *,
        fetch_json: Callable[[str], dict[str, Any]] = fetch_json_https,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._tenant_id = tenant_id
        self._fetch_json = fetch_json
        self._clock = clock
        self._client: Any = None
        self._uri: str | None = None
        self._checked_at = 0.0
        self._lock = threading.Lock()

    @property
    def metadata_url(self) -> str:
        return f"https://{AUTHORITY_HOST}/{self._tenant_id}/v2.0/.well-known/openid-configuration"

    def __call__(self) -> Any:
        import jwt

        from app.admin.entra_tokens import jwks_uri_from_metadata

        with self._lock:
            now = self._clock()
            if self._client is not None and now - self._checked_at < METADATA_TTL_SECONDS:
                return self._client
            metadata = self._fetch_json(self.metadata_url)
            uri = jwks_uri_from_metadata(metadata, self._tenant_id)  # raises: untrusted
            if self._client is None or uri != self._uri:
                self._client = jwt.PyJWKClient(
                    uri, cache_jwk_set=True, lifespan=300, timeout=HTTP_TIMEOUT_SECONDS
                )
                self._uri = uri
            self._checked_at = now
            return self._client


# ------------------------------------------------------------------ pending sign-ins
class FlowStore:
    """Sign-ins in progress. The browser gets a random key (HttpOnly cookie); the MSAL flow
    (state, nonce, PKCE verifier) stays here. Single use, 10 minutes, bounded."""

    def __init__(
        self,
        *,
        ttl_seconds: float = FLOW_TTL_SECONDS,
        max_pending: int = MAX_PENDING_FLOWS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self._max = max_pending
        self._clock = clock
        self._flows: dict[str, tuple[float, dict[str, Any]]] = {}  # sha256(key) -> flow
        self._lock = threading.Lock()

    @staticmethod
    def _key(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def put(self, flow: dict[str, Any]) -> str:
        token = secrets.token_urlsafe(32)
        now = self._clock()
        with self._lock:
            for key in [k for k, (exp, _) in self._flows.items() if exp <= now]:
                del self._flows[key]
            while len(self._flows) >= self._max:  # oldest first (dicts keep order)
                del self._flows[next(iter(self._flows))]
            self._flows[self._key(token)] = (now + self.ttl_seconds, flow)
        return token

    def pop(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        with self._lock:
            entry = self._flows.pop(self._key(token), None)
        if entry is None or entry[0] <= self._clock():
            return None
        return entry[1]

    def __len__(self) -> int:
        with self._lock:
            return len(self._flows)


# ------------------------------------------------------------------ the provider
Validator = Callable[..., Any]


class EntraProvider:
    mode = "entra"

    def __init__(
        self,
        config: EntraConfig,
        *,
        sessions: SessionStore,
        client: OidcClient,
        keys: Callable[[], Any],
        validate: Validator | None = None,
        flows: FlowStore | None = None,
    ) -> None:
        if validate is None:
            from app.admin.entra_tokens import validate_id_token

            validate = validate_id_token
        self.config = config
        self.sessions = sessions
        self._client = client
        self._keys = keys
        self._validate = validate
        self.flows = flows if flows is not None else FlowStore()

    # -------------------------------------------------- sign-in
    def begin(self) -> tuple[str, str]:
        """Returns (flow cookie value, Microsoft authorize URL). The URL carries only
        state, the nonce's hash and the PKCE challenge: nothing secret."""
        flow = self._client.start(redirect_uri=self.config.redirect_uri, prompt=self.config.prompt)
        return self.flows.put(flow), str(flow["auth_uri"])

    def complete(
        self,
        flow_token: str | None,
        auth_response: Mapping[str, str],
        *,
        previous_token: str | None = None,
    ) -> tuple[str, Principal]:
        """docs/authentication.md §5.4. Raises SignInFailedError; on ANY failure no session
        is created. On success the old session is ended and a NEW id issued."""
        from app.admin.entra_tokens import IdTokenRejectedError

        flow = self.flows.pop(flow_token)  # single use, whatever happens next
        if flow is None:
            raise SignInFailedError(Failure.FLOW_MISSING)
        try:
            result = self._client.finish(flow, dict(auth_response))
        except ValueError:
            raise SignInFailedError(Failure.STATE) from None
        except RuntimeError:
            raise SignInFailedError(Failure.FLOW_CHECK) from None
        except Exception:  # noqa: BLE001 - network or credential problem; fail closed
            raise SignInFailedError(Failure.TOKEN_REQUEST) from None
        if not isinstance(result, dict) or "error" in result:
            raise SignInFailedError(Failure.ENTRA_ERROR)
        id_token = result.get("id_token")
        del result  # access token etc.: never kept
        if not isinstance(id_token, str) or not id_token:
            raise SignInFailedError(Failure.NO_ID_TOKEN)
        nonce = flow.get("nonce")
        if not isinstance(nonce, str) or not nonce:
            raise SignInFailedError(Failure.FLOW_CHECK)
        try:
            keys = self._keys()
        except IdTokenRejectedError as exc:
            raise SignInFailedError(exc.reason) from None
        except Exception:  # noqa: BLE001 - Microsoft metadata unreachable: fail closed
            raise SignInFailedError(Failure.UNAVAILABLE) from None
        try:
            identity = self._validate(
                id_token,
                keys,
                tenant_id=self.config.tenant_id,
                client_id=self.config.client_id,
                expected_nonce_hash=hashlib.sha256(nonce.encode("ascii")).hexdigest(),
                role_map=self.config.role_map,
            )
        except IdTokenRejectedError as exc:
            raise SignInFailedError(exc.reason) from None
        finally:
            del id_token
        # ONLY NOW (D11): end whatever session this browser had, issue a brand-new id.
        self.sessions.revoke(previous_token)
        token, session = self.sessions.create(
            identity.oid, display_name=identity.name, roles=identity.roles
        )
        return token, self._principal(session)

    def sign_out(self, token: str | None) -> None:
        self.sessions.revoke(token)

    def sign_out_url(self) -> str:
        """Microsoft's sign-out page, so the shared browser does not stay signed in to
        Microsoft. Carries no token (no id_token_hint: tokens are never kept)."""
        url = f"{self.config.authority}/oauth2/v2.0/logout"
        if self.config.post_logout_redirect_uri:
            url += "?" + urlencode(
                {"post_logout_redirect_uri": self.config.post_logout_redirect_uri}
            )
        return url

    # -------------------------------------------------- every request
    def authenticate(self, request: Request) -> Principal | None:
        session = self.sessions.peek(request.cookies.get(SESSION_COOKIE))
        return None if session is None else self._principal(session)

    def record_activity(self, request: Request) -> Principal | None:
        session = self.sessions.touch(request.cookies.get(SESSION_COOKIE))
        return None if session is None else self._principal(session)

    def _principal(self, session: StaffSession) -> Principal:
        return Principal(
            identity=session.identity,  # Entra object id (stable, not an e-mail address)
            display_name=session.display_name,
            roles=session.roles,  # verified at sign-in; changes apply at next sign-in
            kind="entra",
            csrf_token=session.csrf_token,
            expiry=self.sessions.expiry(session),
            # Audit: readable name AND the stable object id.
            actor_name=f"{session.display_name[:40]} ({session.identity})",
        )


def build_entra_provider(settings: Settings, sessions: SessionStore) -> EntraProvider:
    """Fails closed: raises if the libraries or the credential are not usable."""
    report = check_entra_ready(settings)
    if report.problems:
        raise RuntimeError("Entra sign-in is misconfigured: " + "; ".join(report.problems))
    for note in report.warnings:
        logger.warning("Entra sign-in: %s", note)
    credential: Any
    if settings.entra_cert_file is not None:
        # MSAL computes the SHA-256 thumbprint from the certificate (no SHA-1).
        credential = {
            "private_key": report.private_key_pem,
            "public_certificate": report.certificate_pem,
        }
    else:
        if settings.entra_client_secret is None:  # Settings already refuses this
            raise RuntimeError("Entra sign-in is misconfigured: no credential")
        credential = settings.entra_client_secret.get_secret_value()
    config = EntraConfig.from_settings(settings)
    return EntraProvider(
        config,
        sessions=sessions,
        client=MsalOidcClient(config, credential),
        keys=SigningKeys(config.tenant_id),
    )


def main(argv: list[str] | None = None) -> int:
    """`python -m app.admin.entra check`: is Microsoft sign-in usable? Read-only; prints
    setting NAMES and problems only, never the secret, key or certificate contents."""
    import sys

    from pydantic import ValidationError

    from app.config import get_settings

    args = sys.argv[1:] if argv is None else argv
    if args != ["check"]:
        print("usage: python -m app.admin.entra check")
        return 2
    try:
        settings = get_settings()
    except ValidationError as exc:
        for err in exc.errors(include_input=False, include_url=False):
            name = "_".join(str(p) for p in err["loc"]).upper()
            print(f"PROBLEM: {'KIOSK_' + name if name else 'backend/.env'}: {err['msg']}")
        return 2
    if settings.admin_auth != "entra":
        print(f"Microsoft sign-in is not enabled (KIOSK_ADMIN_AUTH={settings.admin_auth}).")
        return 0
    report = check_entra_ready(settings)
    print(f"Tenant {settings.entra_tenant_id}, application {settings.entra_client_id}")
    print(f"Redirect URI {settings.entra_redirect_uri}")
    for problem in report.problems:
        print(f"PROBLEM: {problem}")
    for note in report.warnings:
        print(f"WARNING: {note}")
    if report.problems:
        return 2
    print("OK: settings and credential are usable (a real sign-in also needs IT's registration).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
