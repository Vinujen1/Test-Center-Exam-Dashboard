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

- The kiosk process only **reads** `publish\`; it cannot publish even if compromised.
- Today, **write access to `publish\` is the authorisation to publish**. The CLI records
  the Windows user name as a `local-cli` actor; it is not, and does not claim to be, an
  Entra sign-in.
- BitLocker on the kiosk disk protects the copies at rest (Phase 9).

## Phase 7 reuse

The staff API will build an `Actor` from a validated Entra token
(`ExamSchedule.Staff` -> view/stage/validate; `ExamSchedule.Admin` -> + publish/rollback)
and call `PublishingService.stage/validate/publish/rollback` unchanged. Where the
`publish\` folder lives (kiosk PC vs. SharePoint sync target) is a Phase 7C decision.
