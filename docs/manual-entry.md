# Manual Examination Entry (architecture assessment)

_Proposal, 2026-12-01. **Nothing here is implemented.** It needs review, and the open
decisions in §9 answered, before any build starts. Synthetic data only until the privacy
approvals in [security.md](security.md) are granted._

Related: [publishing.md](publishing.md) (the pipeline this reuses),
[requirements.md](requirements.md) §5 and §8, [authentication.md](authentication.md).

## 1. Goal

Let authorized staff add, correct and remove examination records in the Staff Portal
without preparing a whole workbook, while:

- Excel stays the only data format, stored locally;
- the active published schedule is never edited in place;
- every change goes through the same validation, Admin publishing, immutable versions
  and rollback as an Excel upload;
- the student kiosk is unchanged: it still reads only the active published version.

## 2. What exists today

| Capability | Status | Where |
|---|---|---|
| Method 1: Excel upload in the portal -> draft -> validation -> Admin publish | ✅ Implemented | `POST /api/v1/drafts`, `PublishingService.stage_upload(via="portal")` |
| Method 2: local folder `data/incoming/` -> draft | ✅ Implemented, **automatic**: a background importer stages every settled `.xlsx` as a draft (never publishes). The CLI can also stage one named file. There is no "pick a file" screen in the portal. | `publishing/importer.py`, `python -m app.publishing stage` |
| Immutable versions, SHA-256 checks, atomic pointer, rollback, kiosk watcher | ✅ Implemented | `publishing/service.py`, `watcher.py` |
| Validation and conflict detection (duplicates, overlaps, end-before-start, room normalisation, unmatchable rows) | ✅ Implemented, but **only on a whole workbook** (`parse_schedule_bytes`) | `schedule/parser.py`, `normalize.py`, `locations.py` |
| Correction workflow | ✅ Indirect: download the active workbook, edit in Excel, upload as a new draft | `GET /api/v1/active/workbook` |
| Viewing or searching individual records in the portal | ❌ None. The portal is deliberately **counts only** (dashboard, draft reports) | `DraftReport.tsx`, `page.tsx` |
| Editing individual records | ❌ None | — |

**Conclusion.** Manual entry is not partially supported at record level, but the hard
parts already exist: `stage_upload(bytes, name, actor, via=...)` accepts workbook bytes
from any source, and everything downstream (validation, publishing, versions,
rollback, kiosk) works unchanged on them. The smallest change is therefore **make manual
edits produce a workbook**, not a second data store.

## 3. Field mapping: proposed form vs. the current data model

| Proposed field | Current workbook / parser | Assessment |
|---|---|---|
| Student ID | `Student Number` (9 ASCII digits, one shared rule) | ✅ Direct; same `normalize_student_number` |
| Course code | `Course` (subject, e.g. `MATH`) + `Code` (`1020U Calculus II`) | ✅ Two fields (or one combined field split by `normalize_course`) |
| Start time / End time | `Begin Time` / `End Time` | ✅ Direct; same rules (end must be after start) |
| Assigned room | `Test Room` (+ optional `Seat Number` only when it names a room) | ✅ Direct; same `interpret_location` + `canonical_location`, with a picker from `shared/known-locations.json` |
| Building / location | Not a separate column; implied by the room (`SHA 356`) | ⚠️ Derive from the room rather than store separately (avoids contradictions) |
| **Student name** | Present in the real export, but **deliberately never read** by the parser (column allow-list); never shown by the kiosk | ❗ **Decision needed (§9 Q1).** Collecting names in the portal adds personal data the system currently avoids. Proposed: do not collect, or write it to the workbook's name columns only, never displayed or validated |
| **Examination date** | **No date column** (decision 2026-11-23: one workbook = the current exam day; the kiosk uses the active schedule) | ❗ **Decision needed (§9 Q2).** A per-record date would change the data model *and* the kiosk, which this phase must not touch. Proposed: no per-record date; the revision belongs to the active schedule's day |

## 4. Proposed architecture: change sets that compile to a workbook

```mermaid
flowchart LR
  A[(Active version vN<br/>immutable .xlsx)] -->|base, read only| R[Working revision<br/>base = vN<br/>ordered change list<br/>data/publish/revisions/]
  S((Staff)) -->|add / edit / remove| R
  R -->|materialise: base + changes<br/>-> new .xlsx bytes| P[parse_schedule_bytes<br/>same validation]
  P -->|preview: issues, conflicts| S
  R -->|Submit for review| D[stage_upload via=manual<br/>normal DRAFT]
  U[Excel upload] --> D2[DRAFT]
  F[incoming/ folder] --> D3[DRAFT]
  D & D2 & D3 -->|Admin publish| V[(Version vN+1<br/>immutable)]
  V -->|watcher, hash check| K[Kiosk]
```

