# Security & Privacy

_Last updated: 2026-12-01 (Phase 7B steps 1-2: staff session hardening and expiry UI; plan in [authentication.md](authentication.md))._

## Implemented controls

| Control | Where | Verified by |
|---|---|---|
| Server binds to loopback only; non-loopback host rejected at startup | `app/config.py` | `tests/test_config.py`; netstat check in Phase 1 |
| Host-header allow-list (DNS-rebinding defence) | `TrustedHostMiddleware` in `app/main.py` | `tests/test_security_headers.py` |
| CSP: same-origin only, no framing, no plugins | `app/security/headers.py` | header tests + real-browser check |
| `Cache-Control: no-store` on all `/api` responses | `app/security/headers.py` | `tests/test_health.py` |
| No `Server` header; `X-Forwarded-*` never trusted | `app/__main__.py` | manual curl check |
| API docs disabled in production | `app/main.py` | `tests/test_health.py` |
| Static files cannot escape the build directory | Starlette `StaticFiles` | `tests/test_static_frontend.py` |
| Frontend validates API responses at runtime | `frontend/src/lib/api.ts` | `api.test.ts` |
| No browser storage used | frontend | `SystemStatus.test.tsx`; real-browser check |
| Spreadsheets, CSVs, `data/`, `.env`, reference screenshots never committed | `.gitignore` | `git check-ignore` |
| Synthetic IDs in reserved range 999xxxxxx; accommodation is a sentinel only | `devtools/synthetic_schedule.py` | `tests/test_synthetic_schedule.py` |
| Workbook XML parsed via `defusedxml` (entity-expansion attacks) | `pyproject.toml` dependency | `test_xml_hardening_is_active` |
| `.xlsx` only, 10 MB cap, zip-bomb ratio check, macro-bearing files rejected | `app/schedule/parser.py` | `tests/test_schedule_parser.py` |
| File read once into memory: no validate-then-load race, no Windows file lock | `read_schedule_bytes` | store/parser tests |
| Column allow-list: names, accommodation, faculty, comments never leave the parser | `REQUIRED_COLUMNS`, `models.py` | `test_sensitive_values_never_reach_the_parsed_schedule` |
| Seats/workstations discarded; only room references kept | `interpret_location` | `test_schedule_normalize.py` |
| Row issues, logs and CLI report carry counts/codes/column names, never cell values | `RowIssue`, `store.py`, `__main__.py` | `test_issues_contain_no_cell_values`, `test_load_logs_no_student_numbers` |
| Invalid file never replaces the active schedule (last known good) | `ScheduleStore.load` | `test_rejected_file_keeps_last_known_good` |
| Contradictory records never guessed: kept, flagged `needs_staff` | `_build_index`, `_parse_row` | conflict / overlap / end-before-start tests |
| Lookup is POST with a JSON body: student number never in URLs or access logs | `api/lookup.py` | `test_get_is_not_allowed`; live server log check |
| Strict input: JSON string, ≤ 32 chars, extra fields forbidden, nine ASCII digits | `LookupRequest` | `test_invalid_input_is_422_with_generic_message` |
| 422 body is a fixed sentence; submitted value never echoed | `_validation_error_handler` | same |
| Response allow-list: no name, seat, accommodation, faculty, comments, other students | `LookupResponse`, `response_model` | `test_response_never_contains_sensitive_or_other_students_data` |
| Rate limit: 30 lookups per rolling 60 s for the whole kiosk (found, not found and invalid all count); `Retry-After`; no failed-lookup lockout; refusals logged without student data | `security/rate_limit.py`, `enforce_lookup_rate_limit` | `test_rate_limit.py`, `test_wrong_numbers_never_lock_a_student_out`, 429 API tests |
| Non-JSON (`text/plain`, cross-site form) bodies rejected | FastAPI body parsing | `test_non_json_body_is_rejected` |
| No student numbers in application logs | `lookup_student` | `test_student_numbers_never_logged` |
| No schedule -> 503 instead of an empty "not found" for everyone | `lookup_student` | `test_no_schedule_loaded_is_503` |
| **Phase 4** UI: student data only in React memory; never storage, URL, history or console | `KioskApp`, `useStudentLookup` | `KioskApp.test.tsx` privacy test; real-browser check |
| 60 s inactivity reset (monotonic clock), Back to Check-In, reset on `pagehide` (bfcache) | `useInactivityTimer`, `KioskApp` | session-clearing tests; live 60 s browser check |
| Stale responses never shown (generation counter + abort + 10 s timeout) | `useStudentLookup` | stale-response test |
| API responses validated at runtime; unknown fields dropped; mismatched student number rejected | `lib/api.ts` | `api.test.ts` |
| Input restricted to nine ASCII digits; no autocomplete; touch keyboard suppressed | `StudentNumberInput`, `studentNumber.ts` | `studentNumber.test.ts` |
| **Phase 5** No invented locations: unverified/unknown aliases never resolve | `lib/map/resolve.ts` | `map.test.ts` |
| Arrows only for routes whose every edge and door are verified on site | `lib/map/navigation.ts` | `map.test.ts` |
| Staff review mode is a build-time constant, default off (inlined, no runtime switch) | `next.config.ts`, `lib/map/config.ts` | bundle inspection |
| **Phase 6** Sources only from `data/incoming/`; `..`, absolute paths, symlink escapes, lock files, non-.xlsx refused | `publishing/paths.py` | path-security tests |
| Ids validated by strict pattern before any filesystem use | `check_id` | `test_ids_are_validated_before_touching_the_filesystem` |
| Validation never publishes; publish/rollback explicit, permission-checked, reason checked for student numbers | `publishing/service.py`, `auth.py` | authorisation + reason tests |
| Versions immutable and SHA-256 verified on every use; tampered files never go live | `service.py`, `watcher.py`, `ScheduleStore.load(expected_sha256)` | tamper tests |
| Atomic pointer replace, staged directory renames, cross-process lock | `fsutil.py`, `lock.py` | crash, race and concurrency tests (10x repeated) |
| Metadata strictly validated (`extra=forbid`); damage detected, never trusted | `publishing/models.py` | damaged-metadata tests |
| No student data in metadata, audit log, CLI output or kiosk log | whole package | privacy tests; live log check |
| Kiosk only reads `data/publish`; no publishing API routes | `main.py`, `watcher.py` | `test_kiosk_api_exposes_no_publishing_endpoints` |
| Student number canonicalised by one rule (ASCII `[0-9]{9}` only) | `normalize_student_number` | `test_schedule_normalize.py` |
| **Phase 7A** Staff app is a separate process/port; kiosk has no staff routes | `app/admin/main.py` | `test_admin.py` |
| Staff sign-in fails closed: default provider refuses every request (503); test identities only with `KIOSK_ENV=development` | `admin/auth.py`, `config.py` | `test_default_configuration_refuses_every_staff_request`, `test_development_sign_in_is_refused_outside_development` |
| **Phase 7B step 1** Server-side sessions (any sign-in provider): new 256-bit random ID at every sign-in (any earlier session in that browser is ended: no session fixation); only SHA-256 of the ID stored; HttpOnly + SameSite=Strict cookie | `admin/sessions.py` `SessionStore`, `DevSessionProvider` | `test_sessions.py`, `test_sign_in_rotates_the_session_id`, `test_planted_session_id_is_never_promoted` |
| 30-minute idle timeout and 8-hour absolute lifetime, checked on the server for every authenticated request; activity never extends the absolute limit; monotonic clock that keeps counting during sleep; expired sessions refused AND deleted; values configurable within safe bounds (`KIOSK_STAFF_IDLE_MINUTES` 1-120, `KIOSK_STAFF_MAX_SESSION_HOURS` 1-12, idle <= absolute) | `SessionStore`, `config.py` | `test_sessions.py`; `test_session_expires_after_30_minutes_idle`, `test_session_ends_after_8_hours_despite_continuous_activity` |
| Session API reports remaining lifetime as whole seconds (never timestamps) | `SessionOut` | `test_valid_dev_login_reports_session_expiry` |
| **Phase 7B step 2** A request that fails CSRF does not refresh the idle deadline (session checked, then CSRF, then activity recorded) | `current_principal`, `SessionStore.peek` | `test_failed_csrf_does_not_extend_the_idle_deadline`, `test_peek_validates_without_recording_activity` |
| Expired or unknown session cookies are deleted by the server (401 + `Set-Cookie` max-age=0, same attributes); logout deletes it too | `_not_signed_in`, `logout` | `test_expired_session_cookie_is_cleared`, `test_unknown_session_cookie_is_cleared`, `test_logout_clears_the_cookie`; live browser check |
| Portal warns 2 minutes before the idle deadline; "Stay signed in" is one authenticated request (server caps it at the 8-hour limit); at the 8-hour limit only "Sign out now" / "OK" are offered | `SessionExpiryWarning`, `SessionProvider` | `SessionExpiry.test.tsx`; `test_stay_signed_in_refreshes_idle_but_cannot_pass_the_absolute_limit`; live browser check |
| Session end (local deadline, any 401 from any API call incl. workbook download, sign-out) clears the CSRF token and unmounts every protected screen's data; user lands on sign-in with a "session has ended" message | `api.ts` session listener, `SessionProvider`, `PortalShell`, sign-in page | `SessionExpiry.test.tsx`, `api.test.ts`, `SignInPage.test.tsx`; live browser check |
| CSRF token on every state-changing staff request; Origin / `Sec-Fetch-Site` check; body-size limits | `current_principal`, `request_guards.py` | `test_admin.py` |
| Roles assigned by the server; `require(Permission)` on every data endpoint; refusals audited | `admin/routes.py`, `publishing/auth.py` | `test_admin.py`, `test_excel_management.py` |

