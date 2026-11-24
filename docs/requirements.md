# Requirements

_Approved 2026-11-23; revised 2026-11-23 (record completeness, staff administration,
deployment boundaries)._

This file is the source of truth for **what** the system does. Architecture lives in
[architecture.md](architecture.md); controls in [security.md](security.md); the
phase plan in [development-phases.md](development-phases.md).

## 1. Purpose and the two workflows

An **Exam Information and Room Navigation Kiosk**, plus a separate **staff
administration** workflow for managing the schedule it serves. The kiosk is *not* a
check-in or attendance system and records nothing about who used it.

**Student workflow**

    Student -> Ontario Tech kiosk -> FastAPI (local) -> active Excel schedule (in memory)
            -> exam information -> SHA Level 3 floor map

Students can only:

1. Enter their student number.
2. Retrieve the exam information available for it.
3. See their assigned room or area.
4. View the complete SHA Level 3 map with the destination highlighted and
   directional arrows from the kiosk.
5. Be returned to the start screen automatically after **60 seconds** of inactivity.

No student login, MFA, or attendance tracking (prototype). **Synthetic records only**
until student-number-only lookup is approved for real student information.

**Staff administration workflow** (§8)

    Authorized staff -> Microsoft Entra ID (sign-in + MFA) -> staff portal
                     -> protected administration API -> Excel schedule management

## 2. Rooms, not seats

- Seat and workstation numbers are **never displayed, stored in the lookup model, or
  routed to**.
- The `Seat Number` column is read **only** when it explicitly contains a room
  identifier (e.g. `Test Room = SAS`, `Seat Number = Room 345`). It is then treated as a
  room reference, never shown as a seat assignment.
- If the room is missing or cannot be reliably mapped to the floor plan, show the area
  as written (if any) and **"Please see Test Centre staff for assistance."**
- **No invented room mappings.** Every map location must be verified on site (Phase 5).

## 3. No exam date in the spreadsheet

- The spreadsheet has no date column, and none is required. Students never choose a date.
- Staff load the correct schedule before activating the kiosk on each exam day; the
  kiosk always uses the **currently active** validated schedule.
- Staff-facing record of the active file: name, SHA-256 fingerprint, load time, and an
  optional staff-entered exam-day date (informational only, never used to filter).

## 4. What a student sees

| Shown | Never shown |
|---|---|
| Student number (echo of what they typed) | Student name |
| Course code and course title | Seat / workstation number |
| Exam start and end time | Accommodation details |
| Assigned exam room or area | Faculty / instructor, comments, check-in/out times |

- Students with several exams see all of them, ordered by start time.
- A field missing from the schedule shows **"Not provided"**.
- A missing or unresolvable room shows **"Please see Test Centre staff for assistance."**
- If the schedule contradicts itself for a student (conflicting or overlapping entries,
  end time before start time), the kiosk shows what it has **and** refers the student
  to staff.
- Not-found message, verbatim:
  **"No exam information found. Please see Test Centre staff for assistance."**

## 5. Schedule data rules (Phase 2)

| Situation | Behaviour |
|---|---|
| Valid nine-digit student number | Row **always kept**, whatever else is missing |
| Course code / title, start / end time, or room missing or unreadable | Field stored as absent ("Not provided"); row kept; reported as *incomplete* |
| Missing or invalid student number | Row cannot be matched: excluded and reported **separately** as *unmatchable* |
| Distinct exams for the same student | All preserved |
| Exact duplicate rows | Merged (nothing lost) and reported for staff review |
| Same course twice with different details, or different exams at overlapping times | Both kept, student flagged for staff, reported for review |
| End time not after start time | Start time kept (independently valid); end time treated as invalid ("Not provided"); student flagged for staff review |
| No `Seat Number` column in the sheet | Accepted: the column is optional and only ever supplies an explicit room reference |
| Many incomplete or unmatchable rows | **Never** a reason to reject the schedule |
| Structurally invalid, unreadable, or unsafe file | Rejected; the active schedule keeps serving |
| No row at all with a valid student number | Rejected (it could answer no student) |

Names, accommodation, faculty and comments never enter the lookup model.

## 6. UI references

`Front UI.png` (start screen) and `Final Exam Student Page.png` (result screen) in the
project root are the approved visual references (Phase 4). Preserve:

