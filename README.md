# Ontario Tech Test Centre — Exam Information Kiosk

A locally hosted kiosk that lets a student enter their student ID and see their
exam time, room, and a floor-map route on SHA Level 3.

> **Status: Phase 6 (secure schedule publishing) complete, awaiting review.** Staff
> validate, publish and roll back schedules with a local CLI
> ([docs/publishing.md](docs/publishing.md)); the running kiosk switches within seconds.
> Students see their room highlighted on the SHA Level 3 map; walking arrows switch on
> once staff verify routes on site ([docs/map-verification.md](docs/map-verification.md)).
> No staff web portal yet (Phase 7A).
> All data in this repository is synthetic. API: [docs/api-design.md](docs/api-design.md).
> Learning notes: [docs/learning-notes.md](docs/learning-notes.md).
> Requirements: [docs/requirements.md](docs/requirements.md).
> Not production-ready: see [docs/security.md](docs/security.md) for the
> university IT approvals still required.

## Architecture in one picture

```
Edge (full-screen) ──► http://127.0.0.1:8000 ──► FastAPI (one process)
                                                 ├─ /api/...  JSON API
                                                 └─ /...      static Next.js export (frontend/out)
```

One origin, loopback only, no Node.js at runtime. Details: [docs/architecture.md](docs/architecture.md).
Phase plan: [docs/development-phases.md](docs/development-phases.md).

## Repository layout

| Path | What lives there |
|---|---|
| `backend/app/` | FastAPI application (config, routes, security middleware) |
| `backend/devtools/` | Developer tools, e.g. the synthetic schedule generator (never imported by the app) |
| `backend/tests/` | Pytest suite |
| `frontend/src/` | Next.js (App Router) + React + TypeScript + Tailwind |
| `docs/` | Architecture, security, phase plan |
| `data/` | **Git-ignored.** Runtime schedules (incoming / published / versions) |

## Prerequisites

- Python 3.12+
- Node.js 20.9+ (developed on Node 26) and npm

## First-time setup

```bash
# Backend
cd backend
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"      # Windows (Git Bash)
# source .venv/bin/activate && pip install -e ".[dev]"  # macOS/Linux
# Optional (Phase 7B, staff sign-in prep): ".[dev,entra]" adds MSAL; its behaviour
# tests (tests/test_msal_behaviour.py) are skipped without it.

# Frontend
cd ../frontend
npm ci
```

## Running

**Kiosk mode (what the Test Centre laptop runs; open the page full-screen, F11):**

```bash
cd frontend && npm run build          # writes frontend/out/
cd ../backend && .venv/Scripts/python -m app
# open http://127.0.0.1:8000
```

**Development mode (hot reload):** two terminals.

```bash
# terminal 1 — API with auto-reload and /api/docs enabled
cd backend && KIOSK_ENV=development .venv/Scripts/python -m app

# terminal 2 — UI with hot reload; proxies /api to :8000
cd frontend && npm run dev
# open http://127.0.0.1:3000
```

## Checks

```bash
cd backend
.venv/Scripts/python -m pytest          # tests
.venv/Scripts/python -m ruff check .    # lint + security rules
.venv/Scripts/python -m ruff format --check .
.venv/Scripts/python -m mypy            # strict type check

cd ../frontend
npm test            # Vitest component/unit tests
npm run lint        # ESLint
npm run typecheck   # TypeScript
npm run build       # static export
```

## Synthetic data

```bash
cd backend
.venv/Scripts/python -m devtools.synthetic_schedule --exam-date 2026-12-10
# -> data/incoming/synthetic-schedule-2026-12-10.xlsx  (git-ignored)
```

Synthetic student numbers are always in the reserved range `999000000–999999999`.

## Validating a schedule

```bash
cd backend
.venv/Scripts/python -m app.schedule ../data/incoming/synthetic-schedule-2026-12-10.xlsx
# ACCEPTED / REJECTED with counts, issue codes and row numbers; never cell values.
```

## Trying the lookup API (synthetic data)

```bash
cd backend
KIOSK_SCHEDULE_PATH=../data/incoming/synthetic-schedule-2026-12-10.xlsx .venv/Scripts/python -m app
# another terminal:
curl -s -X POST http://127.0.0.1:8000/api/v1/lookup \
     -H 'content-type: application/json' -d '{"student_number":"999000000"}'
```

Contract and status codes: [docs/api-design.md](docs/api-design.md).

## Map review build (staff only)

```bash
cd frontend
NEXT_PUBLIC_MAP_REVIEW_MODE=true npm run build   # dashed UNVERIFIED draft routes
npm run build                                    # ALWAYS rebuild normally afterwards
```

Never leave a review build on a kiosk that students use.

## Data rules (non-negotiable)

- Never commit real schedules, screenshots containing student data, or `.env` files.
  `.gitignore` blocks every `*.xlsx`/`*.csv` and the `data/` folder.
- Never log student IDs or names. Never store student data in the browser.
