# Optional LAN mode (student kiosk only)

This page covers two opt-in ways for iPads to reach the student kiosk:

- **Plain-HTTP LAN mode** (`KIOSK_LAN_ENABLED`, below): quick network tests, synthetic data only.
- **Secure LAN mode** (`KIOSK_HTTPS_ENABLED`, [further down](#secure-lan-mode-https)):
  the kiosk itself serves HTTPS with an IT-issued certificate. No extra software. This is
  the mode intended for eventual approved use.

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

# Secure LAN mode (HTTPS)

**Status: implemented and tested with synthetic data; needs the IT items in step 1 before
use.** Real student records additionally need the privacy/security sign-off and Entra staff
sign-in listed under *Production prerequisites* above.

## How it works

The student kiosk (`python -m app`) serves HTTPS **itself**, using uvicorn's built-in TLS
(`ssl_certfile` / `ssl_keyfile`). Nothing else is installed: no Caddy, IIS or Nginx.

```
iPad (Safari) --HTTPS--> kiosk on <KIOSK_HTTPS_BIND_HOST>:8000   (one listener, HTTPS only)
Laptop browser --HTTP--> Staff Portal on 127.0.0.1:8100            (never on the network)
```

| | HTTP (default) | Plain-HTTP LAN | **Secure LAN (`KIOSK_HTTPS_ENABLED=true`)** |
|---|---|---|---|
| Kiosk listens on | `127.0.0.1:8000` | `KIOSK_LAN_HOST:8000` | exactly `KIOSK_HTTPS_BIND_HOST:8000` (never `0.0.0.0`) |
| Protocol | HTTP | HTTP | **HTTPS only**: no plain-HTTP listener exists |
| iPad / browser address | `http://127.0.0.1:8000/` | `http://<ip>:8000/` | `https://<KIOSK_HTTPS_HOSTNAME>:8000/` |
| Accepted `Host` names | `127.0.0.1`, `localhost` | + the LAN IP | **only** `KIOSK_HTTPS_HOSTNAME` (not the IP, not localhost) |
| Auto-reload, `/api/docs` | dev only | off | **off**, even with `KIOSK_ENV=development` |
| HSTS header | no | no | `max-age=31536000` (this hostname only) |
| Staff Portal | `127.0.0.1:8100` | `127.0.0.1:8100` | `127.0.0.1:8100` (HTTP, local only, unchanged) |
| Publishing, Excel import, lookups, rate limit | unchanged | unchanged | unchanged |

TLS settings: TLS 1.2 minimum (TLS 1.3 preferred); for TLS 1.2 only forward-secret AEAD
ciphers (`ECDHE+AESGCM:ECDHE+CHACHA20`); the whole certificate chain in the file is sent;
no `Server` header; `X-Forwarded-*` never trusted.

Fail-closed rules (all tested). The kiosk does **not** start if:

- any of hostname, bind IP, certificate or key is missing (exit code 2);
- `KIOSK_LAN_ENABLED` is also true (exit code 2);
- the hostname is not one fully-qualified DNS name (no IP, wildcard, port or `https://`);
- the bind IP is not one private IPv4 address (`0.0.0.0`, loopback, public, link-local refused);
- the certificate or key path is relative or **inside the project folder** (so they can
  never be committed, copied with the code, or served);
- the certificate check fails (exit code 5): files missing or not PEM, key does not match
  the certificate, expired or not yet valid, hostname not in its Subject Alternative
  Names, not issued for server authentication, password-protected key, or a key inside
  the certificate file.

It warns (but starts) if the certificate expires within 30 days, is self-signed, or has
no intermediate certificates. Certificate validation is never bypassed anywhere: not in
the app, the scripts, or the tests.

## 1. What IT must provide or approve (do not do these yourself)

| Item | Detail |
|---|---|
| Hostname | e.g. `testcentre-kiosk.<internal domain>` (the example names in this repo are fictitious) |
| Fixed address | DHCP reservation for the laptop's Wi-Fi/Ethernet adapter, or a static IP |
| DNS record | `A` record: hostname -> that address, resolvable from the iPads' network **and** the laptop |
| Certificate | Server certificate for the hostname (in its SAN), PEM, **full chain** (server certificate first, then intermediates), from a CA the iPads trust |
| Private key | PEM, **unencrypted** (the unattended service cannot type a password), delivered securely |
| iPad trust | If the CA is internal: its CA certificate installed and *fully trusted* on both iPads by device management. Never by tapping past a warning |
| Laptop trust | The same CA trusted by the laptop (domain-joined laptops usually already do), so `Check-Status.cmd` can verify HTTPS |
| Firewall | Inbound **TCP 8000** to `KIOSK_HTTPS_BIND_HOST`, for the venv's `python.exe`, ideally only from the two iPads. Never port 8100 |
| Wi-Fi | Device-to-device traffic between the iPads and the laptop allowed (no client isolation) |
| Approval | Network/security approval for the service; privacy approval before real records |

Example firewall rule for IT (names/addresses are examples). If the plain-HTTP test rule
from the section above exists, it already covers TCP 8000; IT may keep, rename or replace it:

```powershell
New-NetFirewallRule -DisplayName "Exam Kiosk HTTPS (TCP 8000, 2 iPads)" `
  -Direction Inbound -Action Allow -Protocol TCP `
  -LocalAddress <LAN-IP> -LocalPort 8000 -RemoteAddress <IPAD1_IP>,<IPAD2_IP> `
  -Profile Domain,Private
```

## 2. Install and configure (laptop, PowerShell, from `backend\`)

1. Install the certificate-check package (once per `.venv`; nothing else is installed):

   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[https]"
   ```

2. Store IT's files **outside the project**, readable only by the account that runs the
   services (and administrators), e.g. `C:\ProgramData\TestCentre\tls\kiosk-fullchain.pem`
   and `kiosk-key.pem`. Never e-mail the key, never put it in the project, OneDrive or a
   backup of the code (`.gitignore` also excludes `*.pem`, `*.key`, `*.pfx`). If IT
   supplies a `.pfx`, ask IT for PEM files instead.

3. Edit `backend\.env` (see `.env.example`):

   ```dotenv
   KIOSK_LAN_ENABLED=false
   KIOSK_HTTPS_ENABLED=true
   KIOSK_HTTPS_HOSTNAME=testcentre-kiosk.example.ca
   KIOSK_HTTPS_BIND_HOST=<the laptop's reserved LAN IP>
   KIOSK_TLS_CERT_FILE=C:/ProgramData/TestCentre/tls/kiosk-fullchain.pem
   KIOSK_TLS_KEY_FILE=C:/ProgramData/TestCentre/tls/kiosk-key.pem
   KIOSK_PORT=8000
   ```

4. Check the certificate (read-only; prints public details only):

   ```powershell
   .\.venv\Scripts\python.exe -m app.tls check
   ```

   It must end with `Certificate configuration: OK`.

5. Check DNS from the laptop: `Resolve-DnsName testcentre-kiosk.example.ca` must return
   `KIOSK_HTTPS_BIND_HOST`.

## 3. Start, stop, status

The same scripts as always; in secure mode they adapt automatically.

| Action | Command | In secure LAN mode it also... |
|---|---|---|
| Start | `scripts\windows\Start-TestCentre.cmd` | runs `app.tls check` first and does **not** start the kiosk if it fails (the Staff Portal still starts); then verifies `https://<hostname>:8000/api/health` with full certificate validation by Windows |
| Stop | `scripts\windows\Stop-TestCentre.cmd` | nothing extra: the kiosk is the same single Python process |
| Status | `scripts\windows\Check-Status.cmd` | reports: kiosk listening only on the bind IP; HTTPS answering with a certificate this laptop trusts; plain HTTP **not** answered; certificate check; DNS; bind IP assigned; firewall rules; a kiosk still running with old settings |
| Autostart | `install-startup-tasks.ps1` (admin/IT) | unchanged tasks; warns that the task account must be able to read the key |

Manual fallback (two terminals, from `backend\`):

```powershell
.\.venv\Scripts\python.exe -m app --no-reload   # kiosk: HTTPS on <bind IP>:8000
.\.venv\Scripts\python.exe -m app.admin         # staff portal: http://127.0.0.1:8100
```

The kiosk log (`logs\kiosk.log`) shows `SECURE LAN MODE: HTTPS only on <ip>:8000 ...`
with the certificate expiry date, or `TLS: ...` lines explaining why it refused to start.
Exit codes: 2 invalid `.env`, 3 port 8000 in use, 4 bind IP not assigned (after waiting
`KIOSK_LAN_WAIT_SECONDS`), 5 certificate not usable.

On the laptop itself, open the kiosk at `https://<hostname>:8000/` too:
`http://127.0.0.1:8000/` does not exist in this mode.

## 4. Testing with synthetic records

### A. Automated (no network, no IT, nothing installed or trusted)

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_https_mode.py tests\test_windows_scripts.py -v
```

These start the **real** kiosk with the same TLS options as `python -m app`, on
`127.0.0.1` and a random port, with a throwaway test CA and certificate created in a temp
folder (never trusted system-wide), holding one synthetic student (`999300001`). They prove:
HTTPS health and synthetic lookups work (found and not-found); HSTS present, `Server`
hidden; plain HTTP gets no answer from the HTTPS listener; a client without the test CA,
and a client expecting another name, both reject the certificate; IP/localhost `Host`
headers are refused; HTTP development mode still works; bad certificates (wrong name,
expired, not yet valid, not server-auth, encrypted or mismatched key, missing) stop
start-up before anything binds; the Staff Portal stays on `127.0.0.1:8100`; and the
Windows scripts' HTTPS check reports an untrusted certificate instead of skipping it.

### B. On the laptop and both iPads (after step 1 is complete)

1. `backend\.env` as in step 2; `python -m app.tls check` = OK; DNS correct.
2. Publish a **synthetic** schedule for today (numbers 999xxxxxx are reserved, never real):

   ```powershell
   $today = Get-Date -Format yyyy-MM-dd
   .\.venv\Scripts\python.exe -m devtools.synthetic_schedule --exam-date $today --out "..\data\incoming\synthetic-$today.xlsx"
   ```

   then Staff Portal (`http://127.0.0.1:8100`) > Drafts > validate > Publish, and note one
   student number from the draft preview.
3. `Stop-TestCentre.cmd`, then `Start-TestCentre.cmd`: both services `OK`; the kiosk line
   says "certificate verified by Windows". `Check-Status.cmd`: no FAIL; in particular
   "Plain HTTP on port 8000 gets no answer (HTTPS only)".
4. On the laptop (never add `-k`/`--insecure`: a certificate error is a finding for IT):

   ```powershell
   curl.exe -i https://testcentre-kiosk.example.ca:8000/api/health   # 200 + strict-transport-security
   curl.exe -i http://<LAN-IP>:8000/api/health                       # must FAIL (empty reply / reset)
   curl.exe -i https://<LAN-IP>:8000/api/health                      # must FAIL: IP not in certificate
   curl.exe -i http://127.0.0.1:8000/api/health                      # must FAIL: not listening there
   curl.exe -i http://127.0.0.1:8100/api/health                      # 200: Staff Portal, local
   ```

5. On **each iPad**, at its real location, in Safari: `https://testcentre-kiosk.example.ca:8000/`.
   The padlock shows with **no warning**; tap *aA* > *Website settings* / the padlock to
   confirm the certificate is issued to that name. Look up the synthetic number: the same
   exam as the Staff Portal preview. Look up `999999999`: "no exams found".
6. Negative checks from each iPad (all must fail):
   `http://testcentre-kiosk.example.ca:8000/` (no page),
   `https://<LAN-IP>:8000/` (certificate warning: tap **Back**, never "visit this website"),
   `http://<LAN-IP>:8100/` and `https://testcentre-kiosk.example.ca:8100/` (no connection).
7. Publish a change (e.g. room) and confirm both iPads show it within 5 s; roll back in
   Versions and confirm both revert.
8. Afterwards roll back / publish the real schedule through the Staff Portal as usual.

## 5. Troubleshooting (HTTPS)

| Symptom | Cause and action |
|---|---|
| Start: "certificate configuration is not usable"; kiosk exit code 5 | Run `python -m app.tls check`; it names the problem (expired, wrong name, key mismatch, encrypted key, not PEM, file missing/unreadable). Ask IT for corrected files. |
| `logs\kiosk-startup-error.log` mentions `KIOSK_HTTPS_*` / `KIOSK_TLS_*` | A value is missing/invalid, a path is relative or inside the project, or `KIOSK_LAN_ENABLED` is also true. Fix `backend\.env`. |
| Exit code 4 / "not assigned to this computer" | The laptop does not have `KIOSK_HTTPS_BIND_HOST` (IP changed, Wi-Fi off). IT must fix the reservation **and** DNS. |
| Exit code 3 / port 8000 in use | The kiosk is already running (Check-Status), or another program uses 8000. |
| Check-Status: "certificate NOT trusted by this laptop" | The laptop does not trust IT's CA, or the chain lacks intermediates. Ask IT; do not install CAs yourself. |
| Check-Status: "Plain HTTP on port 8000 is answered" / "started WITHOUT HTTPS mode" | An old HTTP kiosk is still running: Stop-TestCentre, then Start-TestCentre. |
| iPad: "This connection is not private" | iPad does not trust the CA (needs device-management profile), the IP was typed instead of the name, or the certificate expired. **Never** tap through. |
| iPad: "Safari can't find the server" | DNS: the iPads' network cannot resolve the hostname. Ask IT. |
| iPad: page never loads / times out | Firewall rule for TCP 8000 missing or limited to other IPs, Wi-Fi client isolation, or kiosk not running. |
| iPad: "Safari can't open the page ... network connection was lost" with `http://` | Expected: plain HTTP is not served. Use `https://`. |
| HTTP 400 "Invalid host header" | The URL used the IP address or another name; use exactly `https://<KIOSK_HTTPS_HOSTNAME>:8000/`. |
| Page loads, lookups say unavailable | No schedule published for today, or the shared 30-per-minute limit: same as HTTP mode. |
| Certificate expires within 30 days (WARN) | Ask IT to renew; replace both files, then Stop/Start. |
| Laptop browser: `http://127.0.0.1:8000` no longer works | Expected in secure mode; use `https://<hostname>:8000/`. |

## 6. Moving secure LAN mode to another Windows laptop

The certificate belongs to the **hostname**, but the DNS record, DHCP reservation and
firewall rule belong to the **laptop**. Never copy the private key yourself.

1. Follow README section 5 (code, `.venv`, both frontend builds, `data\` backup) and test on
   localhost first with `KIOSK_HTTPS_ENABLED=false`.
2. `pip install -e ".[https]"` in the new `.venv`.
3. IT: reservation for the new laptop, DNS record moved to its address, firewall rule on the
   new laptop, CA trusted by the new laptop; certificate and key delivered to
   `C:\ProgramData\TestCentre\tls\` with restricted permissions (or a new certificate).
4. On the **old** laptop: Stop-TestCentre, `uninstall-startup-tasks.ps1`; IT deletes the key
   file and its firewall rule. Two laptops must never answer for the same name at once.
5. On the new laptop: set `KIOSK_HTTPS_BIND_HOST` (and the TLS paths if different), run
   `python -m app.tls check`, then section 4 B.

## 7. Turning secure LAN mode off

Set `KIOSK_HTTPS_ENABLED=false`, run Stop-TestCentre then Start-TestCentre, and ask IT to
disable the firewall rule if it is no longer needed. The kiosk returns to
`http://127.0.0.1:8000/`. iPads that visited the site remember HTTPS for this hostname for
one year (HSTS): they will refuse a plain-HTTP version of that name.
