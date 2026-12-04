# Test Centre exam dashboard: staff guide

For Test Centre staff. No technical knowledge needed. **Testing period: use only the
practice (synthetic) schedules provided, never real student lists.**

**Words used here**
- **Laptop**: the Test Centre laptop that runs everything.
- **iPads**: the two student iPads.
- **Staff Portal**: the website for staff, opened **on the laptop only**: <http://127.0.0.1:8100>.
- **The three buttons** (shortcuts on the laptop desktop):
  **Check-Status**, **Start-TestCentre**, **Stop-TestCentre**.

---

## Daily checklist (one page)

**Morning (before students arrive)**
- [ ] Laptop is **plugged in**, switched on and signed in. Lid may stay open or closed (as set up by IT).
- [ ] Double-click **Check-Status**. The last line should be green ("everything looks healthy")
      or yellow. If it is **red**, see the troubleshooting table.
- [ ] Check-Status says **"Exam date ... = today"** (or an Admin-published schedule is active).
- [ ] On **each iPad**, at its own corner, open the dashboard bookmark. The welcome screen appears.
- [ ] On each iPad, type the **practice student number** for today and confirm the right
      exam appears. Press "Done"/wait for the screen to clear afterwards.

**During the day**
- [ ] After adding an Excel file, wait about 10 seconds, then check it in the Staff Portal
      (**Validation results** > *Incoming folder activity*).

**End of day**
- [ ] Nothing is required. Leave the laptop on and plugged in, or shut it down normally.
- [ ] Do **not** use Stop-TestCentre unless asked (it keeps the system off until Start-TestCentre).

---

## 1. Starting the system

It starts by itself when the laptop is switched on and signed in. Wait one minute, then
double-click **Check-Status**. If it says the services are not running, double-click
**Start-TestCentre** and wait for two green "is answering" lines.

## 2. Confirming both iPads are connected

1. Laptop: **Check-Status** shows "KIOSK_LAN_HOST ... is assigned" and the **iPad address**
   (for example `http://10.150.34.72:8000/`).
2. On each iPad, **at its normal location**: Wi-Fi must be the university network named by IT.
   Open Safari, tap the dashboard bookmark (the iPad address above).
3. Enter the practice student number. If the exam appears on **both** iPads, both are connected.

## 3. Adding an exam Excel file with File Explorer

1. Open File Explorer and go to the **incoming** folder (shortcut provided by IT:
   `...\data\incoming`).
2. Open (or create) the folder named with the **exam date**: `YYYY-MM-DD`, for example
   `2026-12-10`. Type it exactly: year-month-day with dashes.
3. **Copy** the `.xlsx` file into that dated folder.
4. Within about 10 seconds:
   - folder date **today** -> it goes **live** on the iPads automatically;
   - folder date **in the future** -> it is stored and goes live at midnight of that day;
   - folder date **in the past** -> it is refused.
5. Several files for the same day are **added together**. A file that **contradicts** what is
   already there (same student and course, different room or time) is **rejected as a whole**
   and nothing changes; see section 6.

Files copied directly into `incoming` (not into a dated folder) are **not** published: they
wait as drafts for an Admin (section 4).

## 4. Uploading through the Staff Portal

1. On the laptop open <http://127.0.0.1:8100> and sign in.
2. **Upload Excel** > choose the file. The check takes a few seconds.
3. **Validation results** shows errors (rows left out) and warnings. Read them.
4. Only an **Admin** can publish: **Publish schedule** > choose the checked file > confirm.
   The iPads show it within about 10 seconds. Staff accounts cannot publish.

## 5. Checking whether a schedule is live

- Staff Portal **Dashboard** > *Active schedule*: version, when published, number of students.
- **Check-Status** > *Live schedule*: "Exam date ... = today: students are being served".
- Best check: look up the practice student number on an iPad.

## 6. Correcting an incorrect schedule

Nothing is ever deleted; every published version can be restored.

- **A wrong file went live** (wrong day, wrong file): an **Admin** opens **Version history**,
  picks the last good version and chooses **Roll back**. The iPads follow within seconds.
- **One record is wrong** (room or time): the automatic folder will **not** overwrite an
  existing record (it rejects the corrected file as a "conflict"). An Admin either
  1. rolls back to the version **before** the wrong file, then you copy the **corrected** file
     into the dated folder again, or
  2. uploads one **complete, corrected** schedule for the day (section 4) and publishes it.
     After this, add further changes for that day through the Staff Portal too.
- If unsure, do not keep copying files: contact the system owner (section 12).

## 7. Recognising import errors

Staff Portal > **Validation results** > *Incoming folder activity* shows each file:

