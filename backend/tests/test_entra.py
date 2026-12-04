# ruff: noqa: E501 - the failure table reads best one case per line
"""Phase 9: Microsoft Entra ID staff sign-in (app.admin.entra). Fully offline.

MSAL is replaced by a fake behind the provider's OidcClient protocol (and, in one test,
the real MSAL runs against a fake HTTP client); Microsoft's signing keys are generated
per run. Every tenant id, client id, secret, key and token here is fake. Synthetic data.

What is proven:
  * configuration fails closed (single tenant, loopback redirect, exactly one credential,
    certificate outside the project and usable) and the portal refuses to start;
  * sign-in: flow kept server-side, single use; the ONLY path to a session is a fully
    validated ID token with an authorised app role; every failure creates no session;
  * Admin vs Operator permissions are enforced by the backend;
  * sessions keep idle timeout, CSRF and logout; no token ever reaches a response or log.
"""

from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
import uvicorn

jwt = pytest.importorskip("jwt")
pytest.importorskip("msal")

from cryptography import x509  # noqa: E402 - after the skip
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402
from pydantic import ValidationError  # noqa: E402

from app.admin import __main__ as staff_main  # noqa: E402
from app.admin.auth import SESSION_COOKIE  # noqa: E402
from app.admin.entra import (  # noqa: E402
    FLOW_COOKIE,
    EntraConfig,
    EntraProvider,
    FlowStore,
    MsalOidcClient,
    SigningKeys,
    check_entra_ready,
    read_certificate_credential,
)
from app.admin.entra_tokens import IdTokenRejectedError, Rejection  # noqa: E402
from app.admin.main import RedactQueryStrings, create_admin_app  # noqa: E402
from app.admin.sessions import SessionStore  # noqa: E402
from app.config import PROJECT_ROOT, Settings  # noqa: E402
from app.publishing.service import PublishingService  # noqa: E402
from tests.conftest import make_settings  # noqa: E402

TENANT = "00000000-0000-4000-8000-000000000001"  # fake
OTHER_TENANT = "11111111-1111-4111-8111-111111111111"  # fake
CLIENT_ID = "00000000-0000-4000-8000-000000000002"  # fake
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
PORTAL = "http://localhost:8100"
REDIRECT = f"{PORTAL}/api/v1/auth/callback"
API = "/api/v1"
FAKE_SECRET = "test-only-not-a-real-secret"  # noqa: S105
AUTH_CODE = "SYNTHETIC-AUTH-CODE-must-never-be-logged"
ACCESS_TOKEN = "SYNTHETIC-ACCESS-TOKEN-must-never-leave"  # noqa: S105
OID = "00000000-0000-4000-8000-0000000000aa"


def entra_settings(**changes: Any) -> Settings:
    base: dict[str, Any] = {
        "env": "production",
        "admin_auth": "entra",
        "entra_tenant_id": TENANT,
        "entra_client_id": CLIENT_ID,
        "entra_redirect_uri": REDIRECT,
        "entra_client_secret": FAKE_SECRET,
    }
    merged = {k: v for k, v in (base | changes).items() if v is not None}
    return make_settings(**merged)


# ====================================================================== configuration
def test_entra_settings_are_accepted_in_production() -> None:
    settings = entra_settings()
    assert settings.admin_auth == "entra"
    assert FAKE_SECRET not in repr(settings) and FAKE_SECRET not in str(settings)


@pytest.mark.parametrize("missing", ["entra_tenant_id", "entra_client_id", "entra_redirect_uri"])
def test_entra_fails_closed_without_required_settings(missing: str) -> None:
    with pytest.raises(ValidationError, match="needs"):
        entra_settings(**{missing: None})


@pytest.mark.parametrize(
    "tenant", ["common", "organizations", "consumers", "ontariotechu.ca", "not-a-guid"]
)
def test_only_a_single_tenant_guid_is_accepted(tenant: str) -> None:
    with pytest.raises(ValidationError, match="GUID"):
        entra_settings(entra_tenant_id=tenant)