| **Trusted-folder automatic import** is opt-in (`KIOSK_AUTO_IMPORT_DATED_FOLDERS`, default off) and logs a warning when on; undated files always stay on the Admin draft workflow | `config.py`, `admin/main.py`, `importer.py` | `test_dated_folders_are_ignored_unless_enabled`, `test_folder_watcher_publishes_dated_files_once_and_drafts_root_files` |
| Automatic import never overwrites: a conflicting record rejects the whole file; invalid files change nothing; every change is a new immutable, rollback-able version through the normal publish path | `publishing/autoimport.py` | `test_auto_import.py` (24 tests, incl. a mutation check of the conflict rule) |
| A dated schedule is served by the kiosk only on its own date (withdrawn at midnight without the staff app) | `watcher.py` | `test_kiosk_stops_serving_a_dated_schedule_when_its_day_is_over` |

## Planned controls (Phase 7B, not implemented)

Design and status labels: [authentication.md](authentication.md).

| Control | Status |
|---|---|
| Server-side Microsoft sign-in (OIDC code flow + PKCE, MSAL Python, confidential client); no Microsoft token ever in browser JavaScript, storage or URLs | Decided; Entra use **pending IT** |
| ID token validated by the app with PyJWT before any session (MSAL 1.39.0 only decodes it): signature against Microsoft's published keys, `RS256` only, exact v2 issuer for our tenant, single audience = our client ID, `exp`/`nbf`/`iat` (120 s leeway), required claims, `tid`, `ver`, nonce, at least one known role; metadata and key URL checked; no custom cryptography | Design + 51 specification tests done (authentication.md §5); PyJWT recommendation **pending review**; implementation in step 4 |
| No staff session or cookie until every sign-in check has passed; every failure handled identically and audited by reason code only | Decided (authentication.md §5.4) |
| Staff session limits, rotation and expiry handling | **Implemented** (steps 1-2, see above); values may be shortened by IT |
| Single-use, short-lived Microsoft sign-in flow record | Decided (step 4) |
| Logout ends the app session and the Microsoft session in that browser | Decided |
| `prompt=select_account` (does **not** guarantee fresh authentication; see authentication.md §6) | Decided; **pending IT** |
| Audit events `sign_in`, `sign_in_denied`, `sign_out`, `session_expired` (no tokens, codes or student data) | Decided |
| Restrict full-workbook download to Admin | **Pending manager** decision; Staff keep it today |

