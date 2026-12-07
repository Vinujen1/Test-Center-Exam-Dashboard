# Ontario Tech Test Centre — Exam Information Dashboard

**Local Windows application for exam-room lookups.** Staff manage Excel schedules on the laptop; students use the kiosk on the laptop or, when approved, on two iPads over local Wi-Fi. There is **no public website or cloud database** in this setup.

> **Current status: prototype / synthetic-data testing only.** LAN mode does not encrypt traffic. Do **not** use real student records until university approval, secure staff sign-in, HTTPS, protected storage and network access have been completed.

## Quick start — already installed

You need **two running applications**: the student kiosk (port 8000) and the staff/importer application (port 8100).

1. Open **two PowerShell windows** on the laptop.
2. In the first window, run the student kiosk:

   ```powershell
   cd "C:\PATH\TO\Test Center Exam Dashboard\backend"
   .\.venv\Scripts\python.exe -m app
   ```

3. In the second window, run the Staff Portal and Excel importer:

   ```powershell
   cd "C:\PATH\TO\Test Center Exam Dashboard\backend"
   .\.venv\Scripts\python.exe -m app.admin
   ```

4. Open the **Staff Portal** on the laptop: <http://127.0.0.1:8100>.
5. Open the **student kiosk**:
   - **LAN mode off:** <http://127.0.0.1:8000>
   - **LAN mode on:** `http://<LAPTOP-WIFI-IP>:8000` (the same address on the laptop and approved iPads).

Replace `C:\PATH\TO\Test Center Exam Dashboard` with the actual folder on **that** laptop. **Leave both processes running.** The Staff Portal is deliberately **not** available from the iPads.

**After a shutdown or Windows restart:** you must start both processes again **unless** the startup tasks have been separately installed and verified. Screen-off/Windows-locked is normally fine; Windows Sleep makes the kiosk unavailable.

---

## 1. Install on a different Windows laptop (from scratch)

### Before copying

- Get the **latest project source**, including the LAN changes and startup/diagnostic scripts from your working local checkout. **The GitHub copy might be behind local changes.**
- Use an institution-approved transfer method. **Never upload student Excel files or `backend/.env` to GitHub.**
- If transferring existing schedules is authorized, stop both applications and copy **the entire `data/` directory together**, including `incoming/`, `publish/`, `active.json`, versions and import ledger. Do not copy only `active.json`.
- Transfer `backend/.env` separately only through an approved secure method, or create a new one on the destination laptop. Review machine-specific values.
- Do **not** copy `.venv/`, `node_modules/`, `.next/` or caches as replacements for installing dependencies.

A convenient destination is a **local, non-synced** folder such as `C:\TestCentre\`. Avoid OneDrive-synced project folders for examination data.

### Requirements

- Windows PowerShell
- **Python 3.12** (recommended to match the tested environment)
- **Node.js 20.9 or newer**, including npm
- Permission to install dependencies and use local ports 8000/8100
- Local project files including `backend/`, `frontend/`, `staff-portal/`, `shared/` (if present), `docs/` and the root configuration files

Check the tools:

```powershell
py -3.12 --version
node --version
npm --version
```

If `py -3.12` fails, install Python 3.12 before proceeding. Do not silently switch Python versions.

### One-time setup commands

Run these from **the copied project**:

```powershell
cd "C:\TestCentre\backend"

py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"

cd ..\frontend
npm ci
npm run build

