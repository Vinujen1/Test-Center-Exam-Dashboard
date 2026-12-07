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
- [ ] Copy each new Excel file into the **uploads** folder (section 3). Wait about 10
      seconds, then open **IMPORT-STATUS.txt** in the same folder: the file should say
      **"OK - imported for <today>"**.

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

## 3. Adding an exam Excel file (the uploads folder)

This is all you need to do each day. No dates to type, no portal, no restart.

1. Open File Explorer and go to the **uploads** folder (shortcut provided by IT:
   `...\data\uploads`).
2. **Copy** today's `.xlsx` file(s) into it. Several files are fine, at once or during the day.
3. Wait about **10 seconds**, then open **IMPORT-STATUS.txt** in the same folder (it is
   written by the system; do not edit it). For each file it says, in plain words:
   - **OK - imported for <today> and live** -> students can search for it now (the system
     already searched for every student in the file to check);
   - **Already imported** -> those records were already there; nothing changed;
   - **REJECTED** -> nothing changed; the reason is given (see section 7);
   - **Waiting / ACTION NEEDED: ... open in another program** -> close the file in Excel;
     it is then imported by itself.
4. Check on an iPad with one student number from the new file (or the practice number).

Good to know:
- Files are always added to **today's** schedule (this computer's date). The file name
  does not matter and is never used as a date.
- Yesterday's files can stay in the folder: they are **not** added to today, and
  yesterday's students disappear from the iPads at midnight by themselves.
- Removing a file from the folder does **not** remove its students. Corrections: section 6.
- A file that **contradicts** what is already published (same student and course, different
  room or time) is **rejected as a whole** and nothing changes.
- Only copy files **for today**. A file prepared for a later day must not go into
  `uploads` (it would be added to today): use a dated folder (below) or wait until that day.

**Advanced: preparing a future day.** Copy the file into
`...\data\incoming\YYYY-MM-DD` (the exam date, for example `2026-12-10`) instead. It is
stored and goes live on that day (only when IT has turned on dated folders). Files copied
directly into `incoming` wait as drafts for an Admin (section 4).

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

## 6. Correcting a schedule

Nothing is ever deleted; every published version can be restored. The uploads folder only
**adds** students: it never changes or removes a record that is already live, so a
corrected copy of a file is **rejected** ("REJECTED - ... changes an exam already
published"). Corrections are made by a **manager (Admin)** in the Staff Portal:

- **A wrong file went live** (wrong day, wrong file): **Version history** > the version
  **before** the wrong file > **Roll back**, with a reason. The iPads follow within seconds.
  Then delete the wrong file from the uploads folder (it is not imported again anyway).
- **One record is wrong** (room or time) or a student must be removed:
  1. **Dashboard** > **Download current Excel**;
  2. correct the record in Excel and save;
  3. **Upload Excel** > read the validation report > **Publish** with a reason.
  Files copied into the uploads folder later the same day are **added** to this corrected
  schedule.
- After a correction, check the student on an iPad.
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

Files from the **uploads** folder appear there as `uploads\<name>` and are explained in
**IMPORT-STATUS.txt** in the uploads folder:

| IMPORT-STATUS.txt says | What to do |
|---|---|
| OK - imported for <date> and live | Nothing |
| Already imported | Nothing |
| Found / Waiting: still being copied | Wait a few seconds |
| ACTION NEEDED: open in another program | Close the workbook in Excel |
| Trying again automatically | Wait; Windows was busy with the file |
| Published, but not confirmed yet | Wait 1 minute; if it stays, run Check-Status |
| REJECTED - changes an exam already published / overlaps / leaves out | Nothing changed. A manager corrects it (section 6) |
| REJECTED - not a usable workbook (headings, damaged, not .xlsx) | Re-export from the source system and copy it in again |
| NOT IMPORTED - added on an earlier day | If it is for today, save it again (or copy it in under a new name) |
| FAILED | Run Check-Status; save the workbook again to retry; contact support if it repeats |

File names with long numbers are shown as `[number]` (a name can contain a student number).

**Check-Status** also lists the latest uploads with their result, and shows "MOST RECENT
import failed" in red for the incoming folder.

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
