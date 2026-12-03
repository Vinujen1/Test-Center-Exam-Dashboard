# Architecture

_Last updated: Phase 2. Requirements: [requirements.md](requirements.md)._

## Decision: local modular monolith

One FastAPI process on the Test Centre laptop, bound to `127.0.0.1`, serves both the JSON API
(`/api/...`) and the static Next.js export (`/...`). Edge (full-screen or kiosk mode) opens
`http://127.0.0.1:8000`.

| Considered | Why not |
|---|---|
| Next.js server + FastAPI (two processes) | Two runtimes to patch, two ports, CORS or a proxy, new failure modes. Needs no server rendering. |
| Microservices | No scaling or team-boundary need for one kiosk. |
| Cloud-hosted web app | Requirement: local, no public website or API. |

Revisit if server rendering or an in-app staff sign-in ever becomes a requirement.

## Runtime request flow (implemented)

```mermaid
sequenceDiagram
  participant B as Edge (kiosk)
  participant S as FastAPI @127.0.0.1:8000
  B->>S: GET /               (StaticFiles -> frontend/out/index.html)
  B->>S: GET /_next/static/* (StaticFiles)
  Note over B: React hydrates; <SystemStatus/> runs
  B->>S: GET /api/health     (FastAPI sub-app -> {"status":"ok","version":...})
```

### Middleware order (outermost first)

1. `SecurityHeadersMiddleware`: CSP, nosniff, frame-deny, referrer, `no-store` on `/api`
2. `TrustedHostMiddleware`: rejects any `Host` other than `127.0.0.1` / `localhost`
3. Router: `/api` mount (FastAPI sub-app) → `/` mount (StaticFiles)

The API is a **mounted sub-application**, so unknown `/api/*` paths return JSON 404s
and wrong methods return 405, and never fall through to the HTML page.

## Development vs production

| | Production / kiosk | Development |
|---|---|---|
| Frontend | `next build` → static `out/` served by FastAPI | `next dev` on 127.0.0.1:3000 |
| `/api` calls | Same origin | Proxied by a dev-only rewrite to :8000 |
| API docs | Disabled | `/api/docs` |
| Selected by | `KIOSK_ENV=production` (default) | `KIOSK_ENV=development` |

`next.config.ts` picks the mode from the Next.js *phase*, because rewrites and
`output: "export"` cannot be combined.

## Module map

```
backend/app/
  __main__.py      entry point: validated host/port -> uvicorn
  main.py          create_app() factory: mounts, middleware
  config.py        Settings (KIOSK_* env), loopback-only validation
  api/health.py    GET /api/health
  api/lookup.py    POST /api/v1/lookup (Phase 3)
  api/dependencies.py
  security/rate_limit.py
  schedule/        Excel -> validated immutable index (Phase 2)
  security/headers.py
backend/devtools/  synthetic data generator (dev only)
frontend/src/
  app/             layout.tsx, page.tsx, globals.css (brand tokens, kiosk: variant), icon.svg
  components/      KioskApp, WelcomeScreen, ExamResults, KioskHeader, StudentKeypad,
                   StudentNumberInput, StudentLookupStatus, ExamInformation, SessionTimer,
                   FloorMap, map/MapOverlays, icons (SystemStatus: unused Phase 1 leftover)
  hooks/           useStudentLookup, useInactivityTimer, useMapView
  lib/             api.ts (typed client + validation), copy.ts, display.ts, studentNumber.ts
  lib/map/         types, shaLevel3 (data), resolve, route, navigation, config
frontend/public/   brand/ontario-tech-mark.png, maps/sha-level-3-v2.png (map supplied 2026-11-24)
```

## Schedule processing (implemented, Phase 2)

```mermaid
flowchart TD
  F[".xlsx on disk"] -->|read ONCE into memory| B[bytes]
  B --> Z{"ZIP checks<br/>size, ratio, no macros"}
  Z -->|fail| R[ScheduleRejectedError]
  Z --> O["openpyxl read_only + data_only<br/>(XML via defusedxml)"]
  O --> H{"header row in first 10 rows?<br/>7 allow-listed columns, once each"}
  H -->|no| R
  H --> P["per row: copy 7 cells only<br/>normalise number / times / course / location"]
  P -->|no valid student number| U["UNMATCHABLE issue<br/>row excluded, reported separately"]
  P -->|valid number| K["row KEPT<br/>blank fields -> None + INCOMPLETE issue"]
  K --> X["group by student, merge exact duplicates,<br/>sort, flag conflicts/overlaps (REVIEW), freeze"]
  X --> N{"any matchable row at all?"}
  N -->|no| R
  N -->|yes| S["ScheduleStore: single-reference swap"]
  R -.->|previous schedule keeps serving| S
```

