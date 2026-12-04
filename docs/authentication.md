# Staff Authentication (Microsoft Entra ID)

_Created 2026-12-01 as the Phase 7B plan. **Implemented 2026-12-03 (Phase 9)** behind
`KIOSK_ADMIN_AUTH=entra`, and verified with offline tests only: no real Microsoft sign-in
has been performed, because the Ontario Tech app registration does not exist yet (§13).
Microsoft sign-in stays off by default, and only synthetic data is used, until every item
marked **Pending IT** or **Pending privacy** below has been approved._

## Quick reference (Phase 9)

| | |
|---|---|
| Code | `backend/app/admin/entra.py` (provider, flow store, MSAL wrapper, signing keys, readiness check), `backend/app/admin/entra_tokens.py` (ID token validation, §5.1) |
| Turn on | `KIOSK_ADMIN_AUTH=entra` + the `KIOSK_ENTRA_*` settings in §9, then restart the Staff Portal |
| Check | `python -m app.admin.entra check` (read-only; also run by `Check-Status.cmd`) |
| Fails closed | Missing/invalid settings, a non-GUID or multi-tenant ID, a non-loopback redirect, no or two credentials, a certificate inside the project, expired, mismatched or passphrase-protected, or `msal`/`PyJWT` not installed: the Staff Portal **does not start** (exit code 2). It never falls back to another sign-in. |
| Roles | **Admin** (`ExamSchedule.Admin`: everything) and **Operator** (`ExamSchedule.Staff`: view, upload, validate, download; not publish or roll back). Entra role values are configurable (`KIOSK_ENTRA_ADMIN_ROLE` / `KIOSK_ENTRA_OPERATOR_ROLE`); a person with neither is refused. Enforced by the backend on every request. |
| Tests | `tests/test_entra.py` (68), `tests/test_id_token_validation.py` (51, now against the app module), `tests/test_msal_behaviour.py` (18). Fully offline. |
| Graph | Not used. The ID token alone gives identity and app roles; no access or refresh token is kept. |

Related: [architecture.md](architecture.md) (trust boundaries),
[security.md](security.md) (controls and gaps), [requirements.md](requirements.md) §8
(roles), [development-phases.md](development-phases.md) (decision log).

## Status legend

| Label | Meaning |
|---|---|
| **Decided** | Project decision recorded 2026-12-01. Not an IT approval. |
| **Pending IT** | Needs Ontario Tech IT configuration or approval before it can be used. |
| **Pending privacy** | Needs the privacy (FIPPA) review before real student data is used. |
| **Pending manager** | An operational decision that needs Test Centre manager approval. |
| **To verify** | A fact to confirm against the pinned library version during implementation. |

## 1. Decisions (2026-12-01)

