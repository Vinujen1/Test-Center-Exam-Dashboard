# Learning Notes

Short, phase-by-phase notes on the concepts behind the code. Read alongside
[architecture.md](architecture.md).

## Phase 2: Excel processing

- **An `.xlsx` is a ZIP of XML files.** We inspect the ZIP (size, compression ratio,
  macros) before any XML is parsed, and parse XML with `defusedxml`.
- **Read once, then work on bytes.** Validation and the SHA-256 fingerprint use the
  same bytes, so the file cannot change between "checked" and "loaded" (TOCTOU).
- **Allow-list, not block-list.** The parser copies only named columns out of each
  row; new sensitive columns added to the export later are ignored automatically.
- **Only the student number can exclude a row.** Everything else degrades to `None`
  and is reported, so students get partial information plus a staff referral.
- **Build aside, then swap one reference.** A failed load never touches the active
  schedule, so there is no rollback code to get wrong.

## Phase 3: FastAPI student lookup

### HTTP and REST in one paragraph
A client sends a **request**: a method (`GET`, `POST`, ...), a path
(`/api/v1/lookup`), headers (`Content-Type: application/json`) and an optional body.
The server returns a **response**: a status code, headers and a body. REST is a
style in which URLs name resources and methods say what to do with them. Our lookup
is really an *action* ("search for this number") rather than a stored resource,
which is a second reason it is a `POST`.

### Why POST instead of GET
| | GET `/lookup?student_number=…` | POST body `{"student_number": …}` |
|---|---|---|
| Number in access logs | yes (the URL is logged) | no |
| Browser history / caches | yes | no |
| Can be triggered by a plain link | yes | no |

### What FastAPI does for one request
1. Middleware runs (security headers, trusted host).
2. The router matches `POST /v1/lookup` inside the `/api` sub-application.
3. The JSON body is parsed.
4. **Dependencies** are resolved (`enforce_lookup_rate_limit`, `get_schedule_store`).
5. The body is validated into `LookupRequest` (Pydantic).
6. The route function runs and returns a `LookupResponse`.
7. FastAPI validates and serialises the response against `response_model`.

### Pydantic
A Pydantic model is a class whose type hints are *enforced at runtime*.
`StrictStr` refuses numbers; `Field(max_length=32)` bounds the input;
`extra="forbid"` rejects unknown keys; `@field_validator` adds our own rule
(`normalize_student_number`). If any rule fails, FastAPI raises
`RequestValidationError`, which our handler turns into a generic 422.

### Dependency injection
Instead of a route importing a global store, it *declares what it needs*:
`store: Annotated[ScheduleStore, Depends(get_schedule_store)]`. FastAPI calls the
provider per request and passes the result in. Benefits: tests inject a synthetic
store via `create_app(schedule_store=...)`; a future storage option (e.g. SharePoint sync, out of current scope) could swap how the store is filled
without changing the route; cross-cutting rules (rate limits) live in one place.

### Authentication vs input validation
- **Validation** asks "is this request well-formed?" (nine digits, string, no extras).
- **Authentication** asks "who is making it?"; **authorization** asks "may they?".
The kiosk lookup has validation and rate limiting but **no authentication**: a
student number is not a secret and proves nothing. That is why it returns only
low-sensitivity fields. The staff API (Phase 7) will need all three.

### How responses protect data
- `response_model` is an allow-list: fields that are not declared cannot be sent.
- The schedule models never stored sensitive columns in the first place.
- 422 responses never echo the input; logs record outcomes, not numbers.
- `Cache-Control: no-store` keeps responses out of browser and disk caches.

### Status codes used
| Code | Meaning here |
|---|---|
| 200 | Lookup ran: `found` or `not_found` (same shape) |
| 400 | Wrong `Host` header (DNS-rebinding defence) |
| 405 | Wrong method (e.g. GET) |
| 422 | Request understood but invalid (not nine digits, not JSON, extra fields) |
| 429 | Too many requests or too many misses; wait `Retry-After` seconds |
| 503 | Server up, but no valid schedule loaded |

### Review questions
1. Why is the rate-limit dependency resolved *before* body validation, and what would
   an attacker gain if it were not?
2. Why does the API return 503, not "not found", when no schedule is loaded?
3. What is the difference between `needs_staff` on a found record and on not-found?
4. Why are rate limits global on this kiosk, and when would per-client limits matter?
5. If a new column "Student Email" appeared in the export, which two layers stop it
   from ever reaching the response?