Issues never contain cell values: `RowIssue(row, code, column name)`. There is no
percentage-based rejection; incomplete data is reported, not refused.

| Module | Responsibility |
|---|---|
| `schedule/models.py` | Frozen result types. Only permitted fields exist. |
| `schedule/normalize.py` | Pure per-cell rules, including the shared student-number rule. |
| `schedule/parser.py` | Intake hardening, header detection, row parsing, index build. |
| `schedule/store.py` | Active schedule, atomic swap, last-known-good, staff metadata. |
| `schedule/__main__.py` | `python -m app.schedule <file>` validation report. |

**Location rule.** `ExamLocation.area` is the Test Room text as written; `room` is set
only when Seat Number names a room ("Room 345"). Seats and workstations are discarded.
Neither value is a map position yet: Phase 5 maps them through a verified registry and
falls back to "area as written + see staff".

**Completeness.** Every `ExamAssignment` field is optional; `None` becomes
`NOT_PROVIDED_TEXT` ("Not provided") or, for a missing location, `SEE_STAFF_TEXT` in
the kiosk. Both strings are defined once in `models.py`.

**Conflicts.** Exact duplicate rows are merged (no information lost) and reported.
Two different entries for the same course, or different courses at overlapping times,
are both kept and the record is marked `needs_staff`; so is a row whose end time is not
after its start time. The kiosk then shows what it has and refers the student to staff.

## Student lookup API (implemented, Phase 3)

```mermaid
sequenceDiagram
  participant UI as Kiosk UI (Phase 4)
  participant MW as Middleware<br/>SecurityHeaders + TrustedHost
  participant FA as FastAPI /api sub-app
  participant RL as enforce_lookup_rate_limit
  participant RQ as LookupRequest (Pydantic)
  participant ST as ScheduleStore (in memory)

  UI->>MW: POST /api/v1/lookup {"student_number":"999200001"}
  MW->>FA: Host ok? (else 400)
  FA->>FA: parse JSON body (not JSON -> 422)
  FA->>RL: dependency: limiter.acquire()
  RL-->>UI: 429 + Retry-After (if over limit)
  FA->>RQ: validate: strict string, <=32 chars, normalize_student_number
  RQ-->>UI: 422 generic message (if invalid; input never echoed)
  FA->>ST: store.lookup("999200001")  O(1) dict read
  ST-->>FA: StudentRecord | None  (NoActiveSchedule -> 503)
  FA->>FA: build_response() -> LookupResponse (allow-listed fields only)
  FA-->>MW: 200 JSON
  MW-->>UI: + Cache-Control: no-store, CSP, nosniff, ...
```

| Module | Responsibility |
|---|---|
| `api/lookup.py` | Request/response models, `build_response`, the route |
| `api/dependencies.py` | Fetch store/limiter from `app.state`; enforce the rate limit (429) |
| `security/rate_limit.py` | One rolling window: 30 lookups per 60 s for the whole kiosk |
| `main.py` | Builds store + limiter once, loads `KIOSK_SCHEDULE_PATH`, generic 422 handler |

**Why POST, not GET.** A GET puts the student number in the URL, and URLs end up in
access logs, browser history, and caches. A POST body does not; the server log
above shows only `POST /api/v1/lookup 200`.

**Why 200 for "not found".** The lookup itself succeeded; the answer is "nothing
scheduled". One status and one shape keep the UI simple. Existence of a number is
still revealed by the body, which is inherent to the feature. Automated guessing is
limited by the 30-per-minute window on a supervised, single-device kiosk; there is no
failed-lookup lockout, because one shared kiosk cannot tell students apart and a lockout
would punish the next student for the previous person's typos.

**Why global rate limits.** Every request comes from `127.0.0.1`, so per-IP limits
would be identical to global ones. A paused kiosk is acceptable because it is
supervised, and the pause tells the student to see staff.

## Student kiosk interface (implemented, Phase 4)

```mermaid
flowchart TD
  P["app/page.tsx (static HTML)"] --> K["KioskApp: owns the session<br/>key = session number"]
  K -->|state idle / loading / failed| W["WelcomeScreen<br/>StudentNumberInput · StudentKeypad · StudentLookupStatus"]
  K -->|state found| R["ExamResults<br/>KioskHeader+SessionTimer · ExamSelector · ExamInformation · FloorMap"]
  W -->|submit(number)| H["useStudentLookup<br/>generation counter · AbortController · 10 s timeout"]
  H -->|POST /api/v1/lookup| A["lib/api.ts lookupStudent()<br/>runtime validation -> LookupOutcome"]
  H --> K
  T["useInactivityTimer (60 s, monotonic)"] -->|onTimeout| E["endSession(): reset() + new key"]
  R -->|Back to Check-In| E
  X["window pagehide"] --> E
```

