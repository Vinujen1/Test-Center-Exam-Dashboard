"""Microsoft Entra ID token checks (docs/authentication.md §5.1-§5.3).

MSAL Python 1.39 runs the sign-in flow (state, PKCE, nonce) but does NOT validate the ID
token (tests/test_msal_behaviour.py), so this module does, with PyJWT against Microsoft's
published signing keys. No custom cryptography: PyJWT and `cryptography` do every
signature check. Specified by tests/test_id_token_validation.py.

Needs the optional `entra` extra (msal + PyJWT[crypto]); imported only when
KIOSK_ADMIN_AUTH=entra.
"""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from urllib.parse import urlparse

import jwt

AUTHORITY_HOST = "login.microsoftonline.com"
LEEWAY_SECONDS = 120  # clock skew tolerance
REQUIRED_CLAIMS = ("iss", "aud", "exp", "iat", "nbf", "sub", "oid", "tid", "nonce")
# Entra app-role VALUE -> the portal's role (app.publishing.auth.ROLE_PERMISSIONS).
# Settings may rename the Entra side (KIOSK_ENTRA_ADMIN_ROLE / _OPERATOR_ROLE).
ADMIN_ROLE = "ExamSchedule.Admin"
OPERATOR_ROLE = "ExamSchedule.Staff"
DEFAULT_ROLE_MAP: Mapping[str, str] = {ADMIN_ROLE: ADMIN_ROLE, OPERATOR_ROLE: OPERATOR_ROLE}


class Rejection(StrEnum):
    """Why a token was refused. Recorded in the audit log; never shown in detail."""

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


def issuer_for(tenant_id: str) -> str:
    return f"https://{AUTHORITY_HOST}/{tenant_id}/v2.0"


def jwks_uri_from_metadata(metadata: Mapping[str, Any], tenant_id: str) -> str:
    """Accept Microsoft's OpenID metadata only if it is for OUR tenant and points the
    signing keys at Microsoft over HTTPS."""
    uri = metadata.get("jwks_uri")
    if metadata.get("issuer") != issuer_for(tenant_id) or not isinstance(uri, str):
        raise IdTokenRejectedError(Rejection.METADATA)
    parsed = urlparse(uri)
    if parsed.scheme != "https" or parsed.hostname != AUTHORITY_HOST:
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


def validate_id_token(
    token: str,
    keys: Any,  # jwt.PyJWKClient for the tenant's jwks_uri
    *,
    tenant_id: str,
    client_id: str,
    expected_nonce_hash: str,
    role_map: Mapping[str, str] = DEFAULT_ROLE_MAP,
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
            issuer=issuer_for(tenant_id),
            leeway=LEEWAY_SECONDS,
            options={
                "require": list(REQUIRED_CLAIMS),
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
        frozenset(role_map[r] for r in roles if isinstance(r, str) and r in role_map)
        if isinstance(roles, list)
        else frozenset()
    )
    if not granted:  # signed in to Microsoft, but not assigned to this app: refused
        raise IdTokenRejectedError(Rejection.NO_ROLE)
    oid, name = claims["oid"], claims.get("name")
    if not isinstance(oid, str) or not oid:
        raise IdTokenRejectedError(Rejection.MISSING_CLAIM)
    return VerifiedIdentity(
        oid=oid,
        tid=tenant_id,
        name=name[:80] if isinstance(name, str) and name.strip() else oid,
        roles=granted,
    )