### Final rate-limit design (2026-11-23)
One rolling window: 30 lookups per 60 s for the whole kiosk. An earlier "failed-lookup
cooldown" was removed: a shared kiosk cannot tell students apart, so any lockout would
punish the next student for someone else's typos. A rolling window records each
admitted request's time (`time.monotonic()`), forgets those older than 60 s, and refuses
when 30 remain. Refused requests are not recorded, so the wait never grows.

## Phase 4: Student kiosk interface

- **Components** are functions that turn props and state into UI. Splitting the kiosk
  into `WelcomeScreen`, `ExamResults`, `StudentKeypad`, ... keeps each piece small,
  testable, and reusable; `lib/` and `hooks/` hold logic with no markup.
- **State** (`useState`) is memory that survives re-renders; changing it re-renders.
  The digits live in `WelcomeScreen`, the lookup result in `useStudentLookup`.
- **`useEffect`** runs after rendering and can return a cleanup function. We use it for
  timers and event listeners; cleanup removes them when the screen unmounts.
- **Functional updates** `setDigits(prev => prev + d)` always build on the latest
  value. The keypad needed this: rapid taps read a stale `digits` otherwise (a real bug
  found in the browser and covered by a regression test).
- **Next.js <-> FastAPI**: `next build` produces static HTML/JS; FastAPI serves it and
  the API from one origin, so `fetch("/api/v1/lookup")` needs no CORS.
- **Async requests**: `fetch` returns a Promise; `await` pauses the function, not the
  page. `AbortController` cancels a request; a generation counter ignores late ones.
- **Rendering from data**: `KioskApp` shows `ExamResults` only when the lookup state is
  `found`; everything on that screen is computed from the validated response.
- **Inactivity timer**: a deadline `performance.now() + 60 s`, recomputed on every
  touch/key; a 250 ms tick shows the remaining seconds and ends the session at zero.
- **Tailwind branding**: brand colours are `@theme` tokens (`bg-otu-navy`,
  `text-otu-orange`), sampled from the approved reference; contrast rules are noted
  next to them (orange is never used for white text).

## Phase 5: Floor map and navigation

- **SVG overlay**: an `<svg>` on top of the `<img>` with `viewBox` equal to the image's
  pixel size. Drawing at image pixel (x, y) lands on that pixel of the picture.
- **Image vs screen coordinates**: the browser scales both layers with the same
  "contain" rule (`object-fit: contain` and `preserveAspectRatio="xMidYMid meet"`), so
  we never convert coordinates by hand.
- **Highlighting** = drawing the room's measured rectangle in orange.
- **Graphs**: nodes are points on corridor centre lines; edges are walkable straight
  segments with a length and flags (`verified`, `stepFree`).
- **BFS vs Dijkstra**: BFS minimises the number of edges; Dijkstra minimises total
  length by always expanding the closest unvisited node. Ours: Dijkstra, ~40 nodes.
- **Record -> destination**: `location` text is normalised and matched against a table
  of aliases; only verified aliases resolve. No fuzzy matching, no guessing from digits.
- **Switching exams**: highlight and route are derived in render (`useMemo`), never
  stored, so they cannot outlive the exam they belong to.
- **Zoom/pan alignment**: one CSS `transform` on the wrapper that contains both layers.
- **Unverified navigation**: edges and approaches carry `verified`; routing filters
  out unverified edges before searching, so an unverified route cannot be found at all.

### Review questions
1. Why can a highlight be shown before the route to that room is verified?
2. What would break if the zoom transform were applied to the image but not the SVG?
3. Why must SAS + Room 345 not fall back to "somewhere in SAS" when the alias is unverified?
4. Why does Dijkstra, not BFS, choose between two corridors of different lengths?
5. Which single data change enables arrows to SHA 356 after a site walk-through?

## Phase 6: Secure Excel publishing

- **Publishing pipeline**: fixed stages with a gate between each, and nothing skips a
  stage: incoming file -> draft -> validated/rejected -> published version -> active.
- **Draft vs active**: a draft is checked but invisible to students; exactly one
  published version is active; older versions are kept unchanged for rollback.