### 4.1 Working revision (the only new storage concept)

```
data/publish/revisions/<revision-id>/
    revision.json   base_version_id, base_sha256, state (open | submitted | abandoned),
                    revision_number, created_by, created_at, submitted_draft_id
    changes.json    ordered list of changes (below), written atomically
```

- **Base** = the active version at the time the revision is opened. It is immutable and
  SHA-256 verified, so row references into it are stable.
- **Change** = `{change_id, op: add | update | remove, base_row?, fields?, reason?,
  author, at}`. `update` and `remove` reference a row of the base workbook by its Excel
  row number; `add` carries the new row's fields.
- Written with the existing atomic write (`fsutil`: temp + fsync + `os.replace`) under
  a lock, so a crash never leaves a half-written change list.
- The active workbook and every published version stay **read only**. Nothing is
  written to them, ever.

### 4.2 Materialise and validate (reusing the parser)

1. Read the base version's bytes (hash-verified).
2. Apply the changes to an in-memory copy with openpyxl: updates write only the
   allow-listed cells (times, student number, course, code, test room); adds append
   rows under the existing header; removals delete rows last, bottom-up.
3. Save to bytes and run `parse_schedule_bytes`: **the same** required-field, time,
   room-normalisation and conflict rules as an upload. Row numbers in the issues map
   back to change IDs, so the form can show "this change causes an overlap".
4. Field-level checks run first on submit of each form (same normalisers) for
   immediate feedback; the whole-workbook parse catches cross-row conflicts.

### 4.3 Submit = an ordinary draft

"Submit for review" materialises the workbook once more and calls
`stage_upload(bytes, "<base>-manual-r<n>.xlsx", actor, via="manual")`. From there it is
indistinguishable from an upload: validated draft -> Admin publishes -> new immutable
version -> kiosk. `DraftRecord` gains two optional fields (`base_version_id`,
`change_count`) so the Admin sees what it was built from. Rollback is unchanged.

**Why not a database or a JSON record store?** It would be a second source of truth
beside Excel, need its own validation, and change what the kiosk reads. Change sets keep
Excel as the single format and reuse every existing guarantee.

### 4.4 One pipeline, three entry points

| Method | Produces | Then |
|---|---|---|
| 1. Upload | workbook bytes from the browser | `stage_upload(via="portal")` |
| 2. Folder | workbook bytes from `incoming/` | `stage_upload(via="folder")` (automatic today; proposed portal picker calls the existing `stage()` explicitly) |
| 3. Manual | workbook bytes materialised from base + changes | `stage_upload(via="manual")` |

All three end as identical drafts. Validation, publishing, versions, rollback, audit and
the kiosk are shared and unchanged.

## 5. API (proposed; all permission-checked in FastAPI)

| Endpoint | Permission | Purpose |
|---|---|---|
| `POST /api/v1/revisions` | `edit` | Open a working revision on the active version (or return the open one) |
| `GET /api/v1/revisions/{id}` | `view_records` | Metadata, `revision_number`, change list (fields only), validation preview summary |
| `GET /api/v1/revisions/{id}/records?student=…` or `?course=…` | `view_records` | **Search** (exact 9-digit number, or course code). Returns at most ~50 rows, allow-listed fields only. No "list everything" |
| `POST /api/v1/revisions/{id}/changes` | `edit` | Add / update / remove; body includes `expected_revision_number`; 409 on mismatch |
| `DELETE /api/v1/revisions/{id}/changes/{change_id}` | `edit` | Undo one pending change |
| `POST /api/v1/revisions/{id}/validate` | `edit` | Materialise + parse; issues mapped to change IDs |
| `POST /api/v1/revisions/{id}/submit` | `stage` | Create the normal draft (`via="manual"`) |
| `POST /api/v1/revisions/{id}/abandon` | `edit` | Close without a draft |
| `GET /api/v1/incoming` / `POST /api/v1/incoming/{name}/stage` | `stage` | Method 2 picker: list file **names** in `incoming/`, stage one explicitly |

Request bodies: strict Pydantic models (`extra="forbid"`, length limits), the same
normalisers as the parser, CSRF and origin checks as today. Responses never include
columns outside the allow-list.

**Permissions (proposed additions, existing ones unchanged):**

| Permission | Staff | Admin | Note |
|---|:-:|:-:|---|
| `view_records` (search individual records) | ✅ | ✅ | New: the first record-level view in the portal |
| `edit` (open revision, add/update/remove, validate) | ✅ | ✅ | New |
| `stage`, `validate`, `download` | ✅ | ✅ | Unchanged |
| `publish`, `rollback` | | ✅ | Unchanged: this is the Admin approval of manual changes |

