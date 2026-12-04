# Optional LAN mode (student kiosk only)

This page covers two opt-in ways for iPads to reach the student kiosk:

- **Plain-HTTP LAN mode** (`KIOSK_LAN_ENABLED`, below): quick network tests, synthetic data only.
- **Secure LAN mode** (`KIOSK_HTTPS_ENABLED`, [further down](#secure-lan-mode-https-through-caddy)):
  HTTPS with an IT-issued certificate through the Caddy reverse proxy. This is the mode
  intended for eventual approved use.

They are mutually exclusive; the application refuses to start with both turned on.
Neither moves any examination data off the laptop.

**Plain-HTTP LAN mode status: TESTING ONLY, SYNTHETIC DATA ONLY.** LAN mode lets iPads on an *authorised*
university network open the student kiosk served from the Test Centre laptop. Plain
HTTP over shared Wi-Fi is **not approved for real student records**. Do not use it with
real schedules until the production prerequisites at the end of this page are met.

## What changes when it is on

| | LAN mode off (default) | `KIOSK_LAN_ENABLED=true` |
|---|---|---|
| Student app binds to | `KIOSK_HOST` (loopback) | exactly `KIOSK_LAN_HOST` (never `0.0.0.0`) |
| Accepted `Host` headers | `127.0.0.1`, `localhost` | the same, plus `KIOSK_LAN_HOST` |
| `/api/docs`, `/api/openapi.json` | dev mode only | **always off** |
| CORS | none (same origin) | none (same origin) |
| Staff portal | `127.0.0.1:8100` | `127.0.0.1:8100` (unaffected) |
| Rate limit / headers | unchanged | unchanged; **both iPads share** the 30-per-60-s limit |

`KIOSK_LAN_HOST` must be a literal private IPv4 address (10/8, 172.16/12, 192.168/16).
Startup is refused for `0.0.0.0`, loopback, link-local (`169.254.x.x`), public, IPv6,
hostnames, `ip:port`, or `KIOSK_LAN_ENABLED=true` without an address.

While in LAN mode the student app listens **only** on the LAN address, so on the laptop
itself also use `http://<LAN-IP>:8000/`.

## Setup (Windows laptop, PowerShell, from `backend\`)

1. Find the Wi-Fi IPv4 address:

   ```powershell
   Get-NetIPAddress -AddressFamily IPv4 -InterfaceAlias "Wi-Fi" | Select-Object IPAddress, PrefixOrigin
   Get-NetConnectionProfile | Select-Object InterfaceAlias, Name, NetworkCategory
   ```

2. Add to `backend\.env` (the address is a DHCP lease: re-check it every session):

   ```dotenv
   KIOSK_LAN_ENABLED=true
   KIOSK_LAN_HOST=10.150.34.72
   KIOSK_PORT=8000
   ```

3. Start the student kiosk (terminal 1). The log shows a `LAN MODE` warning:

   ```powershell
   .\.venv\Scripts\python.exe -m app
   ```

4. Start the staff portal (terminal 2). It is always `http://127.0.0.1:8100`:

   ```powershell
   .\.venv\Scripts\python.exe -m app.admin
   ```

5. **Only after network/IT authorisation**, allow port 8000 from the two iPads alone
   (elevated PowerShell; replace `<IPAD2_IP>`; use the `NetworkCategory` from step 1):

   ```powershell
   New-NetFirewallRule -DisplayName "Exam Kiosk LAN test (TCP 8000, 2 iPads)" `
     -Direction Inbound -Action Allow -Protocol TCP `
     -LocalAddress 10.150.34.72 -LocalPort 8000 `
     -RemoteAddress 10.150.33.183,<IPAD2_IP> `
     -Profile Domain,Private,Public
   ```

   No rule is ever needed for port 8100. Remove the rule when testing ends:

   ```powershell
   Remove-NetFirewallRule -DisplayName "Exam Kiosk LAN test (TCP 8000, 2 iPads)"
   ```

6. On each iPad, open Safari at **`http://10.150.34.72:8000/`**. Safari will label it
   "Not Secure"; that is expected for this HTTP test.

## Troubleshooting checklist

1. Laptop log shows `LAN MODE ... http://<ip>:8000`? If startup fails with
   "cannot assign requested address", the IP changed: repeat step 1.
2. From the laptop: `curl.exe -i http://10.150.34.72:8000/api/health` returns 200.
3. HTTP **400 "Invalid host header"**: the URL uses an address other than `KIOSK_LAN_HOST`.
4. iPad IPs unchanged? (Settings > Wi-Fi > (i)). Update the firewall rule if not.
5. `Test-NetConnection 10.150.34.72 -Port 8000` from the laptop succeeds.
6. Firewall: a **Block** rule for `python.exe` overrides the Allow rule (Windows creates one
   if its first-run prompt is cancelled). Check
   `Get-NetFirewallRule -Direction Inbound -Action Block | Where-Object DisplayName -like "*python*"`.
7. Same SSID and same network? Institutional Wi-Fi often enables **client isolation**,
   which blocks device-to-device traffic even on one network. If 2-6 pass but iPads time
   out, ask IT. Do not work around it (no hotspot, no port forwarding).
8. iPad shows "Kiosk unavailable": no active publication, or the 30-per-minute shared limit.

## Testing each iPad from its real location

Being on the same Wi-Fi name does **not** prove the iPads can reach the laptop: university
Wi-Fi often isolates devices, and coverage differs between corners. Test in place:

1. Laptop in its final spot (manager's office), plugged in, `Check-Status.cmd` all OK,
   in particular "KIOSK_LAN_HOST ... is assigned".
2. Carry **iPad 1** to its corner. Settings > Wi-Fi: correct network, note its IP address
   (tap (i)). It must match the address in the firewall rule.
3. Safari: open `http://<laptop-ip>:8000/api/health`. Expect `{"status":"ok",...}`.
   Then open `http://<laptop-ip>:8000/` and look up a synthetic number (999xxxxxx).
4. On the laptop, `logs\kiosk.log` shows `<ipad-ip> ... "POST /api/v1/lookup ..." 200` for
   that request (addresses only, no student numbers). That proves the request came from
   that iPad over the network.
5. Repeat 2-4 with **iPad 2** at the opposite corner.
6. On both iPads, confirm `http://<laptop-ip>:8100/` does **not** load (Staff Portal is
   laptop-only).
7. Leave both iPads idle 10 minutes (screen lock), wake them, look up again: confirms the
   connection survives sleep/Wi-Fi power saving.

If step 3 times out on an iPad while the laptop's own check works, it is the network
(isolation, firewall, weak signal), not the application: report it to IT with the iPad IP
and location. Do not use hotspots, tunnels or port forwarding as a workaround.

## Live publication test across both iPads (synthetic data only)

1. Both iPads open the kiosk; both show the welcome screen.
2. Generate a synthetic workbook (student numbers 999xxxxxx are reserved, never real):

   ```powershell
   $today = Get-Date -Format yyyy-MM-dd
   .\.venv\Scripts\python.exe -m devtools.synthetic_schedule --exam-date $today --out "..\data\incoming\synthetic-$today.xlsx"
   ```

3. In the staff portal on the laptop (`http://127.0.0.1:8100`): Drafts > validate > Publish.
4. Within `KIOSK_PUBLISH_POLL_SECONDS` (default 5 s) look up the same synthetic number on
   both iPads; both show the same exam.
5. Change a room in a copy of the workbook, publish it, and confirm both iPads show the
   change. Then roll back from Versions and confirm both iPads revert.
6. Confirm `http://10.150.34.72:8100/` does **not** load on either iPad.

## Unattended operation

See [windows-deployment.md](windows-deployment.md) for automatic start (Task Scheduler),
what happens when the IP changes, and power settings; [staff-guide.md](staff-guide.md) for
day-to-day use. `scripts\windows\Check-Status.cmd` (read-only) checks everything above.

## Returning to localhost-only mode

Set `KIOSK_LAN_ENABLED=false` (or delete both `KIOSK_LAN_*` lines), restart
`python -m app`, open `http://127.0.0.1:8000/`, and remove the firewall rule above.

## Production prerequisites

- HTTPS with a university-issued certificate: **implemented as secure LAN mode below**;
  needs IT to supply the hostname, DNS record, certificate and firewall rule.
- Stable addressing: DHCP reservation or an internal DNS name approved by IT.
- Network access restricted to the kiosk devices (firewall/VLAN/MDM), confirmed by IT.
- Real staff authentication (Entra ID) in place of development sign-in.
- Privacy/security sign-off before any real student record is served over the network.

---

# Secure LAN mode (HTTPS through Caddy)

**Status: implemented and tested with synthetic data; needs the IT items in step 1 before
use.** Real student records additionally need the privacy/security sign-off and Entra staff
sign-in listed under *Production prerequisites* above.

## How it works

```
iPad (Safari) --HTTPS 443--> Caddy on <LAN IP>  --HTTP--> kiosk on 127.0.0.1:8000
                              (only network-facing         (never reachable from
                               service; IT certificate)      the network)
Laptop browser -----------------------------------------> Staff Portal 127.0.0.1:8100
```

| | Off (default) | `KIOSK_HTTPS_ENABLED=true` |
|---|---|---|
| Student kiosk binds to | `127.0.0.1:8000` | `127.0.0.1:8000` (**never** the LAN) |
| Network-facing service | none | Caddy, `KIOSK_HTTPS_BIND_HOST:443`, TCP only |
| iPad address | (n/a) | `https://<KIOSK_HTTPS_HOSTNAME>/` |
| Accepted `Host` headers | `127.0.0.1`, `localhost` | the same plus exactly `KIOSK_HTTPS_HOSTNAME` |
| Plain-HTTP LAN listener | n/a | refused (`KIOSK_LAN_ENABLED` must be false) |
| Staff Portal | `127.0.0.1:8100` | `127.0.0.1:8100` (never proxied) |
| `/api/docs` | dev only | always off |
| Publishing, Excel import, lookups | unchanged | unchanged |

What Caddy does (`deploy/caddy/Caddyfile`, no secrets in it): HTTPS on one address and
port with IT's certificate, TLS 1.2+; HSTS for one year (this hostname only); `Server`
header removed; request bodies over 64 KB refused; forwards to `127.0.0.1:KIOSK_PORT`.
What it does **not** do: no plain-HTTP port or redirect, no HTTP/3 (UDP), no admin API,
no automatic/ACME certificates, no OCSP lookups, no connection to the internet.

Fail-closed rules (all tested):

- `KIOSK_HTTPS_ENABLED=true` without hostname, bind IP, certificate **and** key: no
  service starts (`backend\.env` invalid, exit code 2).
- Hostname must be one fully-qualified DNS name: no IP, wildcard, port or `https://`.
- Bind IP must be one private IPv4 (never `0.0.0.0`, loopback, public or link-local).
- Certificate and key must be absolute paths **outside the project folder** (they can then
  never be committed, backed up with the code, or served).
- Before Caddy starts, `python -m app.tls check` must pass: PEM files, key matches the
  certificate, currently valid, the hostname is in its Subject Alternative Names, issued for
  server authentication, unencrypted key. Otherwise Caddy is **not** started (exit code 5)
  and nothing is exposed. It warns if the certificate expires within 30 days, is
  self-signed, or lacks intermediates.
- Certificate validation is never bypassed: no script, test or setting skips it.

## 1. What IT must provide or approve (do not do these yourself)

| Item | Detail |
|---|---|
| Hostname | e.g. `testcentre-kiosk.<internal domain>` (the example names in this repo are fictitious) |
| Fixed address | DHCP reservation for the laptop's Wi-Fi/Ethernet adapter, or a static IP |
| DNS record | `A` record: hostname -> that address, resolvable from the iPads' network |
| Certificate | Server certificate for the hostname (SAN), PEM, **full chain** (server certificate first), from a CA the iPads trust |
| Private key | PEM, **unencrypted** (Caddy cannot prompt for a password), delivered securely |
| iPad trust | If the CA is internal: CA certificate installed and *fully trusted* on both iPads by device management. Never by clicking past a warning |
| Laptop trust | The same CA trusted by the laptop (domain-joined laptops usually already do), so `Check-Status.cmd` can verify HTTPS |
| Caddy | Caddy v2.8 or newer (`caddy.exe`), from caddyserver.com or IT's software catalogue |
| Firewall | Inbound **TCP 443** allowed to `KIOSK_HTTPS_BIND_HOST` only, ideally only from the two iPads; old port-8000 rule removed; never port 8100 |
| Wi-Fi | Device-to-device traffic between the iPads and the laptop allowed (no client isolation) |
| Approval | Network/security approval for the service; privacy approval before real records |

Example firewall rule for IT (names/addresses are examples):

```powershell
New-NetFirewallRule -DisplayName "Exam Kiosk HTTPS (TCP 443, 2 iPads)" `
  -Direction Inbound -Action Allow -Protocol TCP `
  -LocalAddress <LAN-IP> -LocalPort 443 -RemoteAddress <IPAD1_IP>,<IPAD2_IP> `
  -Program "C:\Program Files\Caddy\caddy.exe" -Profile Domain,Private
Remove-NetFirewallRule -DisplayName "Exam Kiosk LAN test (TCP 8000, 2 iPads)"   # old HTTP rule
```

## 2. Install and configure (laptop, from `backend\`)

1. Install the certificate-check package (once per `.venv`):

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[https]"
   ```

2. Store IT's files **outside the project**, readable only by the account that runs the
   services (and administrators), e.g. `C:\ProgramData\TestCentre\tls\`:
   `kiosk-fullchain.pem` and `kiosk-key.pem`. Never e-mail the key, never put it in the
   project, OneDrive or a backup of the code. (`.gitignore` also excludes `*.pem/*.key/*.pfx`.)
   If IT supplies a `.pfx`, ask IT to convert it to PEM files: do not do it on a shared machine.

3. Edit `backend\.env` (see `.env.example`):

   ```dotenv
   KIOSK_LAN_ENABLED=false
   KIOSK_HTTPS_ENABLED=true
   KIOSK_HTTPS_HOSTNAME=testcentre-kiosk.example.ca
   KIOSK_HTTPS_BIND_HOST=<LAN-IP from IT's reservation>
   KIOSK_TLS_CERT_FILE=C:/ProgramData/TestCentre/tls/kiosk-fullchain.pem
   KIOSK_TLS_KEY_FILE=C:/ProgramData/TestCentre/tls/kiosk-key.pem
   # only if caddy.exe is not on PATH:
   KIOSK_CADDY_EXE=C:/Program Files/Caddy/caddy.exe
   ```

4. Check the certificate (read-only; prints public details only):

   ```powershell
   .\.venv\Scripts\python.exe -m app.tls check
   ```

   It must end with `Certificate configuration: OK`.

5. Check DNS from the laptop: `Resolve-DnsName testcentre-kiosk.example.ca` must return
   `KIOSK_HTTPS_BIND_HOST`.

## 3. Start, stop, status

| Action | Command (unchanged) | In HTTPS mode it also... |
|---|---|---|
| Start | `scripts\windows\Start-TestCentre.cmd` | checks the certificate; starts Caddy only if it passes; verifies `https://<hostname>/api/health` with full certificate validation |
| Stop | `scripts\windows\Stop-TestCentre.cmd` | ends the proxy launcher and **every** Caddy started with this project's Caddyfile (even after HTTPS was turned off); other Caddy instances are untouched |
| Status | `scripts\windows\Check-Status.cmd` | reports Caddy, its listening address, HTTPS health, certificate expiry, DNS, that port 8000 is loopback-only, and old firewall rules |
| Autostart | `install-startup-tasks.ps1 -Replace` (admin/IT) | adds a third task `\TestCentre\HttpsProxy`; removes it again with `-Replace` when HTTPS is off |

Manual fallback (three terminals, from `backend\`):

```powershell
.\.venv\Scripts\python.exe -m app            # kiosk, 127.0.0.1:8000
.\.venv\Scripts\python.exe -m app.admin      # staff portal, 127.0.0.1:8100
.\.venv\Scripts\python.exe -m app.proxy      # checks certificate, then runs Caddy
```

Process safety: `python -m app.proxy` ties Caddy to itself with a Windows job object, so
if the launcher is ended in any way (Task Scheduler, `Stop-Process -Force`, Ctrl+C) Caddy
ends too: no orphaned listener. A second start is refused because the port is in use
(exit 3); Task Scheduler never starts a second copy. Logs: `logs\proxy.log` (launcher),
`logs\caddy.log` (Caddy warnings/errors), `logs\caddy-console.log` (Caddy start-up errors).

Exit codes of `python -m app.proxy`: 2 invalid `.env` or HTTPS off, 3 port 443 in use,
4 bind IP not assigned (after waiting `KIOSK_HTTPS_WAIT_SECONDS`), 5 certificate not
usable, 6 `caddy.exe` not found; anything else is Caddy's own exit code.

## 4. Testing the reverse proxy with synthetic records

**A. Automated, no network, no system changes** (needs `caddy.exe`, installed or
approved by IT):

```powershell
$env:KIOSK_TEST_CADDY_EXE = "C:\Program Files\Caddy\caddy.exe"
.\.venv\Scripts\python.exe -m pytest tests\test_caddy_integration.py -v
```

This runs the real Caddyfile on `127.0.0.1` with a throwaway CA and certificate created in a
temp folder (never trusted system-wide) in front of the real kiosk app holding one synthetic
student (`999300001`). It proves: HTTPS reaches the API; a synthetic lookup works through
the proxy; HSTS present, `Server` hidden; an untrusted certificate is rejected by a
validating client; the wrong hostname is rejected; plain HTTP to the HTTPS port is not
served; Staff Portal routes are not proxied. Without Caddy these 6 tests are skipped.

**B. End to end on the campus network (after step 1 is complete)**

1. `backend\.env` configured as in step 2; `python -m app.tls check` = OK.
2. Publish a **synthetic** schedule for today (numbers 999xxxxxx are reserved, never real):

   ```powershell
   $today = Get-Date -Format yyyy-MM-dd
   .\.venv\Scripts\python.exe -m devtools.synthetic_schedule --exam-date $today --out "..\data\incoming\synthetic-$today.xlsx"
   ```

   then Staff Portal (`http://127.0.0.1:8100`) > Drafts > validate > Publish, and note one
   student number from the draft preview.
3. `Start-TestCentre.cmd`: all three services `OK`, the proxy line says
   "certificate verified by Windows". `Check-Status.cmd`: no FAIL.
4. On the laptop:

   ```powershell
   curl.exe -i https://testcentre-kiosk.example.ca/api/health          # 200, strict-transport-security
   curl.exe -i http://<LAN-IP>:8000/api/health                         # must FAIL to connect
   curl.exe -i https://<LAN-IP>/api/health                             # must FAIL: name not in certificate
   ```

   Do not add `-k`/`--insecure`: a certificate error is a finding to report to IT.
5. On **each iPad**, at its real location: Safari, `https://testcentre-kiosk.example.ca/`.
   The padlock shows with **no warning**; tap it to see the certificate is issued to that
   name. Look up the synthetic number: same result as the Staff Portal preview.
6. Negative checks from each iPad (all must fail): `http://<LAN-IP>:8000/`,
   `https://<LAN-IP>:8100/`, `http://<LAN-IP>:8100/`, `https://<LAN-IP>/` (certificate
   warning: tap **Back**, never "visit this website").
7. Publish a change (e.g. room) and confirm both iPads show it within 5 s; roll back and
   confirm both revert.
8. Afterwards remove the synthetic schedule by rolling back / publishing the real one
   through the Staff Portal as usual.

## 5. Troubleshooting (HTTPS)

| Symptom | Cause and action |
|---|---|
| Start says "certificate configuration is not usable" | Run `python -m app.tls check`; it names the problem (expired, wrong name, key mismatch, encrypted key, not PEM). Ask IT for corrected files. |
| Services refuse to start, `startup-error.log` mentions `KIOSK_HTTPS_*` | A required value is missing/invalid, or `KIOSK_LAN_ENABLED` is also true. Fix `backend\.env`. |
| Proxy exit code 6 | `caddy.exe` not installed or `KIOSK_CADDY_EXE` wrong. |
| Proxy exit code 4 | Laptop does not have `KIOSK_HTTPS_BIND_HOST` (IP changed / Wi-Fi off). IT must fix the reservation **and** DNS. |
| Proxy exit code 3 | Port 443 already in use: another web server (IIS, another Caddy, Skype-era software). `Get-NetTCPConnection -LocalPort 443 -State Listen`. |
| `Check-Status`: HTTPS "certificate NOT trusted by this laptop" | The laptop does not trust IT's CA, or the chain lacks intermediates. Ask IT; do not install CAs yourself. |
| iPad: "This connection is not private" | iPad does not trust the CA (needs device-management profile), wrong name typed, or certificate expired. **Never** tap through. |
| iPad: "Safari can't find the server" | DNS: the iPad's network cannot resolve the hostname. Ask IT. |
| iPad times out | Firewall rule for 443 missing/limited to other IPs, Wi-Fi client isolation, or proxy not running. |
| HTTP 400 "Invalid host header" | The URL used an IP address or another name; use exactly `https://<KIOSK_HTTPS_HOSTNAME>/`. |
| Page loads, lookups say unavailable | No schedule published for today, or the shared rate limit (30/min) hit: same as HTTP mode. |
| `Check-Status`: "kiosk accepts plain HTTP on a network address" | It is still running with old LAN settings: Stop-TestCentre, then Start-TestCentre. |
| `Check-Status`: "old plain-HTTP firewall rule still enabled" | Ask IT to remove the port-8000 rule. |
| Certificate expires within 30 days (WARN) | Ask IT to renew; replace both files, then Stop/Start. |

## 6. Moving secure LAN mode to another Windows laptop

The certificate is tied to the **hostname**, not the laptop, but the DNS record and the
firewall rule are tied to the **laptop's address**. Do not copy the private key yourself.

1. Follow README section 5 (code, `.venv`, both frontend builds, `data\` backup) and test on
   localhost first with `KIOSK_HTTPS_ENABLED=false`.
2. Install the extra: `pip install -e ".[https]"`. IT installs Caddy.
3. IT: DHCP reservation for the new laptop, DNS record updated to its address, firewall rule
   on the new laptop, CA trusted by the new laptop; certificate and key delivered to
   `C:\ProgramData\TestCentre\tls\` with restricted permissions (or a new certificate).
4. On the **old** laptop: Stop-TestCentre, `uninstall-startup-tasks.ps1`, and IT deletes
   the key file and removes its firewall rule. Two laptops must never answer for the same
   name at once.
5. On the new laptop: update `KIOSK_HTTPS_BIND_HOST` (and the TLS paths if different), run
   `python -m app.tls check`, then section 4 B.

## 7. Turning secure LAN mode off

Set `KIOSK_HTTPS_ENABLED=false`, run Stop-TestCentre then Start-TestCentre (stop ends Caddy
even though HTTPS is now off), `install-startup-tasks.ps1 -Replace` if tasks are installed,
and ask IT to disable the 443 rule. iPads that visited the site remember HTTPS for this
hostname for one year (HSTS): they will refuse a plain-HTTP version of that name.