- Ontario Tech logo and branding; navy, orange, and white; clean and minimal
- Header: "Ontario Tech University — Test Centre | Exam Information"
- Visible 60-second countdown
- Exam information in a horizontal band above the map
- Full floor map in the lower portion; orange highlight around the assigned room;
  directional arrows from the kiosk's position to the destination

The result screen is adapted to **remove the student name** and emphasise student
number, course, exam time, and destination. No unnecessary redesign.

## 7. Student lookup

- Input: student number only. This is an **information lookup, not identity
  verification**.
- FastAPI validates the format, searches the active schedule, handles not-found and
  multiple records, returns only the permitted fields, and never exposes the file.
- Rate limiting, privacy protections, and automatic session clearing are required.

**API contract (implemented, Phase 3): `POST /api/v1/lookup`**. Full detail:
[api-design.md](api-design.md).

Request: `{"student_number": "999200001"}` (a JSON *string*; surrounding spaces allowed).

| Status | When | Body |
|---|---|---|
| 200 | Found | `{"status":"found","student_number":…,"exams":[{course_code, course_title, start_time "HH:MM", end_time, location {area, room} or null}],"needs_staff":bool,"message":null or see-staff text}` |
| 200 | Valid format, not in schedule | same shape: `status "not_found"`, `exams []`, `needs_staff true`, verbatim not-found message |
| 422 | Not exactly nine digits, wrong type, extra fields, not JSON | `{"detail": "Please enter a valid nine-digit student number."}` (input never echoed) |
| 429 | More than 30 lookups (of any outcome) in the last rolling 60 s | fixed message + `Retry-After` seconds |
| 503 | No valid schedule loaded | fixed "not available, see staff" message |

Missing values are `null`; the UI renders them as "Not provided" (location `null` ->
"Please see Test Centre staff for assistance."). `needs_staff` is true for not-found,
conflicting/overlapping records, end-before-start, or any exam without a room.

## 8. Staff administration

The staff portal will eventually allow:

1. Microsoft university account sign-in (Microsoft Entra ID).
2. MFA, enforced through Microsoft Entra Conditional Access policies.
3. Role-based access control.
4. Excel schedule uploads.
5. Validation reports and previews.
6. Viewing incomplete, unmatchable, and conflicting records.
7. Publishing an approved schedule.
8. Checking the active schedule.
9. Viewing import history.
10. Restoring previous schedules.
11. Managing verified room mappings.

**Application roles** (Entra app roles, delivered in the token's `roles` claim):

| Permission | `ExamSchedule.Staff` | `ExamSchedule.Admin` |
|---|:-:|:-:|
| View schedules, active schedule, history | ✅ | ✅ |
| Upload files, view validation reports and previews | ✅ | ✅ |
| Publish a schedule | | ✅ |
| Roll back to a previous schedule | | ✅ |
| Manage verified room mappings | | ✅ |

- Entra ID **authenticates**; the administration API **independently validates** every
  access token (signature, issuer, audience, expiry) and **authorizes** by role.
  The UI hiding a button is never the security control.
- No custom passwords; no credentials stored anywhere in the application or in Excel.
- No admin login or admin feature inside the student kiosk.
- Production Entra ID and Microsoft Graph integration are **not implemented until
  university IT approves** them. Until then: a local staff prototype with synthetic
  data and **test-only authentication** that cannot be enabled in production.

## 9. Deployment

**Student kiosk**

- Runs locally on a university-managed Windows computer in Windows kiosk mode
  (Assigned Access), supervised during exam periods.
- FastAPI and the student frontend run locally, bound to `127.0.0.1`.
- No public student website. No SQL or SQLite database.

**Staff administration (proposed production)**

    Staff portal -> authorized admin backend -> approved SharePoint storage
                                                      |
                              secure kiosk synchronization (kiosk pulls)
                                                      v
                                                   kiosk

- The staff portal and its backend are a **separate security boundary** from the kiosk.
- The kiosk's `127.0.0.1` server is **not** reachable from other computers and must
  **never** be exposed to the network to serve staff.
- The kiosk obtains published schedules by **pulling** from approved storage
  (outbound only), validating them locally with the Phase 2 parser, and keeping its
  last known good schedule offline.
- **Dependency:** the staff portal and admin backend likely need a separate,
  university-approved hosting environment. This must be confirmed with IT.