| # | Decision | Status |
|---|---|---|
| D1 | Keep the two app roles `ExamSchedule.Staff` and `ExamSchedule.Admin`. | Decided |
| D2 | Staff **keep** the full-workbook download for now: the Excel correction workflow (download active -> edit in Excel -> upload as a new draft) depends on it. Restricting it to Admin is a separate decision (§7). | Decided (no change); restriction **Pending manager** |
| D3 | Local-only deployment, Excel publishing workflow, staff portal, authorization layer and audit log are kept as they are. SharePoint, Microsoft Graph and a hosted staff server are **out of scope** (optional future, §10). | Decided |
| D4 | Server-side sign-in: FastAPI runs the OpenID Connect authorization-code flow with PKCE through **MSAL Python** as a confidential client. | Decided; **msal 1.39.0 installed** as the optional `entra` extra (step 3) |
| D5 | Reuse the `AuthProvider` abstraction, HttpOnly session cookie, CSRF token, `require(Permission.X)` checks and audit log. A new `EntraProvider` replaces `DevSessionProvider`; routes do not change. | Decided |
| D6 | No Microsoft token (ID, access or refresh) ever reaches browser JavaScript, browser storage or a URL the browser keeps. | Decided |
| D7 | Staff sessions: **30-minute idle timeout**, **8-hour absolute lifetime**, new session ID at sign-in, CSRF on every state-changing request, explicit logout. | Decided (proposed values; may be shortened by IT policy) |
| D8 | The student kiosk has no sign-in and no connection to Entra. | Decided |
| D9 | Initial sign-in prompt: `prompt=select_account`, subject to IT security requirements. | Decided; **Pending IT** confirmation |
| D10 | ~~No additional JWT library in Phase 7B.~~ Withdrawn: MSAL 1.39.0 does not validate the ID token at all (§5). | Withdrawn 2026-12-01 |
| D10a | The app validates the ID token itself with **PyJWT** (signature against Microsoft's published keys + every claim check in §5.1), using Microsoft's OpenID metadata (§5.3). No custom cryptography. Specified by 51 offline tests (§5.5). | **Implemented** (`app/admin/entra_tokens.py`) |
| D12 | "Operator" is the user-facing name of the existing `ExamSchedule.Staff` role (D1 kept): no permission or stored role changed. IT may name the Entra app roles differently; settings map them. | Decided 2026-12-03 |
| D13 | Credential: certificate (one PEM file: unencrypted key + certificate, outside the project, folder ACL) preferred; client secret supported as a fallback. MSAL derives the SHA-256 thumbprint from the certificate (no SHA-1 setting). | Decided 2026-12-03; choice **Pending IT** |
| D11 | **No staff session is created** until MSAL's flow checks, the D10a validation and the role check have all succeeded (§5.4). Every failure is handled identically. | Decided |

## 2. Why server-side sign-in

```mermaid
sequenceDiagram
  participant B as Staff browser (Edge)
  participant P as Staff app (FastAPI, 127.0.0.1:8100)
  participant E as Microsoft Entra ID
  B->>P: GET /api/v1/auth/login
  P->>P: MSAL initiate_auth_code_flow (state, nonce, PKCE); keep flow server-side
  P-->>B: 302 to Entra authorize URL (+ short-lived HttpOnly flow cookie)
  B->>E: sign in + MFA (Conditional Access)
  E-->>B: 302 to /api/v1/auth/callback?code=...&state=...
  B->>P: GET /api/v1/auth/callback
  P->>E: redeem code + PKCE verifier + client certificate (back channel, TLS)
  E-->>P: ID token
  P->>P: MSAL: state, PKCE, nonce (it does NOT check the token itself)
  P->>P: app (PyJWT): signature vs Microsoft keys, iss, aud, exp/nbf/iat, tid, ver, nonce, roles
  P->>P: only if ALL passed: create NEW session; discard tokens and flow
  P-->>B: Set-Cookie staff_session (HttpOnly, SameSite=Strict); 302 to /
  B->>P: GET /api/v1/auth/session (cookie) -> identity, roles, permissions, CSRF token
```

- The browser only ever holds our opaque session ID (HttpOnly, unreadable by scripts)
  and the CSRF token. A script-injection bug therefore cannot steal a Microsoft token.
  This matters because our CSP still allows `'unsafe-inline'` (see security.md).
- FastAPI is the only consumer of the sign-in, so **no access token is needed**: we ask
  only for `openid profile`, read identity and roles from the ID token once, then throw
  every token away. No token cache, no refresh tokens, no Graph calls.
- Because the session cookie, not a bearer token, is the credential, the existing CSRF
  token and origin checks keep protecting every state-changing request.

## 3. Endpoints (implemented)

| Endpoint | Purpose | Notes |
|---|---|---|
| `GET /api/v1/auth/options` | Which sign-in to offer | Public; returns only `{"mode": "none" \| "development" \| "entra"}`. |
| `GET /api/v1/auth/login` | Start sign-in | Full-page navigation, not `fetch`. Canonicalises the host first (§8, risk R5). Microsoft unreachable: back to `/sign-in/?error=unavailable`. |
| `GET /api/v1/auth/callback` | Finish sign-in | `response_mode=query` (a GET), so the existing origin check and SameSite rules need no exception. Every failure: `/sign-in/?error=signin_failed` (fixed code), reason code in the audit log and server log, never tokens, codes or claims. A repeated query parameter is refused. The access log never records the query string. |
| `GET /api/v1/auth/session` | Who am I; "Stay signed in" | **Implemented** (step 1): adds `idle_timeout_seconds`, `idle_expires_in_seconds`, `expires_in_seconds` (remaining whole seconds, not timestamps). |
| `POST /api/v1/auth/logout` | Sign out | CSRF-protected. Deletes the server session and cookie. Entra: `200 {"sign_out_url": ...}` (Microsoft's tenant sign-out page, no token in it), which the portal opens only if it is `https://login.microsoftonline.com/.../oauth2/v2.0/logout`. Development: `204` (unchanged). |
| `POST /api/v1/auth/dev-login` | Test identities | Unchanged: only exists with `KIOSK_ENV=development` + `KIOSK_ADMIN_AUTH=development`. |

## 4. Sessions

| Rule | Value / behaviour |
|---|---|
| Idle timeout | 30 minutes since the last authenticated request (server-enforced; the UI warns before expiry). |
| Absolute lifetime | 8 hours from sign-in, regardless of activity. Cookie `max_age` matches. |
| Session ID | 256-bit random; only its SHA-256 is stored (as today); **new ID at every sign-in**; any earlier session cookie is discarded. |
| Storage | In memory in the staff process. A restart signs everyone out (fails closed). |
| Cookie | `HttpOnly`, `SameSite=Strict`, `Path=/`. `Secure` is not possible on plain-HTTP loopback (accepted gap, security.md). |
| Sign-in flow cookie | Separate, short-lived (10 min), single-use, HttpOnly, `SameSite=Lax`. Lax is required because Entra's redirect back is a cross-site top-level GET; it carries only a random key to the server-side flow record, never a token. |
| CSRF | Unchanged: per-session token in `X-CSRF-Token` on every non-GET request. |
| Role changes | Roles are read at sign-in. A removed role takes effect at the next sign-in (at most 8 h). |
| Logout | Ends our session **and** sends the browser to Entra's sign-out endpoint, so the shared browser profile does not stay signed in to Microsoft. |
| Idle expiry | Ends our session only. The Microsoft sign-in cookie in the browser may still be valid (see §6). |

## 5. MSAL Python behaviour (verified in step 3) and ID token validation

**Verified 2026-12-01 against msal 1.39.0** (the newest release, published 2026-09-17),
by reading its source and by offline characterization tests in
`backend/tests/test_msal_behaviour.py` (fake HTTP client, fake tenant, synthetic tokens;
the tests fail if an upgrade changes any row below).

| Behaviour | msal 1.39.0 | Test |
|---|---|---|
| Authorization-code flow | `initiate_auth_code_flow` / `acquire_token_by_auth_code_flow`; `response_type=code` | `test_auth_request_uses_code_flow_state_pkce_s256_and_hashed_nonce` |
| State | Random per flow, kept server-side; missing or mismatched state raises `ValueError` **before** any token request | `test_state_mismatch_is_rejected_before_any_token_request` |
| PKCE | S256, automatic; verifier never in the URL; sent on code redemption | same + `test_code_redemption_sends_pkce_verifier_redirect_and_client_secret` |
| Nonce | Random per flow; only its SHA-256 goes in the URL; mismatch raises `RuntimeError` | `test_nonce_mismatch_is_rejected` |
| `max_age` / `auth_time` | When `max_age` is requested, a missing `auth_time` raises `RuntimeError` | `test_max_age_requires_auth_time_in_the_id_token` |
| Error redirect (e.g. user cancels) | **Returned** as `{"error": ...}`, not raised | `test_error_redirect_is_returned_not_raised` |
| **ID token signature** | **Not checked** | `test_msal_does_not_validate_the_id_token[bad-signature]` |
| **Issuer / audience / expiry / tenant** | **Not checked**: claims are only decoded (`id_token_claims`). Changed in msal 1.38.0 ([issue #911](https://github.com/AzureAD/microsoft-authentication-library-for-python/issues/911)); the old `decode_id_token` helper is deprecated and only *logged* expiry | `test_msal_does_not_validate_the_id_token[...]` |
| Confidential client | Secret, or certificate (PEM key + thumbprint, or PFX) sent as a signed `client_assertion` (no secret on the wire) | `test_certificate_credential_sends_a_signed_assertion_not_a_secret` |
| Default scopes | Always adds `offline_access` (=> refresh token) unless `exclude_scopes=["offline_access"]` | `test_offline_access_is_requested_unless_excluded` |
| Token cache | One application object keeps **every** signed-in user's tokens in memory; tokens are cached **before** the nonce check | `test_default_token_cache_accumulates_every_user_in_memory`, `test_tokens_are_cached_before_the_nonce_check` |
| Response mode | Warns that `form_post` is recommended (RFC 9700 §4.3.1) | `test_msal_recommends_form_post_over_query` |

**Consequence: the earlier assumption in this section was wrong.** MSAL no longer
checks issuer, audience or expiry, so the EntraProvider must validate the ID token
itself. OpenID Connect Core §3.1.3.7 still allows skipping the *signature* when the
token comes straight from the token endpoint over TLS, but every other check
(issuer, audience, expiry, nonce) remains the client's job.

### 5.1 Who checks what

| Check | Done by | Failure |
|---|---|---|
| `state` matches the server-side flow (login CSRF) | **MSAL** | `ValueError` |
| PKCE (S256 challenge, verifier on redemption) | **MSAL** (+ Entra) | Entra refuses the code |
| Code redeemed with our client credential (certificate assertion) | **MSAL** (+ Entra) | `{"error": ...}` returned |
| `nonce` = SHA-256 of the flow's nonce | **MSAL**, and again by the **app** (defence in depth, constant-time compare) | `RuntimeError` / rejection `nonce` |
| `auth_time` present when `max_age` is used | **MSAL** | `RuntimeError` |
| Error redirect (user cancelled, consent refused) | **App**: MSAL returns it, does not raise | rejection, generic page |
| Token signature, against Microsoft's current signing keys | **App** (PyJWT) | `signature` / `signing_key` |
| Algorithm is exactly `RS256` (no `none`, no HMAC key confusion) | **App** (header check + PyJWT `algorithms=`) | `algorithm` |
| `iss` = `https://login.microsoftonline.com/<tenant-id>/v2.0` exactly | **App** (PyJWT) | `issuer` |
| `aud` = our client ID, as a single value | **App** (PyJWT, `strict_aud`) | `audience` |
| `exp`, `nbf`, `iat` with 120 s leeway | **App** (PyJWT) | `expired` / `not_yet_valid` |
| Required claims present: `iss aud exp iat nbf sub oid tid nonce` | **App** (PyJWT `require`) | `missing_claim` |
| `tid` = our tenant (even if `iss` matched) | **App** | `tenant` |
| `ver` = `2.0` (v2 endpoint tokens only) | **App** | `version` |
| At least one **known** app role (`ExamSchedule.Staff` / `.Admin`, exact case); unknown roles dropped | **App** | `no_role` |
| OpenID metadata is for our tenant; `jwks_uri` is HTTPS on `login.microsoftonline.com` | **App** | `metadata` |

### 5.2 Library recommendation (D10a): PyJWT

| Option | Assessment |
|---|---|
| **PyJWT 2.x** (`PyJWT[crypto]`) | **Recommended.** Actively maintained (5 releases in 2026; 2.15.1 on 2026-09-28). Already installed as MSAL's own dependency, so it adds no new supply-chain surface. Provides everything needed: `PyJWKClient` (fetches and caches Microsoft's keys, refreshes once for an unknown key ID with a 30 s cooldown, refuses HTTP redirects), `algorithms=` allow-list, `issuer`, `audience` with `strict_aud`, `leeway`, `require`, minimum key length. The cryptography itself is done by the `cryptography` package. |
| Authlib / joserfc | Maintained and capable, but a second JOSE stack beside the one MSAL already brings. |
| jwcrypto | Maintained, but lower level: more of the claim checking would be our own code. |
| python-jose | Not recommended: weaker maintenance history. |

Pinned in the `entra` extra as `PyJWT[crypto]>=2.15.1,<3.0`, declared explicitly because
our code will import it directly.

### 5.3 Microsoft metadata and signing keys

1. When Entra sign-in is enabled, fetch the tenant's OpenID metadata over HTTPS:
   `https://login.microsoftonline.com/<tenant-id>/v2.0/.well-known/openid-configuration`.
2. Accept it only if `issuer` is exactly our tenant's v2 issuer and `jwks_uri` is HTTPS
   on `login.microsoftonline.com`; otherwise refuse to enable Entra sign-in.
3. Give `jwks_uri` to one long-lived `PyJWKClient` (key set cached 300 s; an unknown
   key ID triggers one refresh, at most every 30 s). Public keys only: nothing secret.
4. Key rotation: a key published seconds after our last fetch is refused until the
   30 s cooldown passes, then accepted. This **fails closed** (the user tries again);
   it is the price of not letting forged key IDs trigger constant refetching.
5. If the key endpoint is unreachable, sign-in fails closed. Existing sessions and the
   kiosk are unaffected.
6. If IT ever enables claims mapping with app-specific signing keys, the `jwks_uri` needs
   `?appid=<client-id>` (IT question, §10).

### 5.4 Order of operations in the callback (D11)

```
1. Look up the single-use flow record by the flow cookie  -> missing / expired: fail
2. MSAL acquire_token_by_auth_code_flow                    -> ValueError, RuntimeError
                                                              or {"error"}: fail
3. Validate result["id_token"] (§5.1-§5.3)                 -> any rejection: fail
4. Role check: at least one known role                     -> fail
5. ONLY NOW: end any old session, create a new one (SessionStore), set the cookie
6. Discard the token response, the MSAL application and cache, and the flow record
```

Every failure: the same generic "Sign-in did not complete" page, the flow record
deleted, an audit event `sign_in_denied` with the rejection reason code (never the
token, the code, claim values or student data), and **no session and no cookie**. The
raw token is never logged, stored, or sent to the browser.

### 5.5 Test strategy

| Layer | File | What it proves |
|---|---|---|
| MSAL behaviour | `tests/test_msal_behaviour.py` (18 tests) | What MSAL does and does not check; fails if an upgrade changes it |
| ID token validation | `tests/test_id_token_validation.py` (51 tests) | The validation **specification**. A valid token yields only the verified identity. Rejected: invalid signature, tampered payload, unknown key (without a refetch storm), unreachable key endpoint, `alg=none`, HS256 key confusion, malformed tokens, other tenant (by issuer and by `tid`), `common` / `organizations` / v1 / foreign issuers, wrong or multi-value audience, v1 token, expired, future-dated, each missing required claim, nonce mismatch, every form of missing or unknown role, untrusted metadata. Accepted: small clock skew, a rotated key after the cooldown; keys cached between sign-ins |
| Provider (step 4) | to be written | Every failure in §5.4 creates **no session and no cookie**; success rotates the session ID; tokens never appear in responses, logs or audit events |

All offline: fake HTTP for MSAL, a fake JWKS endpoint for PyJWT (its real caching and
cooldown logic still run), keys generated per run, fake tenant and client IDs. The
file's `reference_validate` is the executable specification, not application code;
step 4 replaces it with the real module and the same tests must pass unchanged.

**Rules for the EntraProvider (step 4), from these findings:**

1. `exclude_scopes=["offline_access"]`: no refresh token is ever requested.
2. Never keep tokens: use a fresh, throw-away token cache for each sign-in (e.g. a new
   `ConfidentialClientApplication` per callback, sharing only an HTTP discovery cache),
   so no user's tokens survive in memory and a failed nonce check leaves nothing behind.
3. Treat `ValueError` (state), `RuntimeError` (nonce / auth_time), a returned
   `{"error": ...}` and every validation rejection the same way (§5.4).
4. Validate the ID token per §5.1-§5.3 **before** creating a session (D11); then
   discard it.
5. Single-tenant authority URL only; TLS verification never disabled.

**Response mode stays `query` (accepted, documented).** `form_post` would make Entra's
return a cross-site POST: the `SameSite=Lax` flow cookie would not be sent, our origin
check would refuse it, and `SameSite=None` requires `Secure` cookies, which plain-HTTP
loopback cannot set. Mitigations for the code in the URL: single-use code, PKCE,
confidential client, `Referrer-Policy: no-referrer` (already on every response), and
the callback immediately redirects away. Revisit if the portal ever moves to HTTPS.

## 6. Sign-in prompt (`select_account`)

- `prompt=select_account` shows the Microsoft account picker so a staff member can
  choose (or add) their own account on a shared workstation.
- **It does not guarantee fresh authentication.** If a valid Microsoft sign-in session
  already exists in that browser profile (for example after our 30-minute idle timeout,
  which does not sign the browser out of Microsoft), picking that account can complete
  sign-in without a password or MFA prompt.
- Ways to require fresh authentication, for IT to choose (**Pending IT**):
  `prompt=login` on every sign-in; `max_age` (MSAL then validates `auth_time`); or a
  Conditional Access **sign-in frequency** policy (preferred: enforced by Entra, not by
  our code). Separate Windows accounts per person also isolate browser sign-in state.

## 7. Workbook download (pending operational decision)

| Item | Today | Status |
|---|---|---|
| `Permission.DOWNLOAD` | Staff and Admin | **Unchanged** (D2) |
| Dependency | Staff correction workflow: download active workbook -> edit in Excel -> upload as new draft (`staff-portal/src/app/page.tsx`) | Documented |
| Proposal | Restrict to Admin by default | **Pending manager** approval |

If approved later, the change touches: `ROLE_PERMISSIONS` in
`backend/app/publishing/auth.py`, the role comment in `backend/app/admin/routes.py`, the
test `test_download_active_workbook_is_protected_and_exact`, the staff instructions on
the portal dashboard, and requirements.md §8. The manager must also confirm how Staff
correct a published schedule without the download (source-system export, or via an
Admin). Downloaded files remain in the user's Downloads folder on the shared laptop:
see risk R7.

## 8. Risks: confidential client on a shared local workstation

| # | Risk | Mitigation |
|---|---|---|
| R1 | **App credential on the device.** Anyone with local admin rights, or a thief past disk encryption, could use the certificate to act as the app. | Grant **only** delegated `openid profile` and **no application permissions**, so the credential alone reaches no data. Certificate preferred over a secret; private-key file in a folder readable only by the staff service account (MSAL Python loads a key file, not the Windows certificate store); short expiry; BitLocker; the kiosk account cannot read it. **Pending IT.** |
| R2 | **Loopback is reachable by every local user**, including the student account. | Entra sign-in with **"Assignment required"** is the real gate; Edge URL blocklist for the staff port in the student profile is a second layer. **Pending IT.** |
| R3 | **Browser sign-in residue.** Microsoft's own cookies persist in the Edge profile; `select_account` can reuse them (§6). | Separate Windows accounts for students and each staff member; Entra sign-out on logout; idle timeout; IT disables "Stay signed in?"; sign-in frequency policy. **Pending IT.** |
| R4 | **Plain HTTP on loopback.** The authorization code arrives over HTTP; another local program could bind the port first and imitate the portal. | A stolen code is useless without the client credential and PKCE verifier. Run the staff backend as a service started at boot; firewall blocks inbound access. `Secure` cookie flag not possible (accepted gap). |
| R5 | **`localhost` vs `127.0.0.1`.** Entra redirects to the registered host; if staff started on the other one, the flow cookie is missing and sign-in fails. | Redirect to the one registered host before starting sign-in. Which form the tenant allows is **Pending IT**. |
| R6 | **Login CSRF / session fixation.** | `state`, `nonce` and PKCE via MSAL; single-use flow record; new session ID at sign-in. |
| R7 | **Student data left on the laptop** by workbook downloads. | §7 decision; guidance on where downloads may be kept and when they are deleted. **Pending privacy / manager.** |
| R8 | **Tokens or codes in logs.** | Never log the code, tokens or full callback URL; `msal` logger at WARNING or above; audit records hold `oid` and display name only. |
| R9 | **Clock drift** makes expiry/`nbf` checks fail. | Windows time synchronisation (IT standard). |
| R10 | **Entra or network outage** blocks staff sign-in. | The kiosk keeps serving the last published schedule. The local CLI (authorised by folder permissions) is the fallback for publishing. **Pending IT** approval as break-glass. |
| R11 | **Roles go stale** for up to 8 h after removal. | Absolute lifetime of 8 h; IT may shorten it. |
| R12 | **Trusting an unvalidated ID token** (MSAL 1.39.0 only decodes it). | D10a + D11: PyJWT validation of signature and claims before any session; specification tests. |
| R13 | **Signing-key endpoint unreachable, or a key rotated within 30 s of a fetch.** | Fails closed (sign-in refused; a retry works); kiosk and existing sessions unaffected. |

## 9. Configuration (implemented)

| Setting | Purpose | Example / default | Secret? |
|---|---|---|---|
| `KIOSK_ADMIN_AUTH` | `none` \| `development` \| `entra` | `none` (default, refuse all) | No |
| `KIOSK_ENTRA_TENANT_ID` | Single-tenant authority: a GUID (`common`, `organizations`, domains refused) | (from IT) | No |
| `KIOSK_ENTRA_CLIENT_ID` | Application (client) ID: a GUID | (from IT) | No |
| `KIOSK_ENTRA_REDIRECT_URI` | Must exactly match the registration; loopback, portal port, `/api/v1/auth/callback` | `http://localhost:8100/api/v1/auth/callback` | No |
| `KIOSK_ENTRA_CERT_FILE` | One PEM: unencrypted private key + its certificate. Absolute path **outside** the project. | `C:/ProgramData/TestCentre/entra/staff-portal.pem` | **Yes**, file ACL-protected |
| `KIOSK_ENTRA_CLIENT_SECRET` | Fallback credential (exactly one of the two) | (from IT) | **Yes**; never in Git; hidden from logs and `repr` |
| `KIOSK_ENTRA_PROMPT` | `select_account` or `login` | `select_account` | No |
| `KIOSK_ENTRA_ADMIN_ROLE` | Entra app-role value meaning Admin | `ExamSchedule.Admin` | No |
| `KIOSK_ENTRA_OPERATOR_ROLE` | Entra app-role value meaning Operator | `ExamSchedule.Staff` | No |
| `KIOSK_ENTRA_POST_LOGOUT_REDIRECT_URI` | Optional; must be registered; loopback, portal port | `http://localhost:8100/sign-in/` | No |
| `KIOSK_STAFF_IDLE_MINUTES` | Idle timeout | `30` | No |
| `KIOSK_STAFF_MAX_SESSION_HOURS` | Absolute lifetime | `8` | No |

The planned `KIOSK_ENTRA_CERT_THUMBPRINT` was dropped: MSAL computes the SHA-256
thumbprint from the certificate in the file. The server refuses to start with `entra` if
any required setting is missing or the credential cannot be used (`check_entra_ready`).
No credential is ever stored in the repository, in `.env` committed to Git, in Excel, or
in the browser. Install the libraries with `pip install -e ".[entra]"` in `backend/`.

## 10. Requirements from Ontario Tech IT (all **Pending IT** unless noted)

| Area | Request |
|---|---|
| App registration | Single tenant; **Web** platform; redirect URI on loopback (confirm that tenant policy allows `http://localhost`, and which host form); optional front-channel logout URL; a test registration (or test tenant) for development. |
| Credential | Certificate credential (preferred): who issues it, validity period, rotation owner, where the key file lives and which account may read it. MSAL Python needs the private key as a **PEM or PFX file** (it cannot read the Windows certificate store), plus the registered thumbprint (SHA-256 accepted). Fallback: client secret with an expiry of at most 6–12 months. |
| API permissions | Delegated `openid`, `profile` only. No `User.Read`, no `offline_access`, **no application permissions**. Confirm whether admin consent is required. |
| App roles | `ExamSchedule.Staff` and `ExamSchedule.Admin` defined on the registration (exact spelling and case: the app ignores any other value); enterprise app **"Assignment required = Yes"**; assignment through security groups; named role owner; periodic access review. |
| Token configuration | ID tokens from the **v2.0** endpoint (`ver` = `2.0`); `roles` emitted in the ID token; **no claims mapping / app-specific signing keys** (otherwise the key URL needs `?appid=`, §5.3). |
| Conditional Access | MFA for this app; sign-in frequency (fresh-authentication requirement, §6); device-compliance requirement if required; whether `select_account` is acceptable. |
| Browser / account policy | Disable "Stay signed in?" if possible; separate Windows accounts for students and staff. |
| Session values | Confirm or shorten 30-minute idle / 8-hour absolute. |
| Network | Outbound HTTPS from the laptop to `login.microsoftonline.com`, including the tenant's signing-key endpoint (`/discovery/v2.0/keys`), and proxy settings if any. **Does the Test Centre network inspect TLS?** (affects D10a: signature checking matters more if it does). |
| Laptop | Student account: standard user, Edge kiosk / assigned access, URL blocklist for the staff port. BitLocker, Defender, firewall (no inbound 8000/8100), screen lock, time sync, service accounts for the kiosk and staff processes, folder ACLs from [publishing.md](publishing.md). |
| Continuity | Approval of the local CLI as break-glass publishing when Entra is unavailable. |
| Data and policy | Use of real student data (**Pending privacy**: FIPPA review); student-number-only lookup; audit and application log retention; where downloaded workbooks may be stored (**Pending manager / privacy**). |

## 11. Implementation steps (after this plan is reviewed)

1. ✅ **Done 2026-12-01. Session hardening** (provider-independent, no new package): shared `SessionStore`
   with idle and absolute expiry, ID rotation, expiry fields in `/auth/session`, settings
   for both limits; fake-clock tests.
2. ✅ **Done 2026-12-01. Portal session UX**: idle warning (2 min before), "Stay signed in"
   (one authenticated request, capped by the server at the 8-hour limit), one 401 path
   for the whole portal, "session has ended" message, expired cookies deleted by the
   server, failed CSRF no longer refreshes the idle deadline.
3. ✅ **Done 2026-12-01. MSAL verification**: msal 1.39.0 pinned (`msal>=1.39.0,<2.0`,
   optional `entra` extra, backend `.venv` only); behaviour recorded in §5 by 18 offline
   characterization tests. Finding: ID token validation is the app's job (D10a).
3a. ✅ **Done 2026-12-01. Validation design**: MSAL/app responsibility split (§5.1),
   PyJWT recommended and pinned (§5.2), metadata and keys (§5.3), callback order
   (§5.4), 51 offline specification tests (§5.5).
4. ✅ **Done 2026-12-03 (Phase 9). `EntraProvider`** behind `KIOSK_ADMIN_AUTH=entra`:
   settings validation, metadata + `PyJWKClient`, login, callback (§5.4), logout;
   `reference_validate` moved to `app/admin/entra_tokens.py` and the 51 specification
   tests run against it unchanged; MSAL behind the `OidcClient` protocol; 68 provider
   tests including "no failure creates a session" for every failure path.
5. ✅ **Done (partly)**: audit events `sign_in`, `sign_in_denied` (reason code only),
   `sign_out`. `session_expired` is not recorded (expiry is detected lazily; not needed
   for the gate).
6. ✅ **Done. Portal sign-in page**: shows what the server offers (`/auth/options`):
   "Sign in with Microsoft", dev identities only in development, or "not configured".
7. **Verification**: offline checks done (below). Real Entra sign-in only against an
   IT-approved **test** registration, with synthetic data (§13).
8. **Hand-over**: IT runbook (registration values, certificate rotation, settings).

Gate: steps 4–7 against Entra require the IT items above. Real student data requires
the privacy approval. The workbook-download restriction requires the manager decision.

## 12. Optional future considerations (out of current scope)

- **SharePoint / Microsoft Graph** storage with the kiosk pulling published schedules
  (would need Graph `Sites.Selected`, a kiosk certificate and outbound sync).
- **Hosted staff server** in a university-approved environment, so staff do not use the
  Test Centre laptop. That would require HTTPS, `Secure` cookies, and revisiting the
  loopback-only rules.

## Sources

- MSAL Python API reference: <https://msal-python.readthedocs.io/en/latest/>
- MSAL Python discussion of ID token validation:
  <https://github.com/AzureAD/microsoft-authentication-library-for-python/issues/147>
- OpenID Connect Core 1.0, §3.1.3.7 ID Token Validation:
  <https://openid.net/specs/openid-connect-core-1_0.html#IDTokenValidation>


## 13. What remains for a real Microsoft sign-in test

Everything below needs Ontario Tech IT (or an IT-approved test tenant). None of it can be
done or verified offline, and no tenant ID, client ID or credential has been invented.

1. **Test app registration** (single tenant, Web platform) with redirect URI
   `http://localhost:8100/api/v1/auth/callback` (confirm `localhost` vs `127.0.0.1`,
   risk R5), delegated `openid profile` only, ID tokens from v2.0 with `roles` emitted,
   no claims mapping, "Assignment required = Yes".
2. **App roles** created with the values in `KIOSK_ENTRA_ADMIN_ROLE` /
   `KIOSK_ENTRA_OPERATOR_ROLE`, and two **test accounts** assigned (one Admin, one
   Operator) plus one account with **no** assignment (must be refused).
3. **Credential**: a certificate PEM (key + certificate) placed outside the project with
   folder permissions limited to the staff service account; or a short-lived secret.
4. `pip install -e ".[entra]"` in `backend/` on the laptop, settings in `backend/.env`,
   then `python -m app.admin.entra check` must print `OK`.
5. **Network**: outbound HTTPS to `login.microsoftonline.com` (metadata, signing keys,
   token endpoint); confirm whether TLS inspection is in place (§10).
6. **Manual checks, synthetic data only**: Admin can publish; Operator cannot publish or
   roll back (403); unassigned account sees "Sign-in did not complete" and an
   `sign_in_denied` / `no_role` audit entry; cancelling at Microsoft is refused;
   idle timeout and 8-hour limit; logout reaches Microsoft's sign-out page;
   `logs/staff.log` contains no `code=` values and no tokens; MFA / Conditional Access
   behave as IT intends.
7. Only after privacy approval: real student data.