cd ..\staff-portal
npm ci
npm run build
```

If your project is installed somewhere else, replace `C:\TestCentre` with that path. The staff and student frontends are **built once** for normal use; Node.js does not need to keep running afterward.

### Create the local configuration

From the new laptop:

```powershell
cd "C:\TestCentre\backend"
if (!(Test-Path ".env")) { Copy-Item ".env.example" ".env" }
notepad .env
```

For **synthetic-data development testing**, verify these settings in `backend/.env` (only one active definition of each):

```dotenv
KIOSK_ENV=development
KIOSK_ADMIN_AUTH=development
KIOSK_LAN_ENABLED=false
KIOSK_AUTO_IMPORT_DATED_FOLDERS=false
```

- `KIOSK_LAN_ENABLED=false` is the safe default for first startup.
- `KIOSK_AUTO_IMPORT_DATED_FOLDERS=false` means adding an Excel file does **not** publish without Admin approval. Turn it on only for an explicitly approved trusted-folder workflow.
- **Remove/comment out** `KIOSK_SCHEDULE_PATH` and `KIOSK_SCHEDULE_EXAM_DATE` unless you intentionally want a fixed development dataset: `KIOSK_SCHEDULE_PATH` bypasses published schedule updates.
- If `KIOSK_DATA_DIR` is configured, make sure it points to the **new laptop's** intended local data directory. Both processes must use the same path.
- `backend/.env` is local configuration. **Never commit it.**

Start both applications using **Quick start** above, substituting the new path. Confirm both websites open *before* enabling LAN mode or automatic publishing.

### First-install acceptance test

Use **synthetic records only**: confirm the Staff Portal can sign in with a development test identity, upload a valid `.xlsx`, validate it, manually publish it as Admin, and find the fictional student on the kiosk. Restart both apps and confirm the published schedule is still available.

---

## 2. Daily use: update exam schedules

Staff normally use **one folder**, `data\uploads\`. The other ways remain for corrections
and advanced use:

| Method | Staff action | When does kiosk update? |
|---|---|---|
| **Uploads folder (daily)** | Copy today's `.xlsx` into `data\uploads\`; read `data\uploads\IMPORT-STATUS.txt` | **Automatically within ~10 s**, for **today** (the kiosk imports, publishes and checks it itself; no portal, no restart) |
| **Staff Portal** | On laptop, open <http://127.0.0.1:8100>, upload `.xlsx`, review validation | **Only after Admin publishes** |
| **Local incoming folder** | Copy `.xlsx` into `data\incoming\YYYY-MM-DD\` | Automatically **only if** trusted dated-folder auto-publishing is enabled and the importer is running |

The normal export uses a blank first row, headers in row 2 and student records below. Required headers:

`Begin Time | End Time | Student Number | Course | Code | Test Room`

`Faculty Name` is supported but not required by the parser. Student numbers must be nine digits. Use fictional `999...` IDs in tests.

### Staff Portal — manual upload and publication

1. Keep both applications running.
2. On the **laptop**, go to <http://127.0.0.1:8100>.
3. Sign in: **Sign in with Microsoft** when Entra sign-in is configured (below); otherwise the development test login, which is only for synthetic data.
4. **Upload** the workbook and inspect **Validation Results** (Operator or Admin).
5. Admin: open **Publish Schedule** and publish the **validated** draft with a reason. Operators cannot publish or roll back; the server refuses it whatever the screen shows.
6. On the student kiosk, perform a **new lookup** to confirm the change.

#### Microsoft Entra ID sign-in (staff)

Staff sign in with their Ontario Tech Microsoft account. The Staff Portal (still only on `http://127.0.0.1:8100` / `localhost:8100`) runs the sign-in on the server: the browser never receives a Microsoft token, only an HttpOnly session cookie. Only people IT has assigned the **Admin** or **Operator** app role can sign in; sessions keep the 30-minute idle and 8-hour limits, CSRF protection and logout (which also signs the browser out of Microsoft). Microsoft Graph is not used.

It needs an app registration from Ontario Tech IT; **no tenant or client IDs are included in this project**. Once IT provides them:

```powershell
cd backend
.\.venv\Scripts\python.exe -m pip install -e ".[entra]"
# backend/.env: KIOSK_ADMIN_AUTH=entra and the KIOSK_ENTRA_* values (see backend/.env.example)
.\.venv\Scripts\python.exe -m app.admin.entra check   # must print OK
```