## Known gaps (accepted for now)

- **Automatic import (when enabled) moves publishing authority to the Windows folder
  permissions on `data\incoming`**: no Admin reviews a dated file before students see
  it. Accepted only with IT-restricted ACLs and institutional approval (both pending);
  the setting is off by default.
- Dated schedules use the computer's local date. A wrong system clock or time zone would
  show the wrong day's schedule (Windows time sync is an IT requirement).

- The portal's countdown is a local estimate that errs early (timed from when each
  request was sent). The server alone decides; an early local expiry only signs the user
  out slightly sooner.
- Staff sessions are kept in memory: a restart of the staff app signs everyone out
  (fails closed). There is no cap on concurrent sessions; memory is bounded by the
  expiry limits and the sweep on every sign-in.
- Sign-in, sign-out and expiry are not yet written to the audit log (Phase 7B step 5;
  refused actions already are).

- CSP allows `'unsafe-inline'` scripts because Next.js static export inlines bootstrap
  scripts. Low risk (no user-supplied HTML is rendered). Revisit with hashes in Phase 8.
- Loopback traffic is plain HTTP. It never leaves the machine; every off-machine
  connection (Microsoft Entra sign-in, Phase 7B) uses HTTPS. Staff session cookies
  cannot carry the `Secure` flag on plain-HTTP loopback.