- **Why validate and publish separately**: validating is safe to repeat and informs;
  publishing changes what students see, so it needs a deliberate, authorised act with a
  reason. Combined, any upload would go live.
- **Atomic file replacement**: write a temp file in the same folder, fsync it, then
  `os.replace()` it over the target. Readers see the old or the new file, never half.
  On Windows both writer and reader retry briefly, because a file that is open cannot
  be replaced at that instant (found by a race test, fixed, then run 10 times).
- **Atomic directories**: build `versions/.staging-<id>/`, then rename it to `<id>` in
  one step. A crash leaves only a `.staging-*` leftover, which `recover` removes.
- **One commit point**: everything before writing `active.json` is invisible to the
  kiosk; writing it is the moment of publication.
- **Rollback without rewriting history**: rollback only re-points `active.json` at an
  older, re-verified version. Versions are never edited or deleted.
- **Consistency without a database**: immutable files + content hashes + one atomic
  pointer + one lock + an append-only log. The same ideas power Git and many package
  managers.
- **File vs memory atomicity**: the pointer swap makes the decision durable; the
  `ScheduleStore` reference swap makes it visible to requests; the watcher connects them.
- **Entra-ready**: services take an `Actor`; permissions come from roles
  (`ExamSchedule.Staff`, `ExamSchedule.Admin`). The CLI is honestly a "local operator"
  whose authority is Windows file permissions.

### Review questions
1. Why is the temp file written in the *same* folder as `active.json`?
2. A crash happens after the version folder is renamed but before `active.json` is
   replaced. What do students see, and what does `verify` report?
3. Why does the kiosk refuse to fall back to an older version automatically when
   `active.json` is damaged?
4. How does `expected_sha256` stop a file edited after publication from going live?
5. What changes in `PublishingService` when the Entra staff API arrives? (Answer: nothing.)

## Manager-requested updates (2026-11-24)

**New dataset through the existing pipeline.** `Copy of Sample.xlsx` (7 columns, no Seat
Number, no names) was *copied* into `data/incoming/`, then `stage` → `report` →
`publish`. No parser change was needed: the parser reads an allow-list of columns, so the
extra "Faculty Name" column is never read, and Seat Number was already optional. The
running kiosk switched within one 5 s poll; after a restart it reloaded the same
version from `active.json`. Rollback to the old synthetic versions was exercised both ways.

**Side-by-side results layout (CSS grid).**
`grid-cols-[minmax(0,35fr)_minmax(0,65fr)]` splits the free width 35 : 65. `fr` units share
leftover space; `minmax(0, …)` overrides a grid item's default minimum (its content width),
so a long room name wraps instead of widening its column and squeezing the map.
`grid-rows-[minmax(0,1fr)]` + `h-dvh` make the single row exactly the viewport height,
which is what lets the map shrink to fit instead of making the page scroll. A `short:`
variant (max-height 820px) trims spacing on 1366×768 so the room label never scrolls away.

**One source, two views.** `response.exams[selected]` feeds both columns: the left panel
prints the published wording, the right map runs `planNavigation()` on the same
`exam.location`. Because both are derived during render (nothing cached in state), switching
exams can never leave a stale highlight or label.

**Re-calibrating a map.** Overlay coordinates are image pixels, so a new image is safe only
if (1) its pixel size matches `width/height` in `SHA_LEVEL_3` (now enforced by a test that
reads the PNG header), and (2) every room edge is re-measured. Room labels that disappear
from the drawing remove the evidence for a highlight, so those places were removed rather
than kept from memory. The browser check compared the highlight's screen box with the
projected image pixel at 1×, 2.25× zoom + pan, and three window sizes: error 0 px.

**Cache-busting a static asset.** The new image is `sha-level-3-v2.png`, not the old name:
a browser may reuse a cached file with an unchanged URL; a new URL cannot be stale.

### Review questions

1. Why does `minmax(0, 35fr)` behave differently from plain `35fr` when the room name is long?
2. The left panel and the map both use the selected exam. What would go wrong if the map
   kept its own copy of the highlighted place in `useState`?
3. Why were the SAS-hallway rooms removed from the map data instead of keeping their old
   coordinates, even though the walls are still drawn in the same places?
4. Which single test would fail if someone replaced the map PNG with a 2000×1500 version,
   and why is that the right failure?
5. Walk through what happens, file by file, between `publish` and a student seeing the new
   room on screen, without restarting anything.
