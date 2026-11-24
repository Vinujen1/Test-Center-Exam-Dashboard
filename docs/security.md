# Security & Privacy

_Last updated: Phase 2._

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

## Known gaps (accepted for now)

- CSP allows `'unsafe-inline'` scripts because Next.js static export inlines bootstrap
  scripts. Low risk (no user-supplied HTML is rendered). Revisit with hashes in Phase 8.
- Loopback traffic is plain HTTP. It never leaves the machine; HTTPS is required for
  every off-machine connection (SharePoint/Graph, Phase 7).
- Uvicorn access logs record request paths. Paths never contain student data because
  the lookup is a POST body (verified, Phase 3).
- Application INFO logs are emitted since Phase 6 (`python -m app` configures logging);
  log retention and rotation are still a Phase 9 decision.
- Publishing authority today = Windows write access to `data/publish` (see
  [publishing.md](publishing.md) for ACLs). Entra roles replace this in Phase 7B.
- Schedule copies in `data/publish` are not encrypted by the app; BitLocker (Phase 9).
- Rate-limit state is in memory and resets on restart (acceptable: one supervised kiosk).
- No explicit request-body size cap yet; input is bounded by the model (32 chars) and
  loopback-only exposure. Revisit in Phase 8.
- The repository's parent folder (`C:\Users\User`) contains a separate, empty Git
  repository. It is intentionally left untouched; this project has its own repo.

## Requires university IT / policy approval

- Approval of student-number-only lookup for real records (until then: synthetic data only)
- A university-approved hosting environment for the staff portal and admin API
  (separate from the kiosk; the kiosk's loopback server is never exposed)
- Entra app registration with app roles `ExamSchedule.Staff` and `ExamSchedule.Admin`,
  role assignment process, and a Conditional Access policy enforcing MFA
- Privacy review (Ontario FIPPA) of the displayed fields fixed in
  [requirements.md](requirements.md) §4
- Entra ID app registration and staff roles; SharePoint site and permissions
- Graph `Sites.Selected` permission and a kiosk certificate
- Kiosk PC: Assigned Access, Edge kiosk policy, BitLocker, Defender, firewall,
  least-privilege service account
- Log retention policy; Ontario Tech logo and brand use