- The staff app's loopback port is reachable by every Windows account on the laptop,
  including the student account. Sign-in is the gate; an Edge URL blocklist for the
  student account is a second layer (pending IT).
- Staff (and Admin) can download the active workbook, which contains student data; the
  file stays in that user's Downloads folder. Restricting the download to Admin is a
  pending manager decision (authentication.md §7).
- Shared-workstation risks of the planned confidential client (credential on the
  device, browser sign-in residue, port squatting, host-name mismatch) are listed with
  mitigations in authentication.md §8.
- Uvicorn access logs record request paths. Paths never contain student data because
  the lookup is a POST body (verified, Phase 3).
- Application INFO logs are emitted since Phase 6 (`python -m app` configures logging);
  log retention and rotation are still a Phase 9 decision.
- Publishing authority for the CLI = Windows write access to `data/publish` (see
  [publishing.md](publishing.md) for ACLs). The staff portal uses roles; Entra app
  roles replace the test identities in Phase 7B. The CLI stays as the proposed
  break-glass path (pending IT).
- Schedule copies in `data/publish` are not encrypted by the app; BitLocker (Phase 9).
- Rate-limit state is in memory and resets on restart (acceptable: one supervised kiosk).
- No explicit request-body size cap yet; input is bounded by the model (32 chars) and
  loopback-only exposure. Revisit in Phase 8.
- The repository's parent folder (`C:\Users\User`) contains a separate, empty Git
  repository. It is intentionally left untouched; this project has its own repo.

## Requires university IT / policy approval (all pending)

None of these is approved. Until they are: Microsoft sign-in stays disabled and only
synthetic data is used. Full list with detail: [authentication.md](authentication.md) §10.

- **Privacy:** approval of student-number-only lookup for real records; privacy review
  (Ontario FIPPA) of the displayed fields fixed in [requirements.md](requirements.md) §4;
  where downloaded workbooks may be stored.
- **Entra app registration:** single tenant, Web platform, loopback redirect URI
  (`http://localhost` allowed? which host form?), test registration for development.
- **Application credential:** certificate (preferred) or short-lived secret; issuer,
  rotation owner, key-file location and access.
- **Permissions:** delegated `openid profile` only; no application permissions; admin
  consent if required.
- **App roles:** `ExamSchedule.Staff`, `ExamSchedule.Admin`; "Assignment required";
  group-based assignment; role owner and access review.
- **Conditional Access:** MFA; sign-in frequency / fresh-authentication requirement;
  device compliance; acceptance of `prompt=select_account`; session values
  (30 min idle / 8 h absolute proposed).
- **Laptop (university-managed, shared; requirements.md §9):** separate student and staff
  Windows accounts; Edge kiosk/assigned access and URL blocklist for the student account;
  BitLocker, Defender, firewall (no inbound 8000/8100), screen-lock and power policy,
  time sync, physical cable lock, least-privilege service accounts, folder ACLs.
- **Network:** outbound HTTPS to `login.microsoftonline.com`.
- **Continuity:** local CLI as break-glass publishing when Entra is unavailable.
- **Operational (manager):** whether to restrict full-workbook download to Admin.
- Log retention policy; Ontario Tech logo and brand use.
- *Future only, not requested now:* SharePoint site, Graph `Sites.Selected`, kiosk
  certificate, hosted staff environment.
