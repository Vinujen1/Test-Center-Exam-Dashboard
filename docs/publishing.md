# Schedule Publishing (Phase 6)

How staff change the schedule the kiosk serves, **without changing code**.
Local prototype: a staff-only command line. The web portal comes in Phase 7A and will
call the same publishing service.

## The pipeline

```mermaid
flowchart LR
  I["data/incoming/*.xlsx<br/>(staff drop files)"] -->|stage| D["draft: IMPORTED"]
  D -->|validate automatically| V{"VALIDATED or REJECTED"}
  V -->|"publish (explicit, reason)"| P["versions/&lt;v-id&gt;/<br/>immutable copy + version.json"]
  P -->|"atomic replace"| A["active.json -> ONE version"]
  H["older versions"] -->|"rollback (explicit, reason)"| A
  A -->|"kiosk polls every 5 s<br/>(hash check, atomic swap)"| K["running kiosk"]
```

| State | Where | Students see it? |
|---|---|---|
| Imported draft | `publish/drafts/<d-id>/` | No |
| Validated draft | same, `state: validated` + report | No |
| Rejected draft | same, `state: rejected` + reason | No, and it can never be published |
| Approved publication | `publish/versions/<v-id>/` (never modified) | Only while active |
| Active schedule | `publish/active.json` names one version | **Yes** |
| Previous versions | other `versions/` folders | No, unless rolled back to |

## The uploads folder: the day-to-day workflow (ON by default)

Staff copy Excel workbooks into **one** folder, `data\uploads\`, and nothing else.
No dated folders, no portal, no restart, no command.

```mermaid
flowchart LR
  U["data/uploads/*.xlsx<br/>(staff copy files)"] -->|"settled copy<br/>(same size+time 3 s, opens)"| C{"validate ALONE<br/>(same parser)"}
  C -->|rejected| R["REJECTED<br/>nothing changes"]
  C --> M{"combine with<br/>TODAY's schedule"}
  M -->|"changed / overlapping /<br/>removed record"| X["CONFLICT<br/>nothing changes"]
  M -->|"nothing new"| N["already imported"]
  M -->|"new records"| P["publish: new version,<br/>exam_date = today,<br/>atomic active.json"]
  P --> K["kiosk loads it NOW<br/>+ looks up every student"]
  K --> S["published -> loaded -> verified"]