def test_exactly_one_credential_is_required(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="exactly ONE credential"):
        entra_settings(entra_client_secret=None)
    with pytest.raises(ValidationError, match="exactly ONE credential"):
        entra_settings(entra_cert_file=tmp_path / "app.pem")  # AND the secret


def test_certificate_must_be_outside_the_project() -> None:
    inside = PROJECT_ROOT / "backend" / "entra.pem"
    with pytest.raises(ValidationError, match="OUTSIDE the project"):
        entra_settings(entra_client_secret=None, entra_cert_file=inside)
    with pytest.raises(ValidationError, match="absolute"):
        entra_settings(entra_client_secret=None, entra_cert_file=Path("entra.pem"))


@pytest.mark.parametrize(
    "uri",
    [
        "https://kiosk.example/api/v1/auth/callback",  # not loopback
        "http://10.0.0.5:8100/api/v1/auth/callback",  # LAN: the portal is loopback only
        "http://localhost:9999/api/v1/auth/callback",  # not the portal's port
        "http://localhost:8100/somewhere-else",  # not the callback
        "http://localhost:8100/api/v1/auth/callback?x=1",
        "http://user:pw@localhost:8100/api/v1/auth/callback",
    ],
)
def test_redirect_uri_must_be_the_loopback_callback(uri: str) -> None:
    with pytest.raises(ValidationError):
        entra_settings(entra_redirect_uri=uri)


def test_both_loopback_names_are_accepted() -> None:
    entra_settings(entra_redirect_uri="http://127.0.0.1:8100/api/v1/auth/callback")


def test_role_names_are_configurable_but_must_differ() -> None:
    settings = entra_settings(entra_admin_role="TC.Admin", entra_operator_role="TC.Operator")
    assert EntraConfig.from_settings(settings).role_map == {
        "TC.Admin": "ExamSchedule.Admin",
        "TC.Operator": "ExamSchedule.Staff",
    }
    with pytest.raises(ValidationError, match="must differ"):
        entra_settings(entra_admin_role="Same", entra_operator_role="Same")
    with pytest.raises(ValidationError, match="no spaces"):
        entra_settings(entra_admin_role="Test Centre Admin")


def test_development_sign_in_is_still_refused_outside_development() -> None:
    with pytest.raises(ValidationError, match="development"):
        make_settings(env="production", admin_auth="development")


# ====================================================================== credential file
def _write_credential(
    folder: Path,
    *,
    valid_from: timedelta = timedelta(days=-1),
    valid_for: timedelta = timedelta(days=365),
    other_key: bool = False,
    encrypted: bool = False,
    include_cert: bool = True,
) -> Path:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    cert_key = rsa.generate_private_key(public_exponent=65537, key_size=2048) if other_key else key
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "synthetic-staff-portal")])
    start = datetime.now(UTC) + valid_from
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(cert_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(start)
        .not_valid_after(start + valid_for)
        .sign(key, hashes.SHA256())
    )
    algorithm: Any = (
        serialization.BestAvailableEncryption(b"synthetic")
        if encrypted
        else serialization.NoEncryption()
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, algorithm
    )
    if include_cert:
        pem += cert.public_bytes(serialization.Encoding.PEM)
    path = folder / "staff-portal-credential.pem"
    path.write_bytes(pem)
    return path


def test_a_usable_certificate_credential_is_accepted(tmp_path: Path) -> None:
    report = read_certificate_credential(_write_credential(tmp_path))
    assert report.problems == [] and report.warnings == []
    assert "PRIVATE KEY" in report.private_key_pem and "CERTIFICATE" in report.certificate_pem


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ({"other_key": True}, "does not belong"),
        ({"encrypted": True}, "passphrase"),
        ({"include_cert": False}, "PRIVATE KEY and its CERTIFICATE"),
        ({"valid_from": timedelta(days=-400)}, "EXPIRED"),
        ({"valid_from": timedelta(days=2)}, "not valid yet"),
    ],
)
def test_unusable_certificate_credentials_are_refused(
    tmp_path: Path, options: dict[str, Any], expected: str
) -> None:
    report = read_certificate_credential(_write_credential(tmp_path, **options))
    assert len(report.problems) == 1 and expected in report.problems[0]
    assert report.private_key_pem == ""