If anything is missing or unusable (wrong IDs, expired or mismatched certificate, libraries not installed), the Staff Portal **does not start**; `Check-Status.cmd` shows why. The full design, IT requirements and the remaining real-sign-in test plan are in [docs/authentication.md](docs/authentication.md#13-what-remains-for-a-real-microsoft-sign-in-test).

**Important:** Publishing a complete replacement workbook can remove records from the active schedule. Check the report and record counts before publishing. If a file is rejected, fix the source and upload again.

### Uploads folder — the daily workflow

Copy today's workbook(s) into `data\uploads\`. The running kiosk (`python -m app`) notices
each file after the copy finishes, validates it with the normal parser, adds its records to
**today's** schedule (local date; never taken from the file name), publishes a new version
(history and rollback as usual), loads it and looks up every student in the file to confirm.
`data\uploads\IMPORT-STATUS.txt` explains every file in plain words. Yesterday's files may
stay in the folder (they are never moved to today); duplicates are skipped; a file that
contradicts published records is rejected as a whole. Corrections are made by an Admin in
the Staff Portal. Details, migration and rollback: [docs/publishing.md](docs/publishing.md),
"The uploads folder". Turn off with `KIOSK_UPLOADS_AUTO_IMPORT=false`.

### Local folder — import without opening the portal

The importer runs inside the Staff Portal process (`python -m app.admin`). Example:

```text
data\
  incoming\
    2026-12-10\
      exam-schedule.xlsx
    2026-12-11\
      exam-schedule.xlsx
  publish\
    drafts\
    versions\
    active.json
```

- Files directly in `data\incoming\` become **drafts requiring Admin publication**.
- With `KIOSK_AUTO_IMPORT_DATED_FOLDERS=true`, valid files in `data\incoming\YYYY-MM-DD\` are combined for that exam date and may be **published automatically**, bypassing Admin review. Today’s schedule can go live immediately; future dates are held until that day, provided the importer remains running. Past dates are refused.
- Exact duplicates are skipped; an incoming dated workbook with conflicting exam records is rejected as a whole. For corrections/removals, use the reviewed Admin publication workflow.
- **Do not edit, rename or delete files inside `data\publish\`.** It contains publication history, audit information and the pointer used by the kiosk.
- A date folder by itself does nothing; it must contain a valid workbook.

**Live update check:** after a successful publication, the kiosk normally loads the new version within ~5 seconds. **A new lookup** uses it; a result already on screen is not automatically replaced.

---

## 3. Optional iPad access (LAN mode)

**Local network ≠ online hosting.** The laptop remains the server and stores the Excel data. The iPads view the student page via the permitted Wi-Fi network; student numbers/results do travel across that network.

**For authorized synthetic-data testing only**, after confirming network permission:

1. Find the **new laptop's current** Wi-Fi IPv4 address:

   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "Wi-Fi" |
       Select-Object IPAddress
   ```

2. Set in `backend/.env` (replace the example IP with the actual address):

   ```dotenv
   KIOSK_LAN_ENABLED=true
   KIOSK_LAN_HOST=10.150.34.72
   ```

   `10.150.34.72` was an earlier test laptop address and **must not be assumed to work on another laptop**. The configured address must be a valid private IPv4 assigned to that machine.

3. Restart **the student kiosk** using `.\.venv\Scripts\python.exe -m app`.
4. On the laptop, open `http://<ACTUAL-LAPTOP-IP>:8000`. In LAN mode, **localhost:8000 is not the expected URL**.
5. With campus authorization, use an approved Windows Firewall rule limited to the **two designated iPads**. Do **not** open port 8100; do not expose the service to the public internet.
6. In Safari on each iPad, open the same student URL and do fictional lookups from its actual physical location.

You **do not** need internet router port forwarding or a laptop hotspot merely because the devices are in different rooms. However, school Wi-Fi may restrict device-to-device connections; a successful laptop-side port test does not prove the iPad can connect.

To switch back, set `KIOSK_LAN_ENABLED=false`, restart the kiosk and remove any temporary firewall rule that was explicitly installed for the test.

**Before real student data:** institutionally approved HTTPS, device/network controls, privacy review and real Microsoft Entra staff authentication are required.

### Secure LAN mode (HTTPS)

The HTTPS alternative to the plain-HTTP mode above. The student kiosk **serves HTTPS itself** (uvicorn's built-in TLS), so no extra web server is installed. It listens on exactly one private IP (`KIOSK_HTTPS_BIND_HOST`) on port 8000, and iPads open `https://<approved hostname>:8000/`. There is **no** plain-HTTP listener in this mode. The Staff Portal stays on `http://127.0.0.1:8100` (laptop only). Data, publishing and Excel imports are unchanged and stay on the laptop.

- **Needs Ontario Tech IT first:** an approved hostname and DNS record, a fixed IP for the laptop, a certificate for that hostname that the iPads trust (PEM certificate chain plus unencrypted key, stored **outside** this project), and a firewall rule for TCP 8000 to that IP only.
- **Off by default, fails closed:** `KIOSK_HTTPS_ENABLED=true` refuses to start unless hostname, bind IP, certificate and key are all valid and `KIOSK_LAN_ENABLED=false`.
  - The kiosk checks the certificate before starting: key matches, not expired, hostname covered, server certificate.
  - In this mode it answers **only** the approved hostname, and auto-reload and `/api/docs` are off.
- **Setup:**
  1. `.\.venv\Scripts\python.exe -m pip install -e ".[https]"`
  2. Set the five `KIOSK_HTTPS_*`/`KIOSK_TLS_*` values in `backend\.env` (see `.env.example`).
  3. `.\.venv\Scripts\python.exe -m app.tls check` must say `OK`.
  4. Run `Start-TestCentre.cmd`, then `Check-Status.cmd`.
- **Automated test, no IT needed:** `.\.venv\Scripts\python.exe -m pytest tests\test_https_mode.py -v` runs the real kiosk over HTTPS with throwaway test certificates and synthetic data.
- **Full guide:** setup, testing on the laptop and both iPads, troubleshooting and moving to another laptop are in [docs/lan-mode.md](docs/lan-mode.md#secure-lan-mode-https).

---

## 4. Starting, stopping, status and recovery

### The reliable fallback: manual commands

**Start:** use the two `.\.venv\Scripts\python.exe -m ...` commands in **Quick start**.

**Stop:** press **Ctrl+C** in *each* server terminal. Do not delete `data/` to fix a server problem.

**After reboot:** run the start commands again unless verified startup automation has been installed.

### Optional newer startup/diagnostic scripts

Recent local development added startup, stop, status and diagnostic tooling, but the **exact filenames and execution requirements have not been independently verified in the published repository**. Before relying on them, identify the scripts that actually exist in *your transferred checkout*:

```powershell
cd "C:\TestCentre"
Get-ChildItem -Recurse -File |
  Where-Object { $_.Name -match 'Start-TestCentre|Stop-TestCentre|Status-TestCentre|Diagnos|Health' } |
  Select-Object FullName
```

Read each script's instructions before running it. Do **not** assume that a generated script has installed Windows Task Scheduler tasks or changed OS settings. If no matching scripts exist, use the manual commands above.

**Automatic startup is a separate installation step.** After scheduling is installed by an authorized administrator, confirm both services restart after a Windows reboot, use the correct `.venv`, share the same `data/` path and don't create duplicate processes. Keep the laptop plugged in, awake and connected during exam hours.

### Read-only basic checks (PowerShell)

```powershell
Test-NetConnection 127.0.0.1 -Port 8100
```

For **LAN mode off**:

```powershell
Test-NetConnection 127.0.0.1 -Port 8000
```

For **LAN mode on**, replace with the actual configured laptop IP:

```powershell
Test-NetConnection 10.150.34.72 -Port 8000
```

`TcpTestSucceeded : True` means a server port accepts connections; **also open the websites** to verify they work.

### Troubleshooting

| Problem | First action |
|---|---|
| `No module named uvicorn` | Use `backend\.venv\Scripts\python.exe` instead of system Python. |
| Port 8000 or 8100 already in use | Check for an already-running copy; stop the existing process before launching another. |
| Student dashboard won't open | Check student process, correct local/LAN URL and current Wi-Fi IP. |
| Staff Portal won't open | Check staff process; open **127.0.0.1:8100 on the laptop**. |
| “Staff sign-in not configured” | Production: configure Microsoft sign-in (`KIOSK_ADMIN_AUTH=entra`, see above). Synthetic testing only: `KIOSK_ENV=development` and `KIOSK_ADMIN_AUTH=development` in `.env`. Then restart the staff app. |
| Staff Portal does not start with `KIOSK_ADMIN_AUTH=entra` | Run `backend\.venv\Scripts\python.exe -m app.admin.entra check` in `backend` and fix each PROBLEM (it never shows secrets). |
| “Sign-in did not complete” | The account may not have the Admin/Operator role, sign-in was cancelled, or the laptop clock is wrong. The refusal appears in the Staff Portal's recent activity; its reason code (e.g. `no_role`) is in `logs/staff.log` and the audit log. Contact IT about role assignment. |
| Excel file not detected | Confirm Staff Portal/importer is running, file is `.xlsx`, folder date is correct and import activity shows the file. |
| Excel uploaded but new record missing | For portal uploads, Admin must publish. Check active version, new lookup and `KIOSK_SCHEDULE_PATH` override. |
| Dated import rejected | Review validation/import activity for conflicts, bad headers or wrong exam date. |
| Future schedule doesn't activate | Ensure staff importer is still running and the laptop date/time is correct. |
| iPad cannot connect | Check laptop LAN URL first, permitted inbound firewall access, current IP and campus client isolation. |
| HTTPS mode: kiosk not started / iPad certificate warning | Run `python -m app.tls check` and `Check-Status.cmd`; see the HTTPS troubleshooting table in [docs/lan-mode.md](docs/lan-mode.md#5-troubleshooting-https). Never tap through a certificate warning. |
| New schedule isn't visible | Check publishing succeeded, wait for kiosk polling, perform a fresh lookup. |
| App stops when laptop sleeps | Keep machine awake during operation; automatic startup does **not** make sleeping processes serve requests. |

**Never delete `data\publish\active.json`, `data\publish\versions\` or `data\publish\import-ledger.json` as a troubleshooting shortcut.** Use validated Admin rollback or an approved backup/restore process.

---

## 5. Backups and moving to another laptop

**Stop the student app and importer before creating a consistent backup.** Protect copies using institution-approved encrypted local storage; don't place student data in personal cloud storage.

Back up as a set:

- `data/incoming/`
- **all** of `data/publish/` (drafts, versions, dated schedules, active pointer, import ledger, audit history)
- machine-specific configuration, separately protected: `backend/.env`
- any approved local operational logs if required

When transferring to a new laptop:

1. Copy the **latest complete code checkout** and the approved local `data/` backup.
2. Recreate `.venv`; reinstall Python packages and build both frontends (**Section 1**).
3. Review `.env`: paths, LAN host/IP, publishing policy and test authentication.
4. Start on **localhost with synthetic data** and check current publication and rollback history.
5. Only then configure approved LAN access, startup automation and iPad tests. For secure LAN mode, IT must move the DNS record, firewall rule and certificate to the new laptop; never copy the private key yourself (see [docs/lan-mode.md](docs/lan-mode.md#6-moving-secure-lan-mode-to-another-windows-laptop)).
6. Do not run both laptops as active publishers against a shared directory unless that architecture has been separately designed and approved.

Do not mistake the Git repository for a backup of student data: `data/` and `.env` are intentionally Git-ignored.

---

## Staff daily checklist

- [ ] Laptop plugged in, awake and connected to its expected network.
- [ ] Student kiosk opens on the laptop.
- [ ] Staff Portal opens on the laptop.
- [ ] Correct examination date / active version is shown.
- [ ] New Excel file import status is confirmed; rejected files have been resolved.
- [ ] Both iPads open the student dashboard (if LAN use is authorized).
- [ ] A fictional student lookup succeeds before the first exam session.

## Developer documentation

For deeper details, use the documents shipped with the **same code version**:

- [`docs/publishing.md`](docs/publishing.md) — validation, drafts, versions, rollback and dated imports
- [`docs/lan-mode.md`](docs/lan-mode.md) — LAN configuration and approved testing procedure, if present
- [`docs/security.md`](docs/security.md) — gaps and deployment approvals
- [`docs/architecture.md`](docs/architecture.md) — architecture

**This guide describes a local prototype, not an approved production deployment.** Nothing in the README automatically installs Windows scheduled tasks, configures network permissions or makes development authentication safe for real student information.
