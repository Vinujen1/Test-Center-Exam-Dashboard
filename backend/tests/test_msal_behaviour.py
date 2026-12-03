"""Phase 7B step 3: characterization tests for the pinned MSAL Python version.

These tests record what MSAL DOES and DOES NOT do for us, so the future EntraProvider is
built on facts, and an MSAL upgrade that changes any of them fails here first.
Findings and consequences: docs/authentication.md §5.

Fully offline: a fake HTTP client serves OpenID discovery and token responses. Every
tenant id, client id, secret, key and token below is fake and generated for the test.
Skipped when the optional `entra` extra is not installed.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import time
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

msal = pytest.importorskip("msal")
jwt = pytest.importorskip("jwt")

from cryptography import x509  # noqa: E402 - msal's own dependency; only after the skip
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402

TENANT = "00000000-0000-4000-8000-000000000001"  # fake
CLIENT_ID = "00000000-0000-4000-8000-000000000002"  # fake
AUTHORITY = f"https://login.microsoftonline.com/{TENANT}"
ISSUER = f"{AUTHORITY}/v2.0"
TOKEN_ENDPOINT = f"{AUTHORITY}/oauth2/v2.0/token"
REDIRECT = "http://localhost:8100/api/v1/auth/callback"
FAKE_SECRET = "test-only-not-a-real-secret"  # noqa: S105

# Expected in query mode (asserted once in test_msal_recommends_form_post_over_query).
pytestmark = pytest.mark.filterwarnings("ignore:response_mode='form_post':UserWarning")


def test_pinned_version_is_the_verified_one() -> None:
    """Behaviour below was verified on 1.39.0. A new version must be re-verified."""
    assert msal.__version__ == "1.39.0"


# ------------------------------------------------------------------ fake HTTP
class _Response:
    def __init__(self, body: dict[str, Any], status_code: int = 200) -> None:
        self.status_code = status_code
        self.text = json.dumps(body)
        self.headers: dict[str, str] = {}

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise RuntimeError(self.status_code)


class FakeHttp:
    """Records every request. Serves discovery (GET) and a configurable token (POST)."""

    def __init__(self) -> None:
        self.gets: list[str] = []
        self.posts: list[tuple[str, dict[str, Any]]] = []
        self.token_response: dict[str, Any] = {}

    def get(self, url: str, params: Any = None, headers: Any = None, **_: Any) -> _Response:
        self.gets.append(url)
        if url.endswith("/.well-known/openid-configuration"):
            return _Response(
                {
                    "authorization_endpoint": f"{AUTHORITY}/oauth2/v2.0/authorize",
                    "token_endpoint": TOKEN_ENDPOINT,
                    "issuer": ISSUER,
                }
            )
        return _Response({"error": "unexpected"}, 404)

    def post(
        self, url: str, params: Any = None, data: Any = None, headers: Any = None, **_: Any
    ) -> _Response:
        body = data if isinstance(data, dict) else {k: v[0] for k, v in parse_qs(data).items()}
        self.posts.append((url, body))
        return _Response(self.token_response)

    def close(self) -> None:
        pass


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unsigned_id_token(**claims: Any) -> str:
    """A token with a GARBAGE signature: anything that checks signatures must reject it."""
    header = _b64(json.dumps({"alg": "RS256", "kid": "fake", "typ": "JWT"}).encode())
    return f"{header}.{_b64(json.dumps(claims).encode())}.{_b64(b'not-a-signature')}"


def good_claims(nonce: str, **changes: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "tid": TENANT,
        "oid": "00000000-0000-4000-8000-0000000000aa",
        "sub": "synthetic-subject",
        "name": "Synthetic Staff",
        "roles": ["ExamSchedule.Staff"],
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
        "nonce": hashlib.sha256(nonce.encode("ascii")).hexdigest(),  # MSAL sends the hash
    }
    return claims | changes


def make_app(http: FakeHttp, credential: Any = FAKE_SECRET, **kwargs: Any) -> Any:
    return msal.ConfidentialClientApplication(
        CLIENT_ID,
        client_credential=credential,
        authority=AUTHORITY,
        http_client=http,
        instance_discovery=False,
        **kwargs,
    )


@pytest.fixture
def http() -> FakeHttp:
    return FakeHttp()


def _flow(app: Any) -> dict[str, Any]:
    flow: dict[str, Any] = app.initiate_auth_code_flow(
        scopes=[], redirect_uri=REDIRECT, prompt="select_account"
    )
    return flow


def _query(flow: dict[str, Any]) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlparse(flow["auth_uri"]).query).items()}


# ------------------------------------------------------------------ authorization request
def test_auth_request_uses_code_flow_state_pkce_s256_and_hashed_nonce(http: FakeHttp) -> None:
    flow = _flow(make_app(http))
    query = _query(flow)
    assert query["response_type"] == "code"
    assert query["client_id"] == CLIENT_ID
    assert query["redirect_uri"] == REDIRECT
    assert query["prompt"] == "select_account"
    assert "response_mode" not in query  # default: query string (a GET callback)
    # State: random, kept server-side in the flow and echoed by Entra.
    assert query["state"] == flow["state"] and len(flow["state"]) >= 16
    # PKCE: S256 challenge derived from a verifier that never leaves the server.
    assert query["code_challenge_method"] == "S256"
    digest = hashlib.sha256(flow["code_verifier"].encode("ascii")).digest()
    assert query["code_challenge"] == _b64(digest)
    assert flow["code_verifier"] not in flow["auth_uri"]
    # Nonce: the URL carries only its SHA-256; the raw nonce stays in the flow.
    assert query["nonce"] == hashlib.sha256(flow["nonce"].encode("ascii")).hexdigest()
    assert flow["nonce"] not in flow["auth_uri"]


def test_offline_access_is_requested_unless_excluded(http: FakeHttp) -> None:
    """MSAL adds offline_access (=> a refresh token) by default. We do not want one."""
    default = set(_query(_flow(make_app(http)))["scope"].split())
    assert default == {"openid", "profile", "offline_access"}
    app = make_app(http, exclude_scopes=["offline_access"])
    assert set(_query(_flow(app))["scope"].split()) == {"openid", "profile"}


def test_each_flow_gets_fresh_state_nonce_and_verifier(http: FakeHttp) -> None:
    app = make_app(http)
    a, b = _flow(app), _flow(app)
    assert a["state"] != b["state"]
    assert a["nonce"] != b["nonce"]
    assert a["code_verifier"] != b["code_verifier"]


# ------------------------------------------------------------------ callback checks
def test_state_mismatch_is_rejected_before_any_token_request(http: FakeHttp) -> None:
    app = make_app(http)
    flow = _flow(app)
    with pytest.raises(ValueError, match="state mismatch"):
        app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": "attacker"})
    with pytest.raises(ValueError, match="state mismatch"):
        app.acquire_token_by_auth_code_flow(flow, {"code": "c"})  # no state at all
    assert http.posts == []


def test_error_redirect_is_returned_not_raised(http: FakeHttp) -> None:
    """The provider must check for "error" in the result; nothing is raised."""
    app = make_app(http)
    flow = _flow(app)
    result = app.acquire_token_by_auth_code_flow(
        flow,
        {"error": "access_denied", "error_description": "user cancelled", "state": flow["state"]},
    )
    assert result["error"] == "access_denied"
    assert "access_token" not in result and "id_token" not in result
    assert http.posts == []


def test_code_redemption_sends_pkce_verifier_redirect_and_client_secret(http: FakeHttp) -> None:
    app = make_app(http)
    flow = _flow(app)
    http.token_response = {"id_token": unsigned_id_token(**good_claims(flow["nonce"]))}
    result = app.acquire_token_by_auth_code_flow(flow, {"code": "c0de", "state": flow["state"]})
    assert "error" not in result
    url, body = http.posts[-1]
    assert url == TOKEN_ENDPOINT
    assert body["grant_type"] == "authorization_code"
    assert body["code"] == "c0de"
    assert body["code_verifier"] == flow["code_verifier"]
    assert body["redirect_uri"] == REDIRECT
    assert body["client_id"] == CLIENT_ID
    assert body["client_secret"] == FAKE_SECRET


def test_nonce_mismatch_is_rejected(http: FakeHttp) -> None:
    app = make_app(http)
    flow = _flow(app)
    http.token_response = {"id_token": unsigned_id_token(**good_claims("some-other-nonce"))}
    with pytest.raises(RuntimeError, match="nonce"):
        app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": flow["state"]})


# ------------------------------------------------------------------ THE key finding
@pytest.mark.parametrize(
    "bad",
    [
        {},  # only the signature is garbage
        {"iss": "https://evil.example/v2.0"},
        {"aud": "someone-elses-client-id"},
        {"exp": int(time.time()) - 86400, "nbf": int(time.time()) - 90000},
        {"tid": "11111111-1111-4111-8111-111111111111"},
    ],
    ids=["bad-signature", "wrong-issuer", "wrong-audience", "expired", "other-tenant"],
)
def test_msal_does_not_validate_the_id_token(http: FakeHttp, bad: dict[str, Any]) -> None:
    """Since MSAL 1.38 the ID token is only DECODED. Signature, issuer, audience, expiry
    and tenant are NOT checked: the EntraProvider must validate them itself."""
    app = make_app(http)
    flow = _flow(app)
    claims = good_claims(flow["nonce"], **bad)
    http.token_response = {"id_token": unsigned_id_token(**claims)}
    result = app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": flow["state"]})
    assert "error" not in result
    assert result["id_token_claims"]["iss"] == claims["iss"]  # accepted as-is
    assert result["id_token_claims"]["aud"] == claims["aud"]
    assert result["id_token_claims"]["exp"] == claims["exp"]


# ------------------------------------------------------------------ certificate credential
def _self_signed() -> tuple[str, str, rsa.RSAPrivateKey]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test-only")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()
    return pem, cert.fingerprint(hashes.SHA1()).hex(), key  # noqa: S303 - thumbprint id only


def test_certificate_credential_sends_a_signed_assertion_not_a_secret(http: FakeHttp) -> None:
    pem, thumbprint, key = _self_signed()
    app = make_app(http, credential={"private_key": pem, "thumbprint": thumbprint})
    flow = _flow(app)
    http.token_response = {"id_token": unsigned_id_token(**good_claims(flow["nonce"]))}
    app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": flow["state"]})
    _, body = http.posts[-1]
    assert "client_secret" not in body
    assert body["client_assertion_type"] == (
        "urn:ietf:params:oauth:client-assertion-type:jwt-bearer"
    )
    # The assertion is signed with OUR private key, for the token endpoint, as our app.
    claims = jwt.decode(
        body["client_assertion"],
        key.public_key(),
        algorithms=["RS256", "PS256"],
        audience=TOKEN_ENDPOINT,
    )
    assert claims["iss"] == claims["sub"] == CLIENT_ID
    assert claims["exp"] > time.time()


# ------------------------------------------------------------------ token cache
def _sign_in(app: Any, http: FakeHttp, oid: str, *, nonce_ok: bool = True) -> None:
    flow = _flow(app)
    nonce = flow["nonce"] if nonce_ok else "wrong"
    claims = good_claims(nonce, oid=oid, sub=f"sub-{oid}")
    http.token_response = {"id_token": unsigned_id_token(**claims)}
    app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": flow["state"]})


def test_default_token_cache_accumulates_every_user_in_memory(http: FakeHttp) -> None:
    """One long-lived ConfidentialClientApplication keeps EVERY signed-in user's tokens in
    its default in-memory cache. The provider must not share a cache between sign-ins."""
    app = make_app(http)
    _sign_in(app, http, "user-a")
    _sign_in(app, http, "user-b")
    assert len(app.get_accounts()) == 2


def test_tokens_are_cached_before_the_nonce_check(http: FakeHttp) -> None:
    """A response that FAILS the nonce check has already been written to the cache."""
    app = make_app(http)
    with pytest.raises(RuntimeError, match="nonce"):
        _sign_in(app, http, "user-a", nonce_ok=False)
    assert len(app.get_accounts()) == 1


# ------------------------------------------------------------------ fresh authentication
def test_max_age_requires_auth_time_in_the_id_token(http: FakeHttp) -> None:
    """Option for IT's fresh-authentication requirement (authentication.md §6)."""
    app = make_app(http)
    flow = app.initiate_auth_code_flow(scopes=[], redirect_uri=REDIRECT, max_age=300)
    assert _query(flow)["max_age"] == "300"
    http.token_response = {"id_token": unsigned_id_token(**good_claims(flow["nonce"]))}
    with pytest.raises(RuntimeError, match="auth_time"):
        app.acquire_token_by_auth_code_flow(flow, {"code": "c", "state": flow["state"]})


def test_msal_recommends_form_post_over_query(http: FakeHttp) -> None:
    """RFC 9700 §4.3.1. We use query mode on plain-HTTP loopback; see authentication.md §5."""
    with pytest.warns(UserWarning, match="form_post"):
        _flow(make_app(http))