def test_missing_certificate_file_is_refused(tmp_path: Path) -> None:
    assert "not found" in read_certificate_credential(tmp_path / "nope.pem").problems[0]


def test_certificate_close_to_expiry_warns(tmp_path: Path) -> None:
    report = read_certificate_credential(_write_credential(tmp_path, valid_for=timedelta(days=10)))
    assert report.problems == [] and "expires in" in report.warnings[0]


def test_client_secret_is_allowed_with_a_warning() -> None:
    report = check_entra_ready(entra_settings())
    assert report.problems == [] and "certificate credential is preferred" in report.warnings[0]


def test_staff_portal_does_not_start_with_an_unusable_credential(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = entra_settings(
        entra_client_secret=None, entra_cert_file=_write_credential(tmp_path, other_key=True)
    )
    monkeypatch.setattr(staff_main, "get_settings", lambda: settings)
    started: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda *a, **k: started.append(a))
    assert staff_main.main() == 2
    assert started == []  # never listening
    with pytest.raises(RuntimeError, match="misconfigured"):
        create_admin_app(settings)  # and the app itself refuses (defence in depth)


def test_staff_portal_does_not_start_without_the_entra_libraries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import builtins

    real_import = builtins.__import__

    def no_msal(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "msal":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_msal)
    report = check_entra_ready(entra_settings())
    assert any("msal" in p for p in report.problems)


# ====================================================================== fakes
SIGNING_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
ATTACKER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


class FakeKeys:
    """Stands in for PyJWKClient (its real behaviour: tests/test_id_token_validation.py)."""

    def __init__(self) -> None:
        jwk = RSAAlgorithm.to_jwk(SIGNING_KEY.public_key(), as_dict=True)
        self.keys = {"trusted": jwt.PyJWK(jwk | {"kid": "trusted", "alg": "RS256"})}

    def get_signing_key(self, kid: str) -> Any:
        if kid not in self.keys:
            raise jwt.PyJWKClientError("unknown key")
        return self.keys[kid]


def id_token(nonce: str, *, key: Any = SIGNING_KEY, **changes: Any) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "ver": "2.0",
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "tid": TENANT,
        "oid": OID,
        "sub": "synthetic-subject",
        "name": "Synthetic Operator",
        "roles": ["ExamSchedule.Staff"],
        "nonce": hashlib.sha256(nonce.encode("ascii")).hexdigest(),
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
    }
    body = {k: v for k, v in (claims | changes).items() if v is not None}
    token: str = jwt.encode(body, _pem(key), algorithm="RS256", headers={"kid": "trusted"})
    return token


class FakeOidc:
    """Mimics MSAL: state checked first (ValueError), errors RETURNED not raised."""

    def __init__(self) -> None:
        self.flows: list[dict[str, Any]] = []
        self.redeemed: list[dict[str, str]] = []
        self.result: Callable[[dict[str, Any]], dict[str, Any]] = lambda flow: {
            "id_token": id_token(flow["nonce"]),
            "access_token": ACCESS_TOKEN,
            "token_type": "Bearer",
        }
        self.raises: Exception | None = None

    def start(self, *, redirect_uri: str, prompt: str) -> dict[str, Any]:
        n = len(self.flows)
        flow = {
            "state": f"synthetic-state-{n}",
            "nonce": f"synthetic-nonce-{n}",
            "code_verifier": f"synthetic-verifier-{n}",
            "redirect_uri": redirect_uri,
            "auth_uri": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize"
            f"?state=synthetic-state-{n}&prompt={prompt}",
        }
        self.flows.append(flow)
        return flow

    def finish(self, flow: dict[str, Any], auth_response: dict[str, str]) -> dict[str, Any]:
        if auth_response.get("state") != flow["state"]:
            raise ValueError("state mismatch")
        self.redeemed.append(auth_response)
        if self.raises is not None:
            raise self.raises
        if "error" in auth_response:
            return {"error": auth_response["error"]}
        return self.result(flow)