## 6. Portal UI (proposed)

- **Records** page: search box (student number or course). Results table with Edit and
  Remove actions. No browse-all list.
- **Add examination** / **Edit** form: student number, course (subject + code/title),
  start, end, test room (picker of known rooms + free text flagged as unverified),
  optional reason. Inline field errors in plain language (the parser's wording).
- **Remove**: confirmation dialog with a required reason.
- **Revision panel**: pending changes with author and time, undo per change, a
  validation summary (counts plus per-change issues), "Submit for review".
- Admin then uses the existing **Publish** page; the draft shows "manual revision of
  vN, 4 changes".
- Nothing stored in browser storage; data lives in React memory and is cleared on
  session end (step 2 behaviour).

## 7. Audit and privacy

- **Audit log (existing rule: no student data):** `revision_opened`,
  `change_added` / `change_updated` / `change_removed` with revision ID, change ID, base
  row number and the **names** of changed fields, never values; `revision_submitted`;
  publish and rollback as today. This answers "who changed what, when".
- **Values** (who changed a student's room from A to B) live only in the revision's
  `changes.json`, in the protected `data/publish` folder: the record-level trail, kept
  with the revision and covered by the same folder ACLs and retention.
- Record searches return only allow-listed fields; whether searches themselves are
  audited (without the searched number) is an open question (§9 Q5).
- No student data in application logs or URLs except the search query parameter.
  Proposed: send the search as a POST body instead, as the kiosk lookup does.

## 8. Concurrency and conflicts

| Situation | Proposed handling |
|---|---|
| Two staff edit the **same revision** at once | Optimistic concurrency: every change sends `expected_revision_number`; a stale one gets **409** "Someone else changed this revision; reload". Change-list writes are serialised by a lock and written atomically. |
| Two changes to the **same row** | Allowed in order (latest wins), each shown in the panel; editing a removed row is refused. |
| **Parallel revisions** | Proposed: at most **one open revision** at a time (shared by the team). Simpler to reason about than merging. |
| **Base drift**: a different version is published (upload, folder or rollback) while a revision is open | Submit is blocked: "The active schedule changed since this revision started." Phase 1: abandon and re-apply (changes listed for re-entry). Later: rebase by matching rows on student number + course + start time, unmatched changes flagged. |
| A manual draft and an upload draft both waiting | Publishing whichever is second **replaces** the first (an upload is a full export). Proposed: when publishing a draft whose `base_version_id` is no longer active, require an explicit acknowledgement, like the existing "significant drop" confirmation. |
| openpyxl round trip | Load/save can drop some Excel formatting (charts, data validation). Data cells are kept. Acceptable for the kiosk; staff should keep the original export as their master. To verify with the real export layout. |

## 9. Open decisions (before implementation)

1. **Student name:** collect or not? If collected, written to the workbook only, never
   shown by the kiosk? (Recommendation: do not collect.)
2. **Examination date:** keep "one workbook = current exam day" (recommended), or add
   a date model (changes requirements §3 and the kiosk; separate phase)?
3. **Record visibility:** may Staff search individual records (`view_records`), or
   Admin only? This is the first record-level view in the portal (privacy review).
4. **Four eyes:** may an Admin publish a manual revision they authored themselves?
5. **Search auditing:** record that a search happened (who, when, not the number)?
6. **Method 2:** keep the automatic folder importer, replace it with an explicit
   portal picker, or offer both?
7. **Retention:** how long are revision change lists (which contain student data) kept?
8. **One open revision** at a time: acceptable for Test Centre operations?

## 10. Implementation phases (proposed)

| Phase | Scope | Gate |
|---|---|---|
| M0 | Decisions in §9; privacy review of record-level viewing | Review |
| M1 | Read-only record search on the active version (backend + portal), new `view_records` permission, POST search, allow-listed results, tests | M0 |
| M2 | Working revision storage (atomic, locked), add/update/remove/undo API with optimistic concurrency, audit events without values | M1 |
| M3 | Materialise + validate preview (openpyxl round trip, issues mapped to changes); round-trip fidelity tests with a synthetic copy of the real export layout | M2 |
| M4 | Submit -> draft (`via="manual"`, `base_version_id`); base-drift block; publish-time acknowledgement when the base is stale | M3 |
| M5 | Portal: Records, Add/Edit/Remove forms, revision panel, accessibility and browser checks | M4 |
| M6 | Method 2 portal picker (if chosen in Q6) | M0 |
| M7 | End-to-end tests (two editors, drift, rollback after a manual publish), docs, security review | M5 |

Each phase: backend tests, lint, strict types, portal tests, and a real-browser check.
No change to the kiosk, the Excel upload path, or existing permissions.
