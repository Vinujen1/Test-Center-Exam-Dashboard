# Requirements

_Approved 2026-11-23; revised 2026-11-23 (record completeness, staff administration,
deployment boundaries); revised 2026-12-01 (staff sign-in design, local-only staff
administration, download permission pending)._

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
| Download the active workbook (contains student data) ¹ | ✅ | ✅ |
| Publish a schedule | | ✅ |
| Roll back to a previous schedule | | ✅ |
| Manage verified room mappings | | ✅ |

¹ Staff keep the download because the Excel correction workflow depends on it
(download active -> edit in Excel -> upload as a new draft). Restricting it to Admin is
a **pending operational decision requiring manager approval**
([authentication.md](authentication.md) §7).

**Manual examination entry (proposed 2026-12-01, not approved).** Staff add, correct
and remove records in the portal; changes compile to a new draft workbook through the
same validation and Admin publishing as an upload. The active schedule is never edited
in place. Open decisions (student names, per-record exam dates, record-level
visibility): [manual-entry.md](manual-entry.md) §9.

**Sign-in and sessions (decided 2026-12-01; design in [authentication.md](authentication.md))**

- Entra ID **authenticates**; the staff app runs the sign-in **on the server**
  (OpenID Connect authorization-code flow with PKCE, MSAL Python, confidential client),
  checks the ID token once at sign-in (issuer, audience, expiry, nonce, tenant, roles),
  then issues its own HttpOnly session. The staff API **authorizes** every request by
  role. The UI hiding a button is never the security control.
- **No Microsoft token** (ID, access or refresh) is ever given to browser JavaScript,
  browser storage or URLs.
- Staff sessions end after **30 minutes idle** or **8 hours** in total (proposed; IT may
  shorten). The session ID changes at sign-in; state-changing requests need the CSRF
  token; logout ends both the app session and the Microsoft session in that browser.
- Initial sign-in prompt: **account selection** (`select_account`), subject to IT
  requirements. Account selection does **not** guarantee fresh authentication; if IT
  requires it, a sign-in frequency policy or `prompt=login` is used.
- No custom passwords; no credentials stored in the repository, the application data or
  Excel.
- No admin login or admin feature inside the student kiosk; the kiosk never contacts
  Entra.
- Microsoft sign-in is **not enabled until university IT approves** the app
  registration, credential, MFA and device configuration, and real student data is not
  used until the privacy review approves it. Until then: synthetic data and
  **test-only authentication** that cannot be enabled in production.

## 9. Deployment

**Student exam-information station (decision 2026-11-24: laptop, not a dedicated kiosk)**

- Runs on a **university-managed Windows laptop** set up at the Test Centre and shared by
  students, supervised by staff during exam periods. "Kiosk" remains the name of the
  student application, not a dedicated device.
- Locally hosted only: one FastAPI process bound to `127.0.0.1` serves the API and the
  static student UI; the schedule comes from the locally published Excel workbook.
  No Vercel, no public website, no SQL/SQLite or other database.
- Input: the laptop's **keyboard and mouse/trackpad** (the on-screen keypad also works with
  a mouse). Physical digit keys and Enter submit; Tab reaches every control; the map
  accepts arrow keys, `+`, `-` and `0`.
- **Browser in full-screen**: open `http://127.0.0.1:8000` in Edge full-screen (F11) or
  Edge kiosk mode (`msedge --kiosk http://127.0.0.1:8000 --edge-kiosk-type=fullscreen`).
  Verified layouts: 1920×1080, 1536×864, 1366×768 and 1280×720 browser viewports
  (covers 1080p laptops at 100/125/150% Windows scaling). A normal window with toolbars on a
  1366×768 laptop leaves ~657 px of height, below the side-by-side minimum (700 px); the
  page then stacks and scrolls, which still works but is not the approved layout.
- **Privacy on a shared laptop** (all automatic; nothing is ever stored):
  - 60-second inactivity reset (unchanged). Mouse clicks, mouse wheel and key presses
    count as activity; mere mouse movement does not, so a bumped trackpad cannot keep a
    student's information on screen.
  - The session is cleared immediately when the page is hidden: window minimised,
    switched away from (Alt+Tab / another tab), screen locked, or page left.
  - After sleep or a closed lid lasting longer than 60 seconds, the session ends on wake.
- Laptop configuration (Phase 9, university IT): BitLocker, Defender, firewall (no inbound
  access to port 8000), a standard non-admin user for students, screen-lock policy, power
  settings that keep the laptop awake during exam sessions, and physical security
  (cable lock) since the device is portable.

**Staff administration (local-only, decided 2026-12-01)**

    Staff portal (Edge, staff Windows account)
        -> staff app on 127.0.0.1:8100 (sign-in, roles, audit)
        -> local data/ folder (Excel drafts, immutable versions, active pointer)
        -> kiosk watcher (read only, hash-checked) -> kiosk on 127.0.0.1:8000

- The staff portal and its backend are a **separate process and security boundary**
  from the kiosk, on the same laptop. Neither server is reachable from other computers,
  and neither is ever exposed to the network.
- Schedules stay **Excel-based**: staff upload or drop workbooks, they are validated,
  and an Admin publishes; the kiosk loads only the active, validated version.
- Students and staff use **separate Windows accounts**; the student account cannot
  open the staff portal (Edge policy, pending IT).
- **Out of current scope** (optional future considerations): SharePoint / Microsoft
  Graph storage with kiosk pull-sync, and a hosted staff server in a
  university-approved environment.