class Harness:
    def __init__(self, tmp_path: Path, **settings_changes: Any) -> None:
        self.settings = entra_settings(
            data_dir=tmp_path / "data", staff_portal_dist=tmp_path / "none", **settings_changes
        )
        self.clock = 1_000.0
        self.sessions = SessionStore(
            idle_seconds=self.settings.staff_idle_seconds,
            absolute_seconds=self.settings.staff_max_session_seconds,
            clock=lambda: self.clock,
        )
        self.oidc = FakeOidc()
        self.keys: Callable[[], Any] = FakeKeys
        self.provider = EntraProvider(
            EntraConfig.from_settings(self.settings),
            sessions=self.sessions,
            client=self.oidc,
            keys=lambda: self.keys(),
        )
        self.backend = PublishingService(self.settings.data_dir)
        app = create_admin_app(self.settings, publishing=self.backend, auth_provider=self.provider)
        self.client = TestClient(app, base_url=PORTAL, follow_redirects=False)

    def login(self) -> Any:
        return self.client.get(f"{API}/auth/login")

    def callback(self, **params: str) -> Any:
        state = self.oidc.flows[-1]["state"] if self.oidc.flows else "none"
        return self.client.get(
            f"{API}/auth/callback", params={"code": AUTH_CODE, "state": state} | params
        )

    def sign_in(self) -> Any:
        assert self.login().status_code == 302
        return self.callback()

    def csrf(self) -> str:
        token: str = self.client.get(f"{API}/auth/session").json()["csrf_token"]
        return token

    def events(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.backend.recent_events(100) if e.get("event") == kind]


@pytest.fixture
def h(tmp_path: Path) -> Iterator[Harness]:
    harness = Harness(tmp_path)
    with harness.client:
        yield harness


def _set_cookies(response: Any) -> list[str]:
    return [v for k, v in response.headers.multi_items() if k.lower() == "set-cookie"]


# ====================================================================== sign-in
def test_options_name_the_sign_in_mode(h: Harness) -> None:
    assert h.client.get(f"{API}/auth/options").json() == {"mode": "entra"}


def test_development_sign_in_does_not_exist_under_entra(h: Harness) -> None:
    response = h.client.post(
        f"{API}/auth/dev-login", json={"identity": "dev-admin"}, headers={"Origin": PORTAL}
    )
    assert response.status_code == 404


def test_login_redirects_to_microsoft_and_keeps_the_flow_on_the_server(h: Harness) -> None:
    response = h.login()
    assert response.status_code == 302
    target = urlparse(response.headers["location"])
    assert (target.scheme, target.hostname) == ("https", "login.microsoftonline.com")
    assert target.path.startswith(f"/{TENANT}/")  # single tenant, never /common
    assert parse_qs(target.query)["prompt"] == ["select_account"]
    flow = h.oidc.flows[-1]
    assert flow["redirect_uri"] == REDIRECT
    assert flow["code_verifier"] not in response.headers["location"]
    (cookie,) = _set_cookies(response)
    assert cookie.startswith(f"{FLOW_COOKIE}=")
    lowered = cookie.lower()
    assert "httponly" in lowered and "samesite=lax" in lowered and "path=/api/v1/auth" in lowered
    assert "max-age=600" in lowered
    for secret in (flow["nonce"], flow["state"], flow["code_verifier"]):
        assert secret not in cookie  # the cookie is only a random key
    assert len(h.sessions) == 0