```

**Owner.** The **kiosk process** (`python -m app`) runs the importer on a background
thread, because the kiosk is the service that is always running. The Staff Portal never
reads `data\uploads\`, so there is exactly one owner. Every scan also holds
`publish\.import.lock`, the lock the Staff Portal's `incoming\` importer takes, so the two
importers never combine-and-publish at the same time. (`app/publishing/uploads.py`)

**Which day.** A workbook belongs to the **local date (this PC's clock and time zone) on
which its content is first imported**. Nothing is read from the file name. The ledger
`publish\uploads-ledger.json` remembers, per file, the content (SHA-256) and the exam day
it was imported for, so:

| What staff do | Result |
|---|---|
| Copy a new workbook | Imported for **today** |
| Leave yesterday's workbooks in the folder | Nothing: they stay yesterday's. After midnight the kiosk stops serving yesterday's schedule by itself |
| Restart the PC / services | Nothing is imported twice |
| Copy the same file again (same bytes) | Nothing: "already imported" |
| Open yesterday's workbook and save it without changing a record | Nothing: same records, so it is still yesterday's |
| Overwrite a file **imported today** with a corrected copy | Added records are applied. A changed or removed record rejects the **whole** file (CONFLICT); nothing changes |
| Reuse a name day after day with **new** records | Imported for today |
| A file that could not be imported before its day ended (computer off, file locked all evening) | **Not** moved to the next day by itself; reported. Save it again, or copy it in under a new name, to import it for today |
| Delete a workbook from the folder | Its students stay published (records are only removed by a manager, below) |

Combining rules are exactly those of the dated folders below: identical record skipped;
same course with another time/room, or an overlapping exam, rejects the file; a file
that contradicts itself is rejected.

**Status for staff (no logs needed).**

- `data\uploads\IMPORT-STATUS.txt`: one line per workbook in plain words (written by the
  kiosk; rewritten when something changes).
- `Check-Status.cmd` (`diagnose.ps1`): "Uploads folder importer running" and the last
  10 workbooks with their outcome.
- Staff Portal > Validation results > *Incoming folder activity*: the same outcomes,
  shown as `uploads\<name>`.

| Status (ledger) | Meaning |
|---|---|
| `detected` | Seen; waiting for the copy to finish |
| `waiting` | Cannot be opened: still being copied, or open in Excel (`file_in_use_long` after 2 minutes: staff are asked to close it) |
| `processing` | Being validated, combined and published (recorded BEFORE publishing) |
| `retrying` | A temporary Windows file-access error; retried after 15 s, 30 s, 60 s, 120 s |
| `published` | Live: published, **loaded** by the kiosk and **verified** (every student in the file found by a lookup) |
| `published_unconfirmed` | Published, but the kiosk has not confirmed it yet; re-checked every 30 s |
| `no_new_records` | Already imported: every record was already in today's schedule |
| `conflict` / `rejected` | Rejected; nothing changed |
| `failed` | Needs attention: gave up after 5 attempts, or its day ended (`not_imported_before_day_ended`) |

**Reliability.** The publication itself uses the existing pipeline unchanged (staged
version folder renamed into place, atomic `active.json`, Windows file-lock retries in
`fsutil.py`, publication lock, audit). On top of that: a write-ahead `processing` record
(a crash or restart mid-import resumes; if the version was already published, the
re-run finds nothing new and reports `published` / `recovered`, never a duplicate);
bounded retries; one failing file never stops the others.

**Privacy.** File names can contain a student number, so the ledger is keyed by a hash of
the name, and the name is stored and shown only with every run of 7+ digits replaced by
`[number]`. Logs use an 8-character key, never the name.

**Configuration.** `KIOSK_UPLOADS_AUTO_IMPORT=true` (the default). Uses the existing
`KIOSK_IMPORT_POLL_SECONDS` (3) and `KIOSK_IMPORT_SETTLE_SECONDS` (3). `false` turns the
folder off (the kiosk then never writes to `data\publish\`).

### Correcting a schedule (managers)

The uploads folder **adds**; it never overwrites or removes a published record. To change
or remove one:

1. **A whole file was wrong** (wrong day, wrong export): Staff Portal > **Version
   history** > the version before it > **Roll back** (Admin). The kiosk follows within
   seconds. The wrong file, still in `data\uploads\`, is **not** imported again (it is
   unchanged); delete it so nobody is confused. Later uploads today build on the
   rolled-back schedule.
2. **One record is wrong** (room, time): Staff Portal > Dashboard > **Download current Excel**
   (Admin), correct the record in Excel, **Upload Excel**, read the validation report,
   **Publish** with a reason. Later workbooks copied into `data\uploads\` today are added
   to this corrected schedule.
3. Do not try to correct by re-copying a changed file into `data\uploads\`: it is
   rejected as a conflict on purpose (IMPORT-STATUS.txt says so).

Note: a schedule published by hand in the Staff Portal is **undated** (existing
behaviour). On a later day it is replaced as soon as that day's first workbook is
imported; until then the kiosk keeps serving it. On a day without uploads after a manual
correction, roll back to that day's own version, or copy that day's workbooks in early.

### Migration (existing installations) and coexistence

Nothing existing is moved, deleted or re-imported:

- `data\uploads\` is created empty when the updated kiosk starts. Existing files in
  `data\incoming\` (root and dated folders), `data\publish\` (versions, `active.json`,
  `dated\`, ledgers, audit, history) are untouched and keep working exactly as before.
- The live schedule after the update is the one that was live before it.
- Future-dated schedules prepared with the dated folders stay stored and go live on their
  day; workbooks copied into `data\uploads\` on that day are **added** to them.
- Do **not** copy old workbooks from `data\incoming\` into `data\uploads\`: they would be
  imported for **today**. Copy only today's workbooks.
- The dated folders (`data\incoming\YYYY-MM-DD\`, `KIOSK_AUTO_IMPORT_DATED_FOLDERS`) stay
  available as the **advanced** way to prepare a future day.

Steps: stop the services (`Stop-TestCentre.cmd`), update the code, start them
(`Start-TestCentre.cmd`), run `Check-Status.cmd` ("Uploads folder importer running"),
then copy one test workbook with a **fictional** student number into `data\uploads\`
and look it up.

**Undo the change:** set `KIOSK_UPLOADS_AUTO_IMPORT=false` in `backend\.env` and restart
(or deploy the previous code). Schedules already published from `data\uploads\` are
normal versions: they stay in the history and can be rolled back like any other. The
extra files (`data\uploads\`, `publish\uploads-ledger.json`) can be left in place.

If `publish\uploads-ledger.json` is ever damaged, it is kept as
`publish\uploads-ledger.damaged-<time>.json` for IT and a new one is started. Workbooks
already in `data\uploads\` that were last changed **before today** are then **not**
imported (they may be an earlier day's); IMPORT-STATUS.txt says "NOT IMPORTED - the import
record was lost". If one of them is really for today, save it again. Workbooks changed
today are imported normally (records already in today's schedule are skipped).

## Importing from the incoming folder (no command needed)

1. Copy a workbook into `data\incoming\` (File Explorer is fine).
2. The **staff app** (`python -m app.admin`) checks the folder every few seconds while it
   runs (`KIOSK_IMPORT_POLL_SECONDS`, default 3). A file is read only after its size and
   timestamp have stayed the same for `KIOSK_IMPORT_SETTLE_SECONDS` (default 3) and
   Windows no longer has it locked, so a half-copied file is never imported.
3. It becomes a **draft** through the same validation as a portal upload. Staff see it on
   **Validation results** (panel *Incoming folder activity*, with **Refresh**), with its
   status: *Draft created* (ready for review, or cannot be used), *Already imported*
   (same contents as an existing draft), or *Refused* (not a workbook, too large, a link).
4. An **Admin** publishes it from **Publish schedule**. Nothing in the folder is ever
   published automatically, and the active schedule is never replaced by the importer.

Rules: `~$` Excel lock files, hidden files and non-`.xlsx` files are ignored; an
unchanged file is never imported twice (`publish/import-ledger.json`); saving a new
version of the same file imports it once more; a broken file is recorded and the
watcher carries on. The kiosk app never watches the folder. To run the importer
without the staff app (e.g. as its own Windows service):
`python -m app.publishing watch` (a lock stops two importers working at once). To turn
the staff app's watcher off: `KIOSK_STAFF_FOLDER_IMPORT=false`.

## Automatic import from dated folders (trusted folder, OFF by default)

**Deployment setting:** `KIOSK_AUTO_IMPORT_DATED_FOLDERS=true` (default `false`). Turn it on
only when (1) IT has restricted **write** access to `data\incoming` to authorised Test
Centre staff (ACLs below) and (2) the institution has approved publishing without an Admin
review. While it is on, anyone who can write to that folder changes what students see.

```
data\incoming\2026-12-10\morning.xlsx      folder name = exam date (YYYY-MM-DD)
data\incoming\2026-12-10\late-adds.xlsx    same date: combined with the morning file
data\incoming\2026-12-11\day2.xlsx         a future date: stored, live on 11 Dec
data\incoming\anything.xlsx                 NOT dated: draft for an Admin (as before)
```

What happens to each workbook in a dated folder (staff app or `watch` running):

1. Waits until the copy has finished; an unchanged file is never imported twice.
2. Validated **on its own** with the same parser as every upload (the Test Centre export
   layout: blank row 1, headers on row 2, records from row 3; `Faculty Name` is carried
   along). An unusable workbook is **rejected**: nothing changes.
3. **Combined** with that day's current schedule, per student:

   | New record compared with the day's schedule | Result |
   |---|---|
   | Identical (same course, start, end, room) | Duplicate: skipped (safe to copy a file twice) |
   | Same course, different time or room | **Conflict** |
   | Different course, overlapping time | **Conflict** |
   | Anything else | Added |
   | *Replaced file only* (same folder + name, new contents): a record the earlier version put in the schedule is missing | **Conflict** (`removed_record`) |

   "That day's current schedule" for **today** is what students see right now, including a
   schedule an Admin published by hand today (its students are kept, never replaced); for
   a future day it is the schedule stored for that day.

   **Any conflict rejects the whole file**; the schedule stays exactly as it was. Records
   are never overwritten or removed by this workflow: to correct or remove one, use the
   Admin-approved upload, or roll back.
4. The combined day schedule is written as a new workbook in the same layout and goes
   through the normal pipeline: draft, validation, **new immutable version**, atomic
   `active.json` switch, audit entry. Every version stays available for rollback.
5. **Today's date:** live immediately (the kiosk picks it up within ~5 s, no restart).
   **Future date:** stored and made live when that day begins. **Past date:** refused.

The kiosk serves a dated schedule **only on its date** (local time of the Test Centre
computer). At midnight it switches **by itself**: if a schedule was stored for the new
day (`publish/dated/YYYY-MM-DD.json`) it serves that one within one poll, even if the
staff app is not running; otherwise it shows "not available, please see Test Centre
staff". The staff app (or `python -m app.publishing watch`) then records the switch in
`active.json` and the audit log. Kiosk and staff app use the same rule
(`todays_choice` in `app/publishing/autoimport.py`), so they cannot disagree.

Import records: `publish/import-ledger.json` holds each file's **latest** outcome (it is
how an unchanged file is recognised). `publish/import-history.jsonl` is **append-only**
and keeps **every** outcome, including each version of a replaced file. Dated workbooks
whose records went into a schedule are kept in `publish/received/<sha256>.xlsx`, so that a
later replacement of the same file can be compared with them. A file replaced before this
was recorded can only add records. None of these files ever contain student numbers
(file names, hashes, counts and codes only), except the kept workbooks themselves, which
are protected like `drafts/` and `versions/`.

Who wins on the same day: the most recent action. An Admin publication or rollback made
today is never undone by the day roll-over; a later automatic import for today goes live
on top of the day's schedule (or of the version an Admin rolled back to).

The **Validation results** page lists each dated file with its exam date and outcome:
*Live now*, *Scheduled*, *Nothing new*, *Rejected: conflict* (with counts),
*Rejected: date has passed*, or the validation reason.

## Commands (run from `backend/`)

```bash
# 0. Put a synthetic schedule in the approved folder
.venv/Scripts/python -m devtools.synthetic_schedule --seed 101 --out ../data/incoming/day1.xlsx

