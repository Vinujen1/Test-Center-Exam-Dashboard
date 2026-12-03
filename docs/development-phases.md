# Development Phases

Each phase ends with a review and explicit approval before the next starts.
Nothing is committed or pushed automatically.
Requirements: [requirements.md](requirements.md).

## Roadmap (revised 2026-11-23)

| Phase | Scope | Status |
|---|---|---|
| 0 | System design & architecture | ✅ Approved (with refinements) |
| 1 | Project setup | ✅ Passed review (not committed) |
| 2 | Excel processing | ✅ Approved 2026-11-23 (with final refinements) |
| 3 | FastAPI student lookup | ✅ Approved (final rate limit: 30 / rolling 60 s, no lockouts) |
| 4 | Student kiosk interface | ✅ Approved 2026-11-23 |
| 5 | Interactive floor navigation | ✅ Approved 2026-11-23 (arrows stay off until on-site verification) |
| 6 | Secure Excel publishing: validation, drafts and previews, publishing, versioning, rollback | ✅ Implemented, awaiting review |
| 7A | Staff administration portal: dashboard UI, protected admin endpoints, upload and validation UI | ⏳ (local prototype, test-only auth) |
| 7B | Server-side Microsoft Entra sign-in for the staff portal (MSAL Python, confidential client), session hardening (30 min idle / 8 h absolute), app roles, audit events. Plan: [authentication.md](authentication.md) | 📝 Planned 2026-12-01, awaiting review. Session hardening can start; Entra sign-in **pending IT approval** |
| ~~7C~~ | ~~Microsoft 365 / SharePoint: approved storage, Microsoft Graph, schedule sync~~ | ➖ Out of scope 2026-12-01 (optional future consideration) |
| 8 | Security, privacy & integration testing (end-to-end verification, not first introduction) | ⏳ |
| 9 | Local deployment on a university-managed Windows laptop | ⏳ |

### Security in every phase

Security is built into each phase, not deferred to Phase 8:

| Phase | Security work inside the phase |
|---|---|
| 1 | Loopback binding, host allow-list, CSP and headers, secrets/data git-ignored |
| 2 | Hardened file intake, column allow-list, no values in logs, last-known-good swap |
| 3 | Input validation, rate limiting, POST + `no-store`, minimal response model |
| 4 | No browser storage, 60 s auto-clear, no student data in URLs |
| 5 | Verified-only room mappings; unverified -> "see staff" |
| 6 | Validation gate before publish, immutable versions, audited rollback |
| 7A | Separate app/boundary from the kiosk; deny-by-default role checks on every endpoint |
| 7B | Server-side sign-in (no tokens in the browser); ID token from the back channel only, with issuer/audience/expiry/nonce/tenant/role checks; session rotation, idle and absolute expiry; CSRF; app roles; MFA via Conditional Access (pending IT) |
| 8 | Threat-model review, privacy review, penetration-style and integration testing |
| 9 | Edge full-screen/kiosk policy, BitLocker, Defender, firewall, screen lock, cable lock, least-privilege account |

## Phase 0 refinements (approved)

1. ~~One published Excel schedule per exam day; the date is recorded in the publication
   manifest.~~ **Superseded 2026-11-23:** no exam date is required. The kiosk uses the
   currently active schedule; staff may optionally record an exam-day date as metadata.
2. Never assume room names or numbers correspond to physical locations without verification.
3. Synthetic student data only, until student-number-only lookup is approved for real
   records.
4. ~~Offline operation uses only a validated schedule approved for the current exam
   date.~~ **Superseded 2026-11-23:** offline operation uses only the active, *validated*
   schedule; no date check.
5. Do not modify the existing home-directory Git repository.
6. Sensitive Excel data never enters Git, application logs, or frontend bundles.
7. Local modular monolith for the kiosk; static Next.js export served by FastAPI.

## Scope decisions

- **2026-11-21: Seats are out of scope.** Only rooms/areas are shown or routed to.
  "Seat Number" is read only when it explicitly names a room (e.g. `SAS` + `Room 345`).
- **2026-11-23: Final kiosk requirements**: information kiosk only (no check-in), no
  exam-date column, student number only, limited display fields, verbatim messages.
- **2026-11-23: Record completeness.** Every row with a valid student number is kept;
  other fields are optional ("Not provided"). Unmatchable rows are reported separately.
  Duplicates/conflicts are flagged, never silently dropped. No percentage-based rejection.
- **2026-11-23: Phase 2 approved** with final refinements: zero valid student numbers
  -> reject; end before start -> keep start, end invalid, staff review; distinct
  same-course records kept and flagged; `Seat Number` header optional.
- **2026-11-23: Staff administration added** as a separate workflow and security
  boundary (Entra ID, two app roles, admin API). The kiosk's loopback server is never
  exposed to the network; the kiosk pulls published schedules.