def test_login_on_the_other_loopback_name_moves_to_the_registered_one(h: Harness) -> None:
    other = TestClient(h.client.app, base_url="http://127.0.0.1:8100", follow_redirects=False)
    response = other.get(f"{API}/auth/login")
    assert response.status_code == 302
    assert response.headers["location"] == f"{PORTAL}/api/v1/auth/login"
    assert h.oidc.flows == [] and _set_cookies(response) == []


def test_successful_sign_in_creates_a_session_from_the_verified_token(h: Harness) -> None:
    response = h.sign_in()
    assert response.status_code == 302 and response.headers["location"] == "/"
    cookies = _set_cookies(response)
    session_cookie = next(c for c in cookies if c.startswith(f"{SESSION_COOKIE}="))
    assert "httponly" in session_cookie.lower() and "samesite=strict" in session_cookie.lower()
    assert any(c.startswith(f'{FLOW_COOKIE}=""') for c in cookies)  # flow cookie deleted
    session = h.client.get(f"{API}/auth/session").json()
    assert session["identity"] == OID
    assert session["display_name"] == "Synthetic Operator"
    assert session["roles"] == ["ExamSchedule.Staff"]
    assert session["auth_mode"] == "entra"
    assert session["idle_timeout_seconds"] == 30 * 60
    assert h.oidc.redeemed[-1]["code"] == AUTH_CODE
    (event,) = h.events("sign_in")
    assert event["actor"]["name"] == f"Synthetic Operator ({OID})"


def test_no_token_or_code_reaches_the_browser_or_the_logs(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    issued: list[str] = []

    def result(flow: dict[str, Any]) -> dict[str, Any]:
        issued.append(id_token(flow["nonce"]))
        return {"id_token": issued[-1], "access_token": ACCESS_TOKEN}

    h.oidc.result = result
    h.login()
    flow_token = h.client.cookies.get(FLOW_COOKIE)
    response = h.callback()
    session = h.client.get(f"{API}/auth/session")
    browser_sees = " ".join(
        [response.text, str(response.headers), session.text, str(session.headers)]
    )
    # Server-side records only (the test's own HTTP client logs the URLs it requests).
    server_logs = " ".join(r.getMessage() for r in caplog.records if r.name != "httpx")
    audit = h.settings.data_dir.joinpath("publish").rglob("*")
    stored = " ".join(p.read_text(encoding="utf-8") for p in audit if p.is_file())
    assert len(issued) == 1 and h.client.get(f"{API}/auth/session").status_code == 200
    for secret in (issued[0], ACCESS_TOKEN, AUTH_CODE, "synthetic-nonce-0", "synthetic-verifier-0"):
        assert secret and secret not in browser_sees
        assert secret not in server_logs
        assert secret not in stored
    assert flow_token and flow_token not in server_logs


def test_access_log_lines_never_contain_the_query_string() -> None:
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5", "GET", f"/api/v1/auth/callback?code={AUTH_CODE}&state=s", "1.1", 302),
        None,
    )  # fmt: skip
    assert RedactQueryStrings().filter(record)
    assert AUTH_CODE not in record.getMessage()
    assert "/api/v1/auth/callback?[redacted]" in record.getMessage()


def test_flow_is_single_use(h: Harness) -> None:
    h.sign_in()
    replay = h.callback()  # same code + state again, flow cookie already consumed
    assert replay.headers["location"] == "/sign-in/?error=signin_failed"
    assert len(h.sessions) == 1


def test_signing_in_again_replaces_the_previous_session(h: Harness) -> None:
    h.sign_in()
    first = h.client.cookies.get(SESSION_COOKIE)
    h.sign_in()
    second = h.client.cookies.get(SESSION_COOKIE)
    assert first and second and first != second
    assert len(h.sessions) == 1  # the old id was revoked, not left valid