.venv/Scripts/python -m app.publishing incoming              # 1. list waiting files
.venv/Scripts/python -m app.publishing stage day1.xlsx       # 2. copy + validate + report
.venv/Scripts/python -m app.publishing report <draft-id>     # 3. review the issues again
.venv/Scripts/python -m app.publishing publish <draft-id> --reason "Exam day 1"   # 4. go live
.venv/Scripts/python -m app.publishing status                # 5. what is live?
.venv/Scripts/python -m app.publishing versions              # 6. history
.venv/Scripts/python -m app.publishing rollback <version-id> --reason "Wrong file"  # 7
.venv/Scripts/python -m app.publishing verify                # integrity check
.venv/Scripts/python -m app.publishing recover               # after a crash mid-publish
```

`publish` and `rollback` ask you to type `YES` (use `--yes` in scripts). Reasons are
limited to 200 characters and may not contain a nine-digit number.

**Verifying the kiosk switched:** the kiosk log prints `Kiosk now serving v-...`
within about 5 s, and `status` shows the same version id. A lookup of a synthetic
student who exists only in the new file returns `found`.

## Active development dataset (2026-11-24)

The manager-supplied `Copy of Sample.xlsx` (approved sample data; the original stays
untouched in the project root, git-ignored) was copied to `data/incoming/copy-of-sample.xlsx`
and published as `v-20261125T020541Z-0532c9e2`. The two synthetic demo versions remain in
`versions/` for rollback. Its validation report: 6 rows, 6 students, 0 incomplete;
rooms: Test Center x3 and SHA 356 on the map, SAS and U Class not on the map (staff message).

## When is a restart needed?

| Change | Restart? |
|---|---|
| Publish a new version / roll back | **No.** The kiosk checks `active.json` every `KIOSK_PUBLISH_POLL_SECONDS` (default 5) |
| Kiosk restarted (reboot, update) | It loads the active version at startup automatically |
| Changing `KIOSK_*` settings, code, or the frontend build | Yes |
| `KIOSK_SCHEDULE_PATH` (development override) is set | Publications are ignored until it is removed and the kiosk restarted |
| `KIOSK_PUBLISH_POLL_SECONDS=0` | New publications need a restart |

## Failure behaviour

| Situation | Result |
|---|---|
| Unreadable/unsafe/structurally invalid file, or zero valid student IDs | Draft `rejected`; cannot be published |
| Incomplete records (missing course/time/room) | Kept and reported; never a reason to reject |
| Two publishes at once | Serialised by a lock file; the second waits (up to 10 s) |
| Crash during publish | Either the old or the new version is active; run `recover` to remove leftovers |
| Another program (antivirus, Search indexer, backup) briefly has a publication file open | Each file step (version/draft folder rename, `active.json` swap, reads, audit/ledger appends, lock files) is retried for up to ~5 s; a success after retries is logged at INFO as `File <operation> on <category> succeeded after N retry(ies)`. If it persists, nothing goes live, the staff log names the step (`Dated import failed: PermissionError during rename_dir on versions/staging (winerror 5, 60 attempt(s))`; categories only, never file names), and the importer tries the file again after 5 minutes. A `.staging-*` leftover is harmless; `verify` lists it and `recover` removes it |
| A stored file was modified | Its SHA-256 no longer matches: kiosk refuses it and keeps the current schedule; `verify` reports it |
| `active.json` damaged | Kiosk keeps serving what it has (503 after a restart); `verify` reports it; publishing or rolling back rewrites it |

The kiosk never falls back to an older version on its own: an older version may be a
different exam day. Staff decide, with `rollback`.

## Files and permissions (university-managed Windows PC)

```
<project>\data\              git-ignored
  incoming\                  staff: Modify   | kiosk service account: none
  publish\                   staff publishers (Admin): Modify | kiosk service account: Read
