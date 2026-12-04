# Windows deployment (Task Scheduler)

For the person who sets up the Test Centre laptop. Day-to-day operation is in
[staff-guide.md](staff-guide.md). **Status: synthetic-data testing only**: real student
records need the approvals listed at the end.

Nothing below is applied automatically. Every command is run by you, after review.

## 1. What runs

| Service | Command (from `backend\`) | Listens on | Log / status |
|---|---|---|---|
| Student kiosk | `.venv\Scripts\pythonw.exe -m app --no-reload` | `KIOSK_LAN_HOST:8000` in LAN mode, else `127.0.0.1:8000` | `logs\kiosk.log`, `logs\kiosk-status.json` |
| Staff Portal + folder importer | `.venv\Scripts\pythonw.exe -m app.admin` | `127.0.0.1:8100` only | `logs\staff.log`, `logs\staff-status.json` |

* `pythonw.exe` has no console window. `--no-reload` disables development auto-reload.
* The folder importer runs inside the Staff Portal process. **If the Staff Portal is not
  running, Excel files are not imported and the next exam day is not activated at midnight**
  (the kiosk still withdraws the previous day's schedule by itself).
* Both read `backend\.env`. Relative paths in it (`..\data`) are relative to `backend\`,
  never to the folder the process was started from, so both always use the same data folder.
* Logs rotate at 1 MB, 5 old files kept per service (`KIOSK_LOG_MAX_BYTES`,
  `KIOSK_LOG_BACKUP_COUNT`). They contain ids, counts, codes and file names, never student
  numbers, names or workbook contents.

### Exit codes (Task Scheduler "Last Run Result", explained by `diagnose.ps1`)

| Code | Meaning | Fix |
|---|---|---|
| 0 | Normal stop, or stopped on purpose (`logs\STOPPED` exists) | `Start-TestCentre.cmd` |
| 2 | `backend\.env` invalid; reason in `logs\<service>-startup-error.log` | Correct `.env` |
| 3 | Port already in use (already running, or another program) | Usually nothing; else find the program |
| 4 | `KIOSK_LAN_HOST` not assigned to this laptop after waiting `KIOSK_LAN_WAIT_SECONDS` (180) | See section 5 |

## 2. Scripts (`scripts\windows\`)

| Script | Changes anything? | Purpose |
|---|---|---|
| `Check-Status.cmd` -> `diagnose.ps1` | **No (read-only)** | Health report |
| `Start-TestCentre.cmd` -> `start-services.ps1` | Starts services; removes `logs\STOPPED` | Start / restart |
| `Stop-TestCentre.cmd` -> `stop-services.ps1` | Stops this project's servers; writes `logs\STOPPED` | Stop and stay stopped |
| `install-startup-tasks.ps1` | Registers 2 tasks in `\TestCentre\` | One-time setup |
| `uninstall-startup-tasks.ps1` | Removes the `\TestCentre\` tasks | Undo setup |

The `.cmd` files run PowerShell with `-ExecutionPolicy Bypass` for that one script only;
no machine policy is changed. Create desktop shortcuts to the three `.cmd` files for staff.

## 3. One-time setup

1. Build both web front ends (once per code update):
   `cd frontend; npm ci; npm run build` and `cd staff-portal; npm ci; npm run build`.
2. Configure `backend\.env` (copy `backend\.env.example`). Remove any `KIOSK_SCHEDULE_PATH`
   line: it is refused unless developing locally without LAN mode.
3. Preview, then install the startup tasks (PowerShell in `scripts\windows\`):

   ```powershell
   powershell -ExecutionPolicy Bypass -File .\install-startup-tasks.ps1 -WhatIf
   powershell -ExecutionPolicy Bypass -File .\install-startup-tasks.ps1          # Logon mode
   ```

   **Logon mode** (default, no admin): starts when the designated account signs in. The
   laptop must be signed in to that account (a locked screen is fine).
   **Startup mode** (elevated PowerShell, needs IT): starts at boot without sign-in:
   `.\install-startup-tasks.ps1 -Mode Startup -User DOMAIN\svc-testcentre`.
4. Run `Start-TestCentre.cmd`, then `Check-Status.cmd`: every line should be OK.
5. In Task Scheduler (`taskschd.msc` > `TestCentre`) confirm each task shows
   "Repeat task every 5 minutes indefinitely" (`diagnose.ps1` prints `restart check: True`).

### How restarts work

* Trigger 1: at sign-in / start-up (+30 s, so networking can settle).
* Trigger 2: every 5 minutes. "Do not start a new instance" means it only starts a service
  that has stopped or crashed, so there are never duplicates; a port clash is also refused
  by the application itself (exit 3).
* No execution time limit (the Task Scheduler default would stop the server after 3 days).

### Account permissions

| Who | Needs |
|---|---|
| Service account (runs the tasks) | Read & execute: project folder (incl. `backend\.venv`, `frontend\out`, `staff-portal\out`). Modify: `data\`, `logs\`. Startup mode: "Log on as a batch job". **No admin rights.** |
| Staff who add Excel files | Modify on `data\incoming\` only. **No admin rights.** |
| Anyone else | No access to `data\` (it contains student schedules). |

## 4. Power settings (manual, authorised changes only)

Sleep stops the server and the iPads lose the dashboard. With IT's agreement, on AC power:

```powershell
powercfg /change standby-timeout-ac 0      # never sleep when plugged in
powercfg /change hibernate-timeout-ac 0
# Lid: Control Panel > Power Options > "Choose what closing the lid does" > Do nothing (plugged in)
```

Also: keep the laptop plugged in; schedule Windows Update restarts outside exam hours
(Settings > Windows Update > Active hours); the screen may turn off and lock, that is fine.
To undo, set the timeouts back to the previous values (`powercfg /q` shows them; note them first).

## 5. When the laptop's IP address changes (LAN mode)

The address is a DHCP lease and can change after a reboot, a Wi-Fi reconnect or a lease expiry.

* **At start:** the kiosk waits up to 180 s for `KIOSK_LAN_HOST`; if it never appears it exits
  with code 4 and logs the laptop's current addresses. The 5-minute check keeps retrying.
* **While running:** the kiosk keeps listening on the old address, which no longer exists:
  iPads time out. `Check-Status.cmd` shows "KIOSK_LAN_HOST ... is NOT assigned".
* **Fix:** update `KIOSK_LAN_HOST` in `backend\.env`, update the firewall rule's `-LocalAddress`,
  update the iPad bookmarks, then `Stop-TestCentre.cmd` and `Start-TestCentre.cmd`.
* **Prevent:** ask IT for a DHCP reservation (stable IP) for the laptop, and for the iPads
  (the firewall rule lists their addresses).

## 6. Firewall (manual, after network authorisation)

The rule from [lan-mode.md](lan-mode.md) allows TCP 8000 from the two iPad addresses only.
Port 8100 never needs a rule. If Windows shows a "Windows Defender Firewall has blocked some
features" prompt for Python, do not click Allow for all networks; IT applies the restricted
rule. A cancelled prompt can create a Python **block** rule, which overrides allow rules;
`diagnose.ps1` warns about it.

## 7. Exact startup and shutdown procedures

* **Normal start:** sign in to the designated account (Logon mode) or switch the laptop on
  (Startup mode). Within about a minute both services run. Check with `Check-Status.cmd`.
* **Manual start / after Stop:** `Start-TestCentre.cmd`.
* **Restart (e.g. after changing `.env`):** `Stop-TestCentre.cmd`, then `Start-TestCentre.cmd`.
* **Stop for maintenance:** `Stop-TestCentre.cmd` (stays stopped, even across reboots, until Start).
* **Shut the laptop down:** Windows Start > Power > Shut down. No script needed; publications
  are atomic files. Services start again at the next sign-in / start-up.
* **Remove the automatic start:** `uninstall-startup-tasks.ps1`.

## 8. Production prerequisites (not provided here)

HTTPS with a university certificate; stable addressing; IT-approved network access control;
Entra ID staff sign-in instead of development sign-in; protected `data\` folder outside the
project with restricted Windows permissions; backup of `data\publish\`; privacy sign-off.