def _bad(**claims: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    return lambda flow: {"id_token": id_token(flow["nonce"], **claims)}


FAILURES: dict[str, tuple[Callable[[Harness], Any], str]] = {
    "no-flow-cookie": (lambda h: h.client.cookies.delete(FLOW_COOKIE), "flow_missing"),
    "forged-state": (lambda h: h.oidc.flows[-1].update(state="other"), "state"),
    "msal-nonce-check": (lambda h: setattr(h.oidc, "raises", RuntimeError("nonce")), "flow_check"),
    "network-failure": (lambda h: setattr(h.oidc, "raises", OSError("down")), "token_request"),
    "no-id-token": (lambda h: setattr(h.oidc, "result", lambda f: {"access_token": "x"}), "no_id_token"),
    "bad-signature": (
        lambda h: setattr(h.oidc, "result", lambda f: {"id_token": id_token(f["nonce"], key=ATTACKER_KEY)}),
        "signature",
    ),
    "other-tenant": (
        lambda h: setattr(
            h.oidc, "result", _bad(iss=f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0", tid=OTHER_TENANT)
        ),
        "issuer",
    ),
    "wrong-audience": (lambda h: setattr(h.oidc, "result", _bad(aud="another-app")), "audience"),
    "expired": (lambda h: setattr(h.oidc, "result", _bad(exp=int(time.time()) - 3600)), "expired"),
    "nonce-from-another-flow": (
        lambda h: setattr(h.oidc, "result", lambda f: {"id_token": id_token("another-flow")}),
        "nonce",
    ),
    "no-app-role": (lambda h: setattr(h.oidc, "result", _bad(roles=None)), "no_role"),
    "unknown-role-only": (lambda h: setattr(h.oidc, "result", _bad(roles=["Guest"])), "no_role"),
    "keys-unreachable": (
        lambda h: setattr(h, "keys", lambda: (_ for _ in ()).throw(OSError("offline"))),
        "unavailable",
    ),
    "untrusted-metadata": (
        lambda h: setattr(
            h, "keys", lambda: (_ for _ in ()).throw(IdTokenRejectedError(Rejection.METADATA))
        ),
        "metadata",
    ),
}  # fmt: skip


@pytest.mark.parametrize("case", list(FAILURES))
def test_every_failure_creates_no_session(h: Harness, case: str) -> None:
    sabotage, reason = FAILURES[case]
    assert h.login().status_code == 302
    state = h.oidc.flows[-1]["state"]
    sabotage(h)
    response = h.client.get(f"{API}/auth/callback", params={"code": AUTH_CODE, "state": state})
    assert response.status_code == 302
    assert response.headers["location"] == "/sign-in/?error=signin_failed"
    assert not any(c.startswith(f"{SESSION_COOKIE}=") for c in _set_cookies(response))
    assert len(h.sessions) == 0
    assert h.client.get(f"{API}/auth/session").status_code == 401
    (event,) = h.events("sign_in_denied")
    assert event["code"] == reason


def test_error_returned_by_entra_creates_no_session(h: Harness) -> None:
    """e.g. the person cancelled, or is not assigned to the app."""
    h.login()
    response = h.callback(error="access_denied", error_description="synthetic")
    assert response.headers["location"] == "/sign-in/?error=signin_failed"
    assert len(h.sessions) == 0
    assert h.events("sign_in_denied")[0]["code"] == "entra_error"


def test_repeated_query_parameters_are_refused(h: Harness) -> None:
    h.login()
    state = h.oidc.flows[-1]["state"]
    response = h.client.get(f"{API}/auth/callback?code=a&code=b&state={state}")
    assert response.headers["location"] == "/sign-in/?error=signin_failed"
    assert len(h.sessions) == 0 and h.oidc.redeemed == []


def test_microsoft_unreachable_at_login_shows_a_generic_message(h: Harness) -> None:
    def down(**_: Any) -> dict[str, Any]:
        raise OSError("offline")

    h.oidc.start = down  # type: ignore[method-assign]
    response = h.login()
    assert response.headers["location"] == "/sign-in/?error=unavailable"
    assert _set_cookies(response) == []


# ====================================================================== roles / permissions
def test_operator_cannot_publish_or_roll_back(h: Harness) -> None:
    h.sign_in()
    session = h.client.get(f"{API}/auth/session").json()
    assert "publish" not in session["permissions"] and "rollback" not in session["permissions"]
    assert {"view", "stage", "validate"} <= set(session["permissions"])
    headers = {"Origin": PORTAL, "X-CSRF-Token": h.csrf()}
    refused = h.client.post(
        f"{API}/drafts/d-00000000/publish", json={"confirm": True}, headers=headers
    )
    assert refused.status_code == 403  # enforced by the backend, whatever the UI shows
    assert h.events("access_denied")


def test_admin_role_grants_every_permission(h: Harness) -> None:
    h.oidc.result = _bad(roles=["ExamSchedule.Admin"], name="Synthetic Admin")
    h.sign_in()
    session = h.client.get(f"{API}/auth/session").json()
    assert session["roles"] == ["ExamSchedule.Admin"]
    assert {"publish", "rollback"} <= set(session["permissions"])


def test_custom_role_values_from_it_are_mapped(tmp_path: Path) -> None:
    harness = Harness(tmp_path, entra_admin_role="TC.Admin", entra_operator_role="TC.Operator")
    harness.oidc.result = _bad(roles=["TC.Operator"])
    with harness.client:
        harness.sign_in()
        assert harness.client.get(f"{API}/auth/session").json()["roles"] == ["ExamSchedule.Staff"]
        # The default names are NOT accepted once IT's names are configured.
        harness.oidc.result = _bad(roles=["ExamSchedule.Admin"])
        harness.sign_in()
        assert harness.events("sign_in_denied")[0]["code"] == "no_role"


# ====================================================================== session rules
def test_idle_timeout_ends_an_entra_session(h: Harness) -> None:
    h.sign_in()
    assert h.client.get(f"{API}/auth/session").status_code == 200
    h.clock += 30 * 60 + 1
    assert h.client.get(f"{API}/auth/session").status_code == 401


def test_state_changes_need_the_csrf_token(h: Harness) -> None:
    h.sign_in()
    forged = h.client.post(f"{API}/auth/logout", headers={"Origin": PORTAL})
    assert forged.status_code == 403
    assert h.client.get(f"{API}/auth/session").status_code == 200


def test_logout_ends_the_session_and_returns_microsofts_sign_out(h: Harness) -> None:
    h.sign_in()
    response = h.client.post(
        f"{API}/auth/logout", headers={"Origin": PORTAL, "X-CSRF-Token": h.csrf()}
    )
    assert response.status_code == 200
    assert response.json() == {
        "sign_out_url": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/logout"
    }
    assert len(h.sessions) == 0
    assert h.client.get(f"{API}/auth/session").status_code == 401
    assert h.events("sign_out")


def test_sign_out_url_carries_only_the_registered_return_address(tmp_path: Path) -> None:
    harness = Harness(tmp_path, entra_post_logout_redirect_uri=f"{PORTAL}/sign-in/")
    url = harness.provider.sign_out_url()
    assert parse_qs(urlparse(url).query) == {"post_logout_redirect_uri": [f"{PORTAL}/sign-in/"]}


# ====================================================================== building blocks
def test_flow_store_is_single_use_expiring_and_bounded() -> None:
    now = [0.0]
    store = FlowStore(ttl_seconds=600, max_pending=3, clock=lambda: now[0])
    key = store.put({"n": 1})
    assert store.pop(key) == {"n": 1} and store.pop(key) is None
    late = store.put({"n": 2})
    now[0] += 601
    assert store.pop(late) is None
    keys = [store.put({"n": i}) for i in range(5)]
    assert len(store) == 3 and store.pop(keys[0]) is None and store.pop(keys[4]) == {"n": 4}
    assert store.pop(None) is None and store.pop("guess") is None


def test_signing_keys_accept_only_our_tenants_metadata() -> None:
    fetched: list[str] = []

    def metadata(url: str) -> dict[str, Any]:
        fetched.append(url)
        return {
            "issuer": ISSUER,
            "jwks_uri": f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys",
        }

    now = [0.0]
    keys = SigningKeys(TENANT, fetch_json=metadata, clock=lambda: now[0])
    client = keys()
    assert fetched == [f"{ISSUER}/.well-known/openid-configuration"]
    assert keys() is client and len(fetched) == 1  # cached
    now[0] += 24 * 3600 + 1
    assert keys() is client and len(fetched) == 2  # re-checked daily, same key client

    hostile = SigningKeys(
        TENANT, fetch_json=lambda _: {"issuer": ISSUER, "jwks_uri": "https://evil.example/keys"}
    )
    with pytest.raises(IdTokenRejectedError) as caught:
        hostile()
    assert caught.value.reason is Rejection.METADATA


class _Response:
    def __init__(self, body: dict[str, Any]) -> None:
        import json

        self.status_code = 200
        self.text = json.dumps(body)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        pass


class FakeMsalHttp:
    def __init__(self) -> None:
        self.posts: list[dict[str, Any]] = []
        self.token_response: dict[str, Any] = {}

    def get(self, url: str, **_: Any) -> _Response:
        return _Response(
            {
                "authorization_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/authorize",
                "token_endpoint": f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token",
                "issuer": ISSUER,
            }
        )

    def post(self, url: str, data: Any = None, **_: Any) -> _Response:
        self.posts.append(
            data if isinstance(data, dict) else {k: v[0] for k, v in parse_qs(data).items()}
        )
        return _Response(self.token_response)

    def close(self) -> None:
        pass


# fmt: skip


def test_real_msal_client_requests_no_refresh_token_and_keeps_no_cache() -> None:
    """The production OidcClient, with real MSAL against a fake HTTP layer."""
    http = FakeMsalHttp()
    config = EntraConfig.from_settings(entra_settings())
    client = MsalOidcClient(config, FAKE_SECRET, http_client=http)
    flow = client.start(redirect_uri=REDIRECT, prompt="select_account")
    query = parse_qs(urlparse(flow["auth_uri"]).query)
    assert urlparse(flow["auth_uri"]).path == f"/{TENANT}/oauth2/v2.0/authorize"
    assert set(query["scope"][0].split()) == {"openid", "profile"}  # no offline_access
    assert query["code_challenge_method"] == ["S256"]
    http.token_response = {"id_token": id_token(flow["nonce"]), "access_token": ACCESS_TOKEN}
    result = client.finish(flow, {"code": AUTH_CODE, "state": flow["state"]})
    assert result["id_token"]
    assert http.posts[-1]["code_verifier"] == flow["code_verifier"]  # PKCE
    # A NEW application (and token cache) per call: nothing accumulated between sign-ins.
    assert client._app().get_accounts() == []


def test_readiness_check_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from app.admin import entra

    good = entra_settings(entra_client_secret=None, entra_cert_file=_write_credential(tmp_path))
    monkeypatch.setattr("app.config.get_settings", lambda: good)
    assert entra.main(["check"]) == 0
    assert "OK" in capsys.readouterr().out
    bad = entra_settings(entra_client_secret=None, entra_cert_file=tmp_path / "missing.pem")
    monkeypatch.setattr("app.config.get_settings", lambda: bad)
    assert entra.main(["check"]) == 2
    out = capsys.readouterr().out
    assert "PROBLEM" in out and "PRIVATE KEY-----" not in out
    secret = entra_settings()
    monkeypatch.setattr("app.config.get_settings", lambda: secret)
    entra.main(["check"])
    assert FAKE_SECRET not in capsys.readouterr().out