```

Suggested ACLs (applied by IT; group and account names are examples):

```bat
icacls data\publish /inheritance:r /grant:r "KIOSK\ExamScheduleAdmins:(OI)(CI)M" ^
  "KIOSK\kiosk-svc:(OI)(CI)RX" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F"
icacls data\incoming /inheritance:r /grant:r "KIOSK\ExamScheduleStaff:(OI)(CI)M" ^
  "KIOSK\ExamScheduleAdmins:(OI)(CI)M" "SYSTEM:(OI)(CI)F" "Administrators:(OI)(CI)F"
```

- With `KIOSK_UPLOADS_AUTO_IMPORT=true` (default) the **kiosk process publishes** what is
  copied into `uploads\`, so its account needs **Modify** on `publish\` and `uploads\`
  (on the Test Centre PC both services run as the same signed-in account, so nothing
  changes). **Write access to `uploads\` is the authorisation to publish today's
  schedule**: grant Modify on `uploads\` only to authorised Test Centre staff, never to
  students. The kiosk still has no HTTP endpoint that writes anything.
- With `KIOSK_UPLOADS_AUTO_IMPORT=false` the kiosk process only **reads** `publish\`.
- With `KIOSK_AUTO_IMPORT_DATED_FOLDERS=true`, **write access to `incoming\` becomes the
  authorisation to publish dated schedules.** Grant Modify on `incoming\` only to the
  accounts allowed to publish (e.g. only `ExamScheduleAdmins`), never to students or to
  the kiosk service account.
- Today, **write access to `publish\` is the authorisation to publish**. The CLI records
  the Windows user name as a `local-cli` actor; it is not, and does not claim to be, an
  Entra sign-in.
- BitLocker on the kiosk disk protects the copies at rest (Phase 9).

## Phase 7 reuse

The staff API builds an `Actor` from the signed-in session (today: development test
identities; Phase 7B: the roles read from the Microsoft ID token at sign-in, see
[authentication.md](authentication.md)) and calls
`PublishingService.stage/validate/publish/rollback` unchanged:

- `ExamSchedule.Staff` -> view, stage, validate, **download** the active workbook
- `ExamSchedule.Admin` -> everything Staff can do + publish, rollback

Staff keep the download because the correction workflow (download -> edit in Excel ->
upload as a new draft) depends on it; restricting it to Admin is a pending manager
decision. Decided 2026-12-01: the `publish\` folder stays on the Test Centre laptop.
SharePoint sync is an optional future consideration, not current scope.
