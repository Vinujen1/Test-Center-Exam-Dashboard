"""Phase 7B: ID token validation SPECIFICATION (docs/authentication.md §5).

MSAL 1.39.0 does not validate the ID token (tests/test_msal_behaviour.py), so the
EntraProvider must. This file pins down exactly how, using PyJWT (a maintained library,
already installed as MSAL's own dependency) with Microsoft's OpenID metadata and signing
keys. No custom cryptography: PyJWT does every signature check.

`reference_validate` below is the executable specification, NOT application code. In
step 4 it is replaced by the real `app.admin` module, and every test here must pass
against that module unchanged.

Fully offline: the JWKS endpoint is faked at the HTTP layer, so PyJWKClient's own
caching, refresh-on-unknown-key and cooldown logic run for real. All tenants, clients,
keys and tokens are generated for the test.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import time
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.error import URLError
from urllib.parse import urlparse

import pytest

jwt = pytest.importorskip("jwt")

from cryptography.hazmat.primitives import serialization  # noqa: E402 - after the skip
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from jwt.algorithms import RSAAlgorithm  # noqa: E402

TENANT = "00000000-0000-4000-8000-000000000001"  # fake
OTHER_TENANT = "11111111-1111-4111-8111-111111111111"  # fake
CLIENT_ID = "00000000-0000-4000-8000-000000000002"  # fake
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"
JWKS_URI = f"https://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"
ALLOWED_ROLES = frozenset({"ExamSchedule.Staff", "ExamSchedule.Admin"})
LEEWAY_SECONDS = 120  # clock skew tolerance (same as MSAL's legacy helper)


# ====================================================================== SPECIFICATION
class Rejection(StrEnum):
    """Why a sign-in was refused. Recorded in the audit log; never shown in detail."""

    METADATA = "metadata"
    MALFORMED = "malformed"
    ALGORITHM = "algorithm"
    SIGNING_KEY = "signing_key"
    SIGNATURE = "signature"
    ISSUER = "issuer"
    AUDIENCE = "audience"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    MISSING_CLAIM = "missing_claim"
    TENANT = "tenant"
    VERSION = "version"
    NONCE = "nonce"
    NO_ROLE = "no_role"


class IdTokenRejectedError(Exception):
    def __init__(self, reason: Rejection) -> None:
        super().__init__(reason.value)
        self.reason = reason


@dataclass(frozen=True)
class VerifiedIdentity:
    """The ONLY thing a valid ID token yields. A session may be created from this."""

    oid: str
    tid: str
    name: str
    roles: frozenset[str]


def reference_jwks_uri(metadata: dict[str, Any], tenant_id: str) -> str:
    """Accept Microsoft's OpenID metadata only if it is for OUR tenant and points the
    signing keys at Microsoft over HTTPS."""
    expected_issuer = f"https://login.microsoftonline.com/{tenant_id}/v2.0"
    uri = metadata.get("jwks_uri")
    if metadata.get("issuer") != expected_issuer or not isinstance(uri, str):
        raise IdTokenRejectedError(Rejection.METADATA)
    parsed = urlparse(uri)
    if parsed.scheme != "https" or parsed.hostname != "login.microsoftonline.com":
        raise IdTokenRejectedError(Rejection.METADATA)
    return uri


_PYJWT_ERRORS: tuple[tuple[type[Exception], Rejection], ...] = (
    (jwt.InvalidSignatureError, Rejection.SIGNATURE),
    (jwt.ExpiredSignatureError, Rejection.EXPIRED),
    (jwt.ImmatureSignatureError, Rejection.NOT_YET_VALID),
    (jwt.InvalidAudienceError, Rejection.AUDIENCE),
    (jwt.InvalidIssuerError, Rejection.ISSUER),
    (jwt.MissingRequiredClaimError, Rejection.MISSING_CLAIM),
    (jwt.InvalidAlgorithmError, Rejection.ALGORITHM),
)


def reference_validate(
    token: str,
    keys: Any,  # jwt.PyJWKClient for the tenant's jwks_uri
    *,
    tenant_id: str,
    client_id: str,
    expected_nonce_hash: str,
) -> VerifiedIdentity:
    """Every check passes, or IdTokenRejectedError is raised and NOTHING is returned."""
    try:
        header = jwt.get_unverified_header(token)
    except jwt.DecodeError as exc:
        raise IdTokenRejectedError(Rejection.MALFORMED) from exc
    if header.get("alg") != "RS256":  # never "none", never HMAC with a public key
        raise IdTokenRejectedError(Rejection.ALGORITHM)
    kid = header.get("kid")
    if not isinstance(kid, str) or not kid:
        raise IdTokenRejectedError(Rejection.SIGNING_KEY)
    try:
        signing_key = keys.get_signing_key(kid)  # refreshes once for a rotated key
    except jwt.PyJWKClientError as exc:  # unknown key, or the endpoint is unreachable
        raise IdTokenRejectedError(Rejection.SIGNING_KEY) from exc
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            signing_key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=f"https://login.microsoftonline.com/{tenant_id}/v2.0",
            leeway=LEEWAY_SECONDS,
            options={
                "require": ["iss", "aud", "exp", "iat", "nbf", "sub", "oid", "tid", "nonce"],
                "strict_aud": True,  # exactly our client id, not a list containing it
                "enforce_minimum_key_length": True,
            },
        )
    except jwt.InvalidTokenError as exc:
        for error_type, reason in _PYJWT_ERRORS:
            if isinstance(exc, error_type):
                raise IdTokenRejectedError(reason) from exc
        raise IdTokenRejectedError(Rejection.MALFORMED) from exc
    if claims["tid"] != tenant_id:
        raise IdTokenRejectedError(Rejection.TENANT)
    if claims.get("ver") != "2.0":
        raise IdTokenRejectedError(Rejection.VERSION)
    nonce = claims["nonce"]
    if not isinstance(nonce, str) or not hmac.compare_digest(nonce, expected_nonce_hash):
        raise IdTokenRejectedError(Rejection.NONCE)
    roles = claims.get("roles")
    granted = (
        frozenset(r for r in roles if isinstance(r, str)) & ALLOWED_ROLES
        if isinstance(roles, list)
        else frozenset()
    )
    if not granted:
        raise IdTokenRejectedError(Rejection.NO_ROLE)
    oid, name = claims["oid"], claims.get("name")
    if not isinstance(oid, str) or not oid:
        raise IdTokenRejectedError(Rejection.MISSING_CLAIM)
    return VerifiedIdentity(
        oid=oid,
        tid=tenant_id,
        name=name if isinstance(name, str) and name else oid,
        roles=granted,
    )


# ====================================================================== test fixtures
def _new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


TRUSTED_KEY = _new_key()
ATTACKER_KEY = _new_key()
ROTATED_KEY = _new_key()
NONCE = "flow-nonce-kept-on-the-server"
NONCE_HASH = hashlib.sha256(NONCE.encode("ascii")).hexdigest()


def _jwk(key: rsa.RSAPrivateKey, kid: str) -> dict[str, Any]:
    jwk: dict[str, Any] = RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
    return jwk | {"kid": kid, "use": "sig", "alg": "RS256"}


def _pem(key: rsa.RSAPrivateKey) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


def claims(**changes: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "ver": "2.0",
        "iss": ISSUER,
        "aud": CLIENT_ID,
        "tid": TENANT,
        "oid": "00000000-0000-4000-8000-0000000000aa",
        "sub": "synthetic-subject",
        "name": "Synthetic Staff",
        "roles": ["ExamSchedule.Staff"],
        "nonce": NONCE_HASH,
        "iat": now,
        "nbf": now,
        "exp": now + 3600,
    }
    merged = base | changes
    return {k: v for k, v in merged.items() if v is not None}  # None = drop the claim


def sign(body: dict[str, Any], key: rsa.RSAPrivateKey = TRUSTED_KEY, kid: str = "trusted") -> str:
    token: str = jwt.encode(body, _pem(key), algorithm="RS256", headers={"kid": kid})
    return token


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeJwksEndpoint:
    """Stands in for login.microsoftonline.com/<tenant>/discovery/v2.0/keys."""

    def __init__(self) -> None:
        self.keys = [_jwk(TRUSTED_KEY, "trusted")]
        self.fetches = 0
        self.down = False

    def open(self, request: Any, timeout: float = 0) -> io.BytesIO:
        assert request.full_url == JWKS_URI
        self.fetches += 1
        if self.down:
            raise URLError("network unreachable")
        return io.BytesIO(json.dumps({"keys": self.keys}).encode())


@pytest.fixture
def endpoint(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeJwksEndpoint]:
    fake = FakeJwksEndpoint()
    monkeypatch.setattr(jwt.jwks_client.urllib.request, "build_opener", lambda *_: fake)
    yield fake


@pytest.fixture
def keys(endpoint: FakeJwksEndpoint) -> Any:
    return jwt.PyJWKClient(JWKS_URI, cache_jwk_set=True, lifespan=300)


def validate(token: str, keys: Any, nonce_hash: str = NONCE_HASH) -> VerifiedIdentity:
    return reference_validate(
        token, keys, tenant_id=TENANT, client_id=CLIENT_ID, expected_nonce_hash=nonce_hash
    )


def assert_rejected(token: str, keys: Any, reason: Rejection, **kw: Any) -> None:
    with pytest.raises(IdTokenRejectedError) as caught:
        validate(token, keys, **kw)
    assert caught.value.reason is reason


# ====================================================================== the happy path
def test_a_valid_token_yields_only_the_verified_identity(keys: Any) -> None:
    identity = validate(sign(claims(roles=["ExamSchedule.Admin", "Unrelated.Role"])), keys)
    assert identity == VerifiedIdentity(
        oid="00000000-0000-4000-8000-0000000000aa",
        tid=TENANT,
        name="Synthetic Staff",
        roles=frozenset({"ExamSchedule.Admin"}),  # unknown roles are dropped
    )


def test_pyjwt_is_the_expected_major_version() -> None:
    assert jwt.__version__.split(".")[0] == "2"


# ====================================================================== signature / keys
def test_invalid_signature_is_rejected(keys: Any) -> None:
    """Signed by another key but CLAIMING our key id."""
    assert_rejected(sign(claims(), key=ATTACKER_KEY, kid="trusted"), keys, Rejection.SIGNATURE)


def test_tampered_payload_is_rejected(keys: Any) -> None:
    header, _, signature = sign(claims()).split(".")
    forged = _b64(json.dumps(claims(roles=["ExamSchedule.Admin"])).encode())
    assert_rejected(f"{header}.{forged}.{signature}", keys, Rejection.SIGNATURE)


def test_unknown_signing_key_is_rejected_without_a_refetch_storm(
    keys: Any, endpoint: FakeJwksEndpoint
) -> None:
    assert_rejected(sign(claims(), key=ATTACKER_KEY, kid="attacker"), keys, Rejection.SIGNING_KEY)
    fetches = endpoint.fetches
    for _ in range(5):
        assert_rejected(sign(claims(), key=ATTACKER_KEY, kid="x"), keys, Rejection.SIGNING_KEY)
    assert endpoint.fetches == fetches  # cooldown: unknown kids cannot force refetching


class _Clock:
    """Replaces time.monotonic inside PyJWT's JWKS client and cache."""

    def __init__(self) -> None:
        self.now = 10_000.0

    def monotonic(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    fake = _Clock()
    monkeypatch.setattr(jwt.jwks_client, "time", fake)
    monkeypatch.setattr(jwt.jwk_set_cache, "time", fake)
    monkeypatch.setattr(jwt.api_jwk, "time", fake)  # timestamps cached key sets
    return fake


def test_rotated_key_within_the_refresh_cooldown_is_refused_once(
    keys: Any, endpoint: FakeJwksEndpoint, clock: _Clock
) -> None:
    """Fails closed: a key rotated seconds after our last fetch is not trusted until the
    30 s cooldown has passed (the user simply tries again)."""
    validate(sign(claims()), keys)  # fetch at t=0
    endpoint.keys.append(_jwk(ROTATED_KEY, "rotated"))
    clock.now += 5
    assert_rejected(sign(claims(), key=ROTATED_KEY, kid="rotated"), keys, Rejection.SIGNING_KEY)


def test_rotated_microsoft_key_is_fetched_and_accepted_after_the_cooldown(
    keys: Any, endpoint: FakeJwksEndpoint, clock: _Clock
) -> None:
    validate(sign(claims()), keys)
    endpoint.keys.append(_jwk(ROTATED_KEY, "rotated"))
    clock.now += 31
    fetches = endpoint.fetches
    validate(sign(claims(), key=ROTATED_KEY, kid="rotated"), keys)
    assert endpoint.fetches == fetches + 1


def test_key_set_is_cached_between_sign_ins(
    keys: Any, endpoint: FakeJwksEndpoint, clock: _Clock
) -> None:
    for _ in range(5):
        clock.now += 30
        validate(sign(claims()), keys)
    assert endpoint.fetches == 1  # within the 300 s lifespan: one fetch
    clock.now += 300
    validate(sign(claims()), keys)
    assert endpoint.fetches == 2  # then refreshed


def test_unreachable_key_endpoint_fails_closed(keys: Any, endpoint: FakeJwksEndpoint) -> None:
    endpoint.down = True
    assert_rejected(sign(claims()), keys, Rejection.SIGNING_KEY)


@pytest.mark.parametrize("alg", ["none", "HS256"])
def test_algorithm_substitution_is_rejected(keys: Any, alg: str) -> None:
    """alg=none, and HS256 'signed' with the PUBLIC key as the secret (key confusion)."""
    header = _b64(json.dumps({"alg": alg, "kid": "trusted", "typ": "JWT"}).encode())
    payload = _b64(json.dumps(claims()).encode())
    signature = ""
    if alg == "HS256":
        public = TRUSTED_KEY.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        mac = hmac.new(public, f"{header}.{payload}".encode(), hashlib.sha256).digest()
        signature = _b64(mac)
    assert_rejected(f"{header}.{payload}.{signature}", keys, Rejection.ALGORITHM)


@pytest.mark.parametrize("token", ["", "not-a-jwt", "a.b", "a.b.c", "....."])
def test_malformed_tokens_are_rejected(keys: Any, token: str) -> None:
    with pytest.raises(IdTokenRejectedError) as caught:
        validate(token, keys)
    assert caught.value.reason in {Rejection.MALFORMED, Rejection.ALGORITHM}


# ====================================================================== tenant / issuer / audience
def test_other_tenant_is_rejected_by_issuer(keys: Any) -> None:
    other = f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0"
    assert_rejected(sign(claims(iss=other, tid=OTHER_TENANT)), keys, Rejection.ISSUER)


def test_tid_must_match_even_when_the_issuer_does(keys: Any) -> None:
    assert_rejected(sign(claims(tid=OTHER_TENANT)), keys, Rejection.TENANT)


@pytest.mark.parametrize(
    "issuer",
    [
        "https://login.microsoftonline.com/common/v2.0",
        "https://login.microsoftonline.com/organizations/v2.0",
        f"https://sts.windows.net/{TENANT}/",  # v1 issuer
        f"https://evil.example/{TENANT}/v2.0",
    ],
)
def test_wrong_issuer_is_rejected(keys: Any, issuer: str) -> None:
    assert_rejected(sign(claims(iss=issuer)), keys, Rejection.ISSUER)


@pytest.mark.parametrize("aud", ["someone-elses-client-id", [CLIENT_ID, "another-client"]])
def test_wrong_audience_is_rejected(keys: Any, aud: Any) -> None:
    assert_rejected(sign(claims(aud=aud)), keys, Rejection.AUDIENCE)


def test_v1_token_is_rejected(keys: Any) -> None:
    assert_rejected(sign(claims(ver="1.0")), keys, Rejection.VERSION)


# ====================================================================== time
def test_expired_token_is_rejected(keys: Any) -> None:
    past = int(time.time()) - 3600
    body = claims(iat=past - 600, nbf=past - 600, exp=past)
    assert_rejected(sign(body), keys, Rejection.EXPIRED)


def test_small_clock_skew_is_tolerated(keys: Any) -> None:
    now = int(time.time())
    validate(sign(claims(iat=now - 3600, nbf=now - 3600, exp=now - 60)), keys)


def test_token_from_the_future_is_rejected(keys: Any) -> None:
    later = int(time.time()) + 3600
    assert_rejected(sign(claims(nbf=later, exp=later + 3600)), keys, Rejection.NOT_YET_VALID)


# ====================================================================== claims / nonce / roles
@pytest.mark.parametrize("claim", ["iss", "aud", "exp", "iat", "nbf", "sub", "oid", "tid", "nonce"])
def test_missing_required_claim_is_rejected(keys: Any, claim: str) -> None:
    with pytest.raises(IdTokenRejectedError) as caught:
        validate(sign(claims(**{claim: None})), keys)
    assert caught.value.reason in {Rejection.MISSING_CLAIM, Rejection.AUDIENCE, Rejection.ISSUER}


def test_nonce_mismatch_is_rejected(keys: Any) -> None:
    other = hashlib.sha256(b"another-flow").hexdigest()
    assert_rejected(sign(claims(nonce=other)), keys, Rejection.NONCE)


@pytest.mark.parametrize(
    "roles",
    [None, [], ["Unrelated.Role"], "ExamSchedule.Admin", [None, 5], ["examschedule.admin"]],
    ids=["absent", "empty", "unknown-only", "string-not-list", "non-strings", "wrong-case"],
)
def test_missing_authorized_role_is_rejected(keys: Any, roles: Any) -> None:
    assert_rejected(sign(claims(roles=roles)), keys, Rejection.NO_ROLE)


# ====================================================================== OpenID metadata
def _metadata(**changes: Any) -> dict[str, Any]:
    return {"issuer": ISSUER, "jwks_uri": JWKS_URI} | changes


def test_microsoft_metadata_for_our_tenant_is_accepted() -> None:
    assert reference_jwks_uri(_metadata(), TENANT) == JWKS_URI


@pytest.mark.parametrize(
    "changes",
    [
        {"issuer": f"https://login.microsoftonline.com/{OTHER_TENANT}/v2.0"},
        {"issuer": "https://login.microsoftonline.com/common/v2.0"},
        {"jwks_uri": f"http://login.microsoftonline.com/{TENANT}/discovery/v2.0/keys"},
        {"jwks_uri": "https://evil.example/keys"},
        {"jwks_uri": "https://login.microsoftonline.com.evil.example/keys"},
        {"jwks_uri": None},
    ],
)
def test_untrusted_metadata_is_rejected(changes: dict[str, Any]) -> None:
    with pytest.raises(IdTokenRejectedError) as caught:
        reference_jwks_uri(_metadata(**changes), TENANT)
    assert caught.value.reason is Rejection.METADATA