| Label | Meaning | What to do |
|---|---|---|
| Live now / Scheduled / Draft created | OK | Nothing |
| Nothing new / Already imported | The records were already there | Nothing |
| Rejected: conflict | The file contradicts the day's schedule. **Nothing changed.** | Section 6 |
| Rejected: file cannot be used / Refused | Not a valid schedule workbook (wrong columns, damaged, too large, not `.xlsx`) | Re-export from the source system and copy again |
| Rejected: date has passed | Folder date is in the past | Use the correct date folder |
| Import failed | Unexpected problem; retried automatically every 5 minutes | If still failing after 15 minutes, run Check-Status and contact support |

**Check-Status** also shows "MOST RECENT import failed" in red with the reason.

## 8. If the iPads cannot open the dashboard

1. Run **Check-Status** on the laptop and follow the first red line.
2. "Student kiosk ... Not running" -> **Start-TestCentre**.
3. "KIOSK_LAN_HOST ... is NOT assigned" -> the laptop's network address changed or Wi-Fi is
   off. Make sure the laptop's Wi-Fi is connected to the university network. If it still
   fails, **contact the system owner/IT** (the address must be updated; staff cannot fix it).
4. Laptop OK but one iPad fails -> on that iPad check Wi-Fi (Settings > Wi-Fi) is the correct
   network, then reload the page. Try the other iPad: if one works, the problem is that iPad
   or its location's Wi-Fi.
5. Both iPads fail but Check-Status is all green -> the network may be blocking the iPads
   (firewall or Wi-Fi isolation). **Contact IT**; do not change any settings.
6. Meanwhile, students can be helped from the printed schedule / staff desk as usual.

## 9. If Excel updates stop appearing

1. **Check-Status** -> "Folder importer running"? If not, Stop-TestCentre then Start-TestCentre.
2. Was the file copied into the **right dated folder** (`YYYY-MM-DD`) and is it `.xlsx`?
3. Is the file still **open in Excel**? Close it; it is imported once the copy is complete.
4. Look at *Incoming folder activity* for a "Rejected" or "Refused" line (section 7).
5. Check-Status says the active schedule is **not for today**? Today's folder may be empty
   or all its files were rejected.

## 10. Restarting the application safely

Double-click **Stop-TestCentre**, wait for "is stopped" (two lines), then double-click
**Start-TestCentre** and wait for two green "is answering" lines. Restarting never loses a
published schedule. Avoid restarting while an Admin is in the middle of publishing.

## 11. Shutting the system down

- **End of day / weekend:** shut the laptop down normally (Start > Power > Shut down).
  Everything starts again automatically next time.
- **Keep it off** (maintenance, end of term): **Stop-TestCentre**. It stays off, even after a
  reboot, until someone runs **Start-TestCentre**.

## 12. Who to contact

| Problem | Contact |
|---|---|
| Laptop network address changed, iPads blocked by the network, firewall, Wi-Fi | University IT Service Desk: ______________________ |
| Windows account, permissions on the data folder, power/sleep settings, startup tasks | University IT Service Desk: ______________________ |
| Wrong schedule that you cannot fix with rollback, red Check-Status lines you do not understand | System owner (Test Centre): ______________________ |
| Admin access to the Staff Portal | Test Centre manager: ______________________ |

When you call, read out the red lines from **Check-Status** (they contain no student data).

---

## Troubleshooting table

| You see | Likely cause | Do this |
|---|---|---|
| Check-Status: "Student kiosk ... Not running" | Laptop just started, crashed, or was stopped | Start-TestCentre; if it fails again, contact the system owner |
| Check-Status: "Services were STOPPED on purpose" | Someone used Stop-TestCentre | Start-TestCentre |
| Check-Status: "...could not start because of its configuration" | A setting in the configuration file is wrong | Contact the system owner (read them the red line) |
| Check-Status: "KIOSK_LAN_HOST ... is NOT assigned" | Laptop IP address changed / Wi-Fi off | Reconnect Wi-Fi; otherwise contact IT / system owner |
| Check-Status: "Port ... is used by another program" | Another program took the port | Restart the laptop; if it repeats, contact the system owner |
| Check-Status: "Folder importer has stopped" or "last looked ... min ago" | Staff Portal problem | Stop-TestCentre, then Start-TestCentre |
| Check-Status: "MOST RECENT import failed" | Last Excel file was rejected | Read the reason; see section 7 |
| Check-Status: "Active schedule is for <date>, not today" | No schedule for today | Copy today's file into today's dated folder |
| Check-Status: "Kiosk and Staff Portal use DIFFERENT data folders" | Configuration problem | Contact the system owner |
| iPad: "Exam information is not available right now" | No schedule for today, or not live yet | Sections 5 and 9 |
| iPad: page does not load / times out, or "We couldn't reach the exam information service" | Kiosk stopped, IP changed, or network blocks the iPad | Section 8 |
| iPad: "The kiosk is busy. Please wait ... seconds" | More than 30 lookups in one minute across both iPads | Wait the seconds shown; it clears by itself |
| Staff Portal does not open on the laptop | Staff Portal stopped | Start-TestCentre |
| Staff Portal opens on an iPad | It must not. | Contact the system owner immediately |