- **One route, two screens chosen by state**: no URL ever changes, so nothing reaches
  the URL or history.
- **Session = React `key`**: `endSession()` bumps the key, so React discards each
  screen's local state (typed digits, selected exam) instead of reusing it.
- **Stale-response guard**: every submit gets a generation number; reset increments it
  and aborts the request; a late response for an old generation is ignored.
- **Presentation vs logic**: components render; `lib/` and `hooks/` hold API, validation,
  formatting and timers, each unit-tested on its own.

## Floor map and navigation (implemented, Phase 5)

```mermaid
flowchart LR
  L["selected exam.location {area, room}"] --> RS["lib/map/resolve.ts<br/>verified aliases only"]
  D["lib/map/shaLevel3.ts (data)<br/>places · aliases · nodes · edges · approaches · walkways"] --> RS
  D --> RT["lib/map/route.ts<br/>Dijkstra, verifiedOnly / stepFreeOnly"]
  RS --> NV["lib/map/navigation.ts planNavigation()<br/>{highlight, route, routeStatus, message}"]
  RT --> NV
  NV --> UI["ExamResults (useMemo per exam)<br/>FloorMap overlay: RoomHighlight · RouteArrows"]
  V["hooks/useMapView.ts<br/>scale + pan, clamped"] --> UI
```

| Module | Responsibility |
|---|---|
| `lib/map/types.ts` | `FloorPlan`, `Place`, `Alias`, `GraphNode`, `GraphEdge`, `Approach` |
| `lib/map/shaLevel3.ts` | Data only, measured from the map image; verification flags |
| `lib/map/resolve.ts` | Location -> place; unverified aliases never resolve |
| `lib/map/route.ts` | Dijkstra over the corridor graph with filters |
| `lib/map/navigation.ts` | Combines both into what the map should show |
| `lib/map/config.ts` | Staff review mode flag (build time, default off) |
| `components/map/MapOverlays.tsx` | SVG highlight, route line, arrows, start ring |
| `hooks/useMapView.ts` | Zoom/pan state and clamping maths |
| `components/FloorMap.tsx` | Image + SVG in one transformed layer; controls |

**Coordinate system.** All map data is in pixels of the 1412 x 1114 image. The overlay
`<svg viewBox="0 0 1412 1114" preserveAspectRatio="xMidYMid meet">` and the
`<img object-fit: contain>` fit the same box the same way, and zoom/pan is one CSS
transform on the wrapper holding both, so overlays stay aligned at every size and zoom.

**Trust levels.** Highlight: room name printed on the official map, via a verified
alias. Arrows: every edge and the approach (door) confirmed on site. Until then the
student sees the highlight plus a staff message. See [map-verification.md](map-verification.md).

## Schedule publishing (implemented, Phase 6)

Full guide: [publishing.md](publishing.md).

| Module | Responsibility |
|---|---|
| `publishing/paths.py` | Folder layout; approved-source check; id patterns; safe names |
| `publishing/fsutil.py` | Atomic write (temp + fsync + `os.replace`), retrying reads, audit append |
| `publishing/lock.py` | Cross-process `O_EXCL` lock file + in-process lock |
| `publishing/models.py` | Draft / version / active-pointer records (validated JSON, `extra=forbid`) |
| `publishing/auth.py` | `Actor` + `Permission`; Entra-role mapping; local operator |
| `publishing/service.py` | stage, validate, publish, rollback, verify, recover |
| `publishing/watcher.py` | Kiosk side: poll `active.json`, verify hash, `ScheduleStore.load` |
| `publishing/__main__.py` | Staff CLI |
| `schedule/locations.py` | Room map-status report from `shared/known-locations.json` |

**Two kinds of atomicity.** *File*: `active.json` is replaced with `os.replace`, so the
durable "which version is live" is always one complete answer, across crashes and
restarts. *Memory*: `ScheduleStore.load` builds the new index aside and swaps one
reference, so a request in flight sees the old or new schedule, never a mix. The
watcher connects them: new pointer -> hash check -> memory swap.

**Separation of privilege.** The kiosk process only reads `data/publish`; only the
staff CLI and the staff portal API (Phase 7A; Microsoft sign-in planned for 7B) write
it. The kiosk API has no publishing routes.