- **2026-12-01: Phase 7B authentication decisions** (detail and status labels in
  [authentication.md](authentication.md) §1). *Project decisions, not IT approvals.*
  1. Keep `ExamSchedule.Staff` and `ExamSchedule.Admin`.
  2. Staff **keep** full-workbook download (the Excel correction workflow depends on
     it). Restricting it to Admin is **pending manager approval**.
  3. Local-only deployment, Excel publishing workflow, staff portal, authorization layer
     and audit log are kept. SharePoint / Graph and a hosted staff server leave the
     current scope (former Phase 7C) and stay optional future considerations. This
     supersedes "the kiosk pulls published schedules" above: the kiosk reads the local
     `data/publish` folder.
  4. Server-side Entra sign-in through FastAPI and **MSAL Python** (library approved;
     not installed until implementation), reusing `AuthProvider`, HttpOnly sessions,
     CSRF, permission checks and audit logging.
  5. No Microsoft token in browser JavaScript, storage or URLs.
  6. Proposed sessions: 30-minute idle, 8-hour absolute, rotation at sign-in, logout
     ends the app and Microsoft sessions.
  7. Student kiosk stays separate from staff authentication.
  8. `prompt=select_account` initially, subject to IT; it does not guarantee fresh
     authentication.
  9. No extra JWT library: the ID token is accepted only from MSAL's back-channel
     response (OIDC Core §3.1.3.7); app adds tenant/role checks; no custom cryptography.
     MSAL behaviour to be verified against the pinned version.
  10. **Pending Ontario Tech IT:** localhost redirect URI, application credential, API
      permissions, app-role assignment, MFA / Conditional Access, device and browser
      configuration. **Pending privacy review:** any real student data. Microsoft sign-in
      stays disabled until these are approved.

- **2026-12-01: Phase 7B step 3 (MSAL verification) done.** msal 1.39.0 pinned as the
  optional `entra` extra. Finding: since msal 1.38 the ID token is **not validated** by
  MSAL (only decoded); D10 ("no extra JWT library") is withdrawn.
- **2026-12-01: ID token validation design.** Who-checks-what split between MSAL and
  the app; **D10a** PyJWT recommended (pinned `>=2.15.1,<3.0` in the `entra` extra),
  **pending review**; **D11** no session until every check passes; 51 offline
  specification tests. Details: [authentication.md](authentication.md) §5.
- **2026-12-01: New requirement proposed: manual examination entry** (add / edit /
  remove records in the portal). Assessment and open decisions:
  [manual-entry.md](manual-entry.md). **Not approved for implementation**; open
  decisions include student names, per-record exam dates and record-level visibility.

- **2026-12-01: Trusted-folder automatic import (opt-in).** Workbooks in
  `data/incoming/YYYY-MM-DD/` are validated, combined into that exam day's schedule and
  published without an Admin; the folder name is the exam date (the export has no date
  column). Same-date files combine; a conflicting record rejects the whole file; future
  dates wait for their day; the kiosk serves a dated schedule only on its date. Files
  directly in `incoming/` keep the Admin draft workflow. `KIOSK_AUTO_IMPORT_DATED_FOLDERS`
  is **off by default** until IT restricts folder access and the institution approves.
  This changes the earlier rule "never publish automatically" **only** for that opt-in.

## Phase 1: definition of done

- [x] Project-local Git repository; `.gitignore` written before anything else
- [x] Backend scaffold: settings, app factory, security middleware, `GET /api/health`
- [x] Frontend scaffold: Next.js static export, brand tokens, health status component
- [x] Synthetic schedule generator mirroring the real export's quirks
- [x] Backend: pytest, ruff, ruff format, mypy --strict all pass
- [x] Frontend: vitest, eslint, tsc, `next build` all pass
- [x] Verified in a real browser served by FastAPI on 127.0.0.1:8000
- [ ] First commit (left to the developer; nothing is committed automatically)

## Phase 2: definition of done

- [x] Hardened file intake: `.xlsx` only, size cap, zip-bomb and macro checks,
      XML parsed via `defusedxml`, file read once into memory (no TOCTOU)
- [x] Header detection in the first 10 rows, by normalised name, allow-list only
- [x] Student numbers canonicalised to 9 ASCII digits (handles numeric/float cells)
- [x] Times normalised (time, datetime, Excel fraction, or text) and rounded to the minute
- [x] Location = Test Room as written + room reference from Seat Number *only* when it
      names a room; seat/workstation values discarded
- [x] Sensitive columns never read past the parser; issues carry no cell values
- [x] **Revision:** every valid-ID row kept; optional fields; unmatchable rows reported
      separately; issues grouped as unmatchable / incomplete / review
- [x] **Revision:** duplicates merged + flagged; same-course conflicts and overlaps kept
      + student flagged for staff; no percentage-based rejection
- [x] Rejection only for structural / unreadable / unsafe files, or zero matchable rows
- [x] Immutable in-memory index with atomic swap and active-file metadata for staff
- [x] `python -m app.schedule <file>` validation report, grouped by category
- [x] **Final refinements:** end-before-start keeps the start time; `Seat Number`
      header optional (duplicate still rejected)
- [x] pytest, ruff, ruff format, mypy --strict all pass
- [x] Approved by the developer 2026-11-23

## Phase 3: definition of done

- [x] `POST /api/v1/lookup` with Pydantic request model (strict string, extra fields
      forbidden, length-bounded, shared `normalize_student_number` rule)
- [x] Response model allow-lists student number, course code/title, `HH:MM` times,
      location `{area, room}`; nulls preserved; multiple exams ordered by start
- [x] Same response shape for found / not found; verbatim not-found message
- [x] `needs_staff` + see-staff message for conflicts, end-before-start, missing room
- [x] Generic 422 that never echoes input; 503 when no schedule; 405 for GET
- [x] Global rate limit: 30 lookups per rolling 60 s, `Retry-After`, counted before
      body validation. **Final (2026-11-23):** no failed-lookup lockout or cooldown
- [x] `Cache-Control: no-store` and security headers on every lookup response
      (200, 422, 429, 503)
- [x] No student numbers in application or access logs (verified on a live server)
- [x] Schedule loaded at startup from `KIOSK_SCHEDULE_PATH`; bad file -> server still
      starts, lookups 503
- [x] pytest (205), ruff, ruff format, mypy --strict all pass
- [x] Reviewed; Phase 4 authorised 2026-11-23

## Phase 4: definition of done

- [x] Welcome screen per `Front UI.png`: header, logo, keypad 0-9, Clear, Backspace,
      "Find My Exam", privacy note; ASCII-digits-only input; keyboard support
- [x] Results screen per `Final Exam Student Page.png`, without the student name:
      header with countdown, horizontal information band, full map, Back to Check-In
- [x] Exactly the Phase 3 API contract; responses validated at runtime; unknown
      fields dropped; a response for a different number is never shown
- [x] Loading, not found, 422, 429 (with wait time), 503, network error, 10 s timeout
- [x] "Not provided" for missing fields; staff message for missing rooms and conflicts;
      several exams selectable without assuming one
- [x] 60 s inactivity reset with visible countdown; Back to Check-In; reset on
      `pagehide`; stale responses discarded (generation counter + abort)
- [x] No student data in storage, URL, history or console (tested)
- [x] Vitest, ESLint, tsc, `next build`; real-browser checks at 1920x1080 and 200 % zoom
- [x] Approved by the developer 2026-11-23

## Phase 5: definition of done

- [x] Map data module (`frontend/src/lib/map/shaLevel3.ts`): room outlines, aliases,
      corridor graph, approach points, walkways, all MEASURED from the map image
- [x] Verification flags on every alias, edge and approach; nothing invented; all
      routes `verified: false` until on-site confirmation ([map-verification.md](map-verification.md))
- [x] Destination resolution: verified aliases only; unknown / unverified / missing ->
      no highlight, staff message
- [x] Dijkstra routing with verified-only and step-free-only filters
- [x] Orange room highlight; orange arrows only for fully verified routes; staff review
      mode (build flag, off by default, inlined as a constant) for dashed draft routes
- [x] Highlight/route derived from the selected exam: switching exams cannot leave a
      stale route; map view reset per exam
- [x] Zoom (buttons, +/-/0 keys) and pan (drag, arrow keys); image and overlay share
      one transform; alignment verified at 1x and 2.25x in a real browser
- [x] Whole results page fits without scrolling on kiosk-sized screens (tested at
      1920x1080 and 1366x768); scrolls instead of clipping on smaller screens or zoom
- [x] Tests: data integrity, resolution, routing, wall avoidance for every route,
      navigation states, overlays, zoom maths, UI switching; backend regression
- [ ] On-site verification of doors, corridors and step-free access (Test Centre staff)
- [x] Approved by the developer 2026-11-23

## Phase 6: definition of done

See [publishing.md](publishing.md).

- [x] Staging only from `data/incoming/` (path traversal, symlink escape, lock files,
      non-.xlsx and oversized files refused); source files only read, never modified
- [x] Reuses the Phase 2 parser; report: records, unique student IDs, incomplete,
      unmatchable, conflicts, duplicates, and per-room map status (mapped / unverified /
      unknown / missing) from `shared/known-locations.json`
- [x] Draft states imported -> validated | rejected -> published; validation never publishes
- [x] Explicit publish with optional reason (no student numbers allowed in it)
- [x] Immutable versions (staged + renamed), SHA-256 verified on every use
- [x] `active.json` pointer replaced atomically = single commit point
- [x] Cross-process publication lock; abandoned-lock takeover
- [x] Rollback re-points the active version; history never modified
- [x] Running kiosk polls `active.json` (5 s), verifies the hash, swaps atomically;
      loads the active version at startup; never serves a tampered file
- [x] `verify` and `recover` commands; damaged metadata detected, never trusted
- [x] Append-only audit log; no student data in metadata, audit or logs (tested)
- [x] Actor/permission model shaped for Entra roles; CLI = local operator, not a login
- [x] No publishing endpoints on the kiosk API (tested)
- [x] Backend 258 tests, frontend 129 tests, ruff, mypy, tsc, ESLint, build
- [x] Live demo: publish day 1 -> day 2 -> rollback with the kiosk running; restart
- [ ] Review by the developer before Phase 7A