## Two workflows, separate trust boundaries (local-only, decided 2026-12-01)

Both apps run on the same university-managed Test Centre laptop, as separate processes
on separate loopback ports. They share only the local `data/` folder: staff write it
through the publishing service, the kiosk only reads `data/publish`. Staff sign-in
design: [authentication.md](authentication.md). Items marked *(pending IT)* are not
approved.

```mermaid
flowchart LR
  subgraph LAPTOP["Test Centre laptop (university-managed)"]
    direction TB
    subgraph KIOSK["Boundary 1: student kiosk (student Windows account)"]
      E[Edge kiosk mode] -->|"127.0.0.1:8000"| K[Kiosk app<br/>lookup + static UI<br/>no sign-in]
      K --> IDX[(in-memory index<br/>last known good)]
    end
    subgraph STAFF["Boundary 2: staff portal (staff Windows accounts)"]
      SB[Edge] -->|"HttpOnly session cookie<br/>+ CSRF token"| AA[Staff app 127.0.0.1:8100<br/>sessions + role checks + audit]
    end
    DATA[(data/incoming, data/publish<br/>Excel versions + audit log)]
    AA -->|"stage / validate / publish<br/>(PublishingService)"| DATA
    DATA -->|"read only: watcher<br/>hash check + atomic swap"| IDX
  end
  ST((Staff)) --> SB
  STU((Student)) --> E
  AA <-->|"OIDC code flow + PKCE, back channel TLS<br/>(Phase 7B, pending IT)"| ENTRA[Microsoft Entra ID<br/>MFA, app roles]
```

| Boundary | Who reaches it | How it is protected |
|---|---|---|
| Kiosk app (`127.0.0.1:8000`) | Only the laptop's own browser | Loopback bind, host allow-list, rate limit, response allow-list, no staff routes, staff supervision |
| Staff app (`127.0.0.1:8100`) | Anyone on the laptop can *reach* it; only signed-in staff can *use* it | Today: development test identities only (refused outside `KIOSK_ENV=development`; default is refuse-all). Phase 7B: Microsoft sign-in on the server, HttpOnly session (30 min idle / 8 h absolute), CSRF token, origin check, `require(Permission)` on every endpoint, audit log. Edge URL blocklist for the student account *(pending IT)* |
| `data/` folder | Staff app and CLI (write), kiosk (read `publish` only) | Windows folder ACLs ([publishing.md](publishing.md)), validation gate, immutable SHA-256-verified versions, BitLocker *(pending IT)* |
| Microsoft Entra ID | Staff app, outbound HTTPS only | Single-tenant app registration, certificate credential, delegated `openid profile` only, "Assignment required", Conditional Access MFA *(all pending IT)* |

**Why the browser never holds a Microsoft token.** FastAPI performs the sign-in as a
confidential client, checks the ID token once, then discards every token and issues
its own opaque HttpOnly session cookie. No access token is needed because FastAPI is
the only consumer. A script-injection bug in the portal therefore cannot steal a
Microsoft token, and the existing CSRF and origin protections keep working.

**Why the kiosk is never contacted by staff.** The kiosk listens on loopback and has
no staff routes. Staff change what the kiosk shows only by publishing into
`data/publish`, which the kiosk watcher verifies and loads. Opening the kiosk to the
network, or copying files by USB/RDP, would bypass the validation gate and audit trail.

**Development stand-in (Phase 7A, current).** The staff app uses a test-only provider
with two fixed identities and synthetic data; it refuses to start unless
`KIOSK_ENV=development`. Phase 7B adds an `EntraProvider` behind the same
`AuthProvider` interface without changing any route or the kiosk.

### Optional future considerations (out of current scope)

| Option | What it would need |
|---|---|
| SharePoint / Microsoft Graph storage, kiosk pulls published schedules | Graph `Sites.Selected` on one site, kiosk certificate, outbound sync with offline fallback (former Phase 7C) |
| Hosted staff server in a university-approved environment | HTTPS, `Secure` cookies, revisiting loopback-only rules and the shared-workstation risks |

## Planned

- ~~Exam date in a publication manifest / date-gated offline mode~~ superseded
  2026-11-23: the kiosk uses the active validated schedule; staff may record an
  optional exam-day date (already supported as `ActiveSchedule.exam_date`).
- Staff portal + admin API prototype. (Phase 7A)
- Server-side Microsoft Entra sign-in, app roles, session hardening. (Phase 7B,
  planned in [authentication.md](authentication.md); Entra use pending IT approval)
- ~~SharePoint/Graph storage and kiosk pull sync (Phase 7C)~~ moved to optional future
  considerations 2026-12-01.
