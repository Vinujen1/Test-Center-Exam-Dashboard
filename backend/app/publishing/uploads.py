"""THE day-to-day workflow: staff copy Excel workbooks into ONE folder, data/uploads/.

    staff copy morning.xlsx into data/uploads/ (File Explorer)
        -> the KIOSK notices it (scan every KIOSK_IMPORT_POLL_SECONDS; no OS watcher needed)
        -> waits until the copy has finished (same size + time for settle_seconds, and the
           file can be opened: Windows refuses to open a file that is still being copied)
        -> the SAME pipeline as the dated folders (app.publishing.autoimport.DatedImporter):
           validate the workbook alone -> combine with TODAY's schedule -> stage -> publish
           (new immutable version, atomic active.json swap, audited, can be rolled back)
        -> asks the running kiosk to load it NOW and looks up every student in the file
           (published -> loaded -> verified)
        -> records the outcome (publish/uploads-ledger.json) and explains it to staff in
           data/uploads/IMPORT-STATUS.txt

Which exam day: the LOCAL date on which the file's content is FIRST imported. Nothing is
ever read from the file name. The ledger remembers, per file, which content was imported
for which day, so after midnight or a restart:
    same name, same size + time (or same bytes)       -> already handled: never re-imported
    same name, re-saved without changing any record   -> already handled (an earlier day's
                                                         workbook opened and saved again)
    same name, new records, imported TODAY before     -> a CORRECTED copy: additions are
                                                         accepted; a changed or removed
                                                         record rejects the whole file
    same name, new records, last imported on an       -> a new workbook for today (a name
    EARLIER day                                          reused day after day)
    new name                                          -> a new workbook for today
A file that was seen but could not be imported before its day ended is NOT imported into
the next day by itself (it is reported; saving it again, or under a new name, imports it).

Combining rules, conflicts and corrections: exactly those of the dated folders (see
autoimport.py). A conflicting file changes nothing. Removing a file from the folder
never removes its records: corrections go through the Staff Portal or a rollback.

Robustness:
  * one owner: only the kiosk process runs this, and every scan holds publish/.import.lock,
    the lock the staff portal's incoming-folder importer also takes, so two importers
    never combine-and-publish at the same time;
  * write-ahead: "processing" + the day is recorded BEFORE publishing, so a crash or a
    restart mid-import resumes safely (re-importing is idempotent: records already in the
    day's schedule are skipped, never duplicated);
  * temporary file-access errors (Windows Defender, the Search indexer, a publish by an
    Admin) are retried with a growing delay, at most MAX_ATTEMPTS times, then reported;
  * a workbook held open by Excel waits (and is reported after LOCKED_ATTENTION_SECONDS);
  * one bad file never stops the others or the scanner.

Privacy: no student data in logs, the ledger or the status file. A file name may contain a
student number, so the ledger is keyed by a hash of the name and only a display name with
long digit runs masked ("Student_[number].xlsx") is ever stored or shown.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum

from app.publishing.auth import Actor
from app.publishing.autoimport import AutoOutcome, DatedImporter
from app.publishing.errors import PublicationBusyError, PublishingError
from app.publishing.fsutil import (
    append_json_line,
    atomic_write_bytes,
    atomic_write_model,
    describe_failure,
    read_model,
    replace_with_retry,
    sha256_bytes,
)
from app.publishing.importer import _ImportLock
from app.publishing.models import PriorImport, UploadEntry, UploadsLedger
from app.publishing.paths import safe_display_name
from app.publishing.service import PublishingService
from app.schedule.models import ScheduleRejectedError
from app.schedule.parser import CombinableRow, read_combinable_rows, read_schedule_bytes

logger = logging.getLogger(__name__)

# The folder is the authority (Windows permissions on data/uploads), like the dated folders.
UPLOADS_ACTOR = Actor(kind="folder-auto-import", name="uploads-folder", filesystem_authorised=True)
MAX_ATTEMPTS = 5
RETRY_DELAYS = (15.0, 30.0, 60.0, 120.0, 240.0)  # seconds before attempt 2, 3, ...
LOCKED_ATTENTION_SECONDS = 120.0  # then the status file asks staff to close the workbook
RECONFIRM_SECONDS = 30.0  # how often a not-yet-confirmed publication is checked again
MAX_LEDGER_ENTRIES = 500
_LONG_NUMBER = re.compile(r"[0-9]{7,}")

# (published version id, the file's rows) -> (kiosk loaded it, every row answered)
Verifier = Callable[[str, tuple[CombinableRow, ...]], tuple[bool, bool]]


class UploadStatus(StrEnum):
    DETECTED = "detected"  # seen; waiting for the copy to finish
    WAITING = "waiting"  # cannot be opened yet: still copying, or open in Excel
    PROCESSING = "processing"  # being validated / combined / published
    RETRYING = "retrying"  # a temporary file-access problem; tried again automatically
    PUBLISHED = "published"  # live, loaded by the kiosk and verified by a lookup
    UNCONFIRMED = "published_unconfirmed"  # published; the kiosk has not confirmed it yet
    NO_NEW_RECORDS = "no_new_records"  # everything in it was already in today's schedule
    CONFLICT = "conflict"  # rejected: contradicts published records; nothing changed
    REJECTED = "rejected"  # rejected: not a usable schedule workbook; nothing changed
    FAILED = "failed"  # needs attention (gave up retrying, or its day ended)


FINAL = frozenset(
    {
        UploadStatus.PUBLISHED,
        UploadStatus.UNCONFIRMED,
        UploadStatus.NO_NEW_RECORDS,
        UploadStatus.CONFLICT,
        UploadStatus.REJECTED,
        UploadStatus.FAILED,
    }
)
APPLIED = frozenset({UploadStatus.PUBLISHED, UploadStatus.UNCONFIRMED, UploadStatus.NO_NEW_RECORDS})


def display_name(name: str) -> str:
    """Safe to store and show: base name, limited characters, long numbers masked."""
    return _LONG_NUMBER.sub("[number]", safe_display_name(name))


def name_key(name: str) -> str:
    """Ledger key: Windows file names are case-insensitive; the raw name is never stored."""
    return hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()


def is_candidate(name: str) -> bool:
    """A workbook to import (not an Excel "~$" lock file, hidden file or anything else)."""
    return not name.startswith(("~$", ".")) and name.lower().endswith(".xlsx")


def _records(rows: Iterable[CombinableRow]) -> frozenset[tuple[str, object]]:
    return frozenset((r.student_number, r.assignment) for r in rows)


class UploadsImporter:
    def __init__(
        self,
        service: PublishingService,
        *,
        settle_seconds: float = 3.0,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] | None = None,
        today: Callable[[], date] = date.today,  # LOCAL date of the Test Centre computer
        verifier: Verifier | None = None,
    ) -> None:
        self._service = service
        self._paths = service.paths
        self._dated = DatedImporter(service, today=today, actor=UPLOADS_ACTOR)
        self._settle = settle_seconds
        self._monotonic = monotonic
        self._clock = clock or (lambda: datetime.now(UTC))
        self._today = today
        self._verifier = verifier
        # key -> (size, mtime_ns, first seen with that size/time): the copy-finished check
        self._pending: dict[str, tuple[int, int, float]] = {}
        self._locked_since: dict[str, float] = {}
        self._last_status_body: str | None = None
        # Ledger DAMAGED: the files that were already in the folder then. Those last changed
        # before today are NOT imported (they may be an earlier day's workbooks). A MISSING
        # ledger is the first run (e.g. right after the update): nothing is suspected.
        # None until the ledger was first looked at.
        self._suspects: set[str] | None = None
        # For the kiosk status file (diagnostics).
        self.last_scan_at: datetime | None = None
        self.last_scan_error: str | None = None

    # ------------------------------------------------------------------ ledger
    def load_ledger(self) -> UploadsLedger:
        return self._read_ledger()[0]

    def _read_ledger(self) -> tuple[UploadsLedger, str]:
        """(ledger, "ok" | "missing" | "damaged")."""
        try:
            return read_model(self._paths.uploads_ledger, UploadsLedger), "ok"
        except FileNotFoundError:
            return UploadsLedger(), "missing"
        except PublishingError:
            return UploadsLedger(), "damaged"

    def _note_ledger_state(self, state: str, items: list[os.DirEntry[str]]) -> None:
        """If the ledger is damaged (at start-up or later), keep it for IT and remember which
        files were already here (they are checked by `_suspect`)."""
        if self._suspects is None:
            self._suspects = set()
        if state == "damaged":
            self._suspects = {name_key(i.name) for i in items if is_candidate(i.name)}
            stamp = self._clock().strftime("%Y%m%dT%H%M%SZ")
            kept = self._paths.publish / f"uploads-ledger.damaged-{stamp}.json"
            try:
                replace_with_retry(self._paths.uploads_ledger, kept)
            except OSError as exc:
                logger.error("Damaged uploads ledger not kept: %s", describe_failure(exc))
            logger.error(
                "Uploads ledger unreadable: kept as %s; starting a new one. Workbooks already "
                "in data/uploads that were last changed before today are NOT imported.",
                kept.name,
            )

    def _suspect(self, key: str, mtime_ns: int, today: date) -> bool:
        """A file present when the ledger was lost, last changed on an EARLIER day."""
        if not self._suspects or key not in self._suspects:
            return False
        self._suspects.discard(key)
        changed_on = datetime.fromtimestamp(mtime_ns / 1e9).date()  # local date
        return changed_on < today

    def _save(self, ledger: dict[str, UploadEntry]) -> None:
        newest = sorted(ledger.items(), key=lambda kv: kv[1].at, reverse=True)
        atomic_write_model(
            self._paths.uploads_ledger,
            UploadsLedger(entries=dict(newest[:MAX_LEDGER_ENTRIES])),
        )

    def _history(self, entries: list[UploadEntry]) -> None:
        """Append-only record of every outcome (shared with the incoming-folder importer)."""
        for entry in entries:
            append_json_line(
                self._paths.import_history,
                {
                    "key": f"uploads/{entry.file}",
                    **entry.model_dump(mode="json", exclude={"prior", "mtime_ns"}),
                },
            )

    # ------------------------------------------------------------------ scanning
    def scan_once(self) -> list[UploadEntry]:
        """Look at data/uploads/ once. Returns the entries that changed in THIS scan."""
        self._paths.uploads.mkdir(parents=True, exist_ok=True)
        lock = _ImportLock(self._paths.import_lock)
        if not lock.acquire():
            return []  # the staff portal's importer is working; try again next scan
        try:
            return self._scan(lock)
        finally:
            lock.release()

    def _scan(self, lock: _ImportLock) -> list[UploadEntry]:
        with os.scandir(self._paths.uploads) as listing:
            items = sorted(listing, key=lambda e: e.name)
        model, state = self._read_ledger()
        self._note_ledger_state(state, items)
        ledger = dict(model.entries)
        changed: list[UploadEntry] = []
        today = self._today()
        seen: set[str] = set()

        def save_now(key: str, entry: UploadEntry) -> None:
            ledger[key] = entry
            self._save(ledger)

        for item in items:
            name = item.name
            if not is_candidate(name):
                continue
            key = name_key(name)
            seen.add(key)
            lock.refresh()
            previous = ledger.get(key)
            try:
                if item.is_symlink() or not item.is_file(follow_symlinks=False):
                    entry: UploadEntry | None = self._not_a_file(name, previous, today)
                else:
                    stat = item.stat(follow_symlinks=False)
                    if previous is None and self._suspect(key, stat.st_mtime_ns, today):
                        entry = self._final(
                            self._new(name, stat.st_size, stat.st_mtime_ns, None, today),
                            UploadStatus.FAILED,
                            "ledger_lost_old_file",
                        )
                        ledger[key] = entry
                        changed.append(entry)
                        continue
                    entry = self._handle(
                        key, name, stat.st_size, stat.st_mtime_ns, previous, today, save_now
                    )
            except OSError:
                continue  # vanished or unreadable right now: try again next scan
            except Exception as exc:  # noqa: BLE001 - one file must never stop the others
                logger.error("Uploads file %s failed: %s", key[:8], describe_failure(exc))
                base = ledger.get(key) or self._new(name, 0, 0, previous, today)
                entry = self._final(base, UploadStatus.FAILED, type(exc).__name__)
            if entry is not None and entry != ledger.get(key):
                ledger[key] = entry
                changed.append(entry)
        now = self._clock()
        for key, entry in list(ledger.items()):
            if key not in seen and not entry.missing:
                # Removed from the folder. Its records stay published (deliberately).
                ledger[key] = entry.model_copy(update={"missing": True, "at": now})
                changed.append(ledger[key])
        self._pending = {k: v for k, v in self._pending.items() if k in seen}
        self._locked_since = {k: v for k, v in self._locked_since.items() if k in seen}
        if changed:
            self._history(changed)  # first: history is never lost to a crash
            self._save(ledger)
        try:
            self._dated.roll_over()  # a new exam day began: record its schedule as live
        except Exception as exc:  # noqa: BLE001 - never stop the scanner
            logger.error("Exam-day roll-over failed: %s", describe_failure(exc))
        self.write_status_text(ledger, today)
        return changed

    def _handle(
        self,
        key: str,
        name: str,
        size: int,
        mtime: int,
        previous: UploadEntry | None,
        today: date,
        save_now: Callable[[str, UploadEntry], None],
    ) -> UploadEntry | None:
        same = previous is not None and (previous.size, previous.mtime_ns) == (size, mtime)
        if previous is not None and same:
            if previous.missing:  # put back unchanged: still already handled
                previous = previous.model_copy(update={"missing": False})
            status = UploadStatus(previous.status)
            if status in FINAL:
                if status is UploadStatus.UNCONFIRMED:
                    return self._reconfirm(previous, today)
                return previous  # already handled (also after a restart or midnight)
            if (previous.exam_date or previous.detected_on) < today:
                return self._from_earlier_day(name, previous)
            if (
                status is UploadStatus.RETRYING
                and previous.retry_at is not None
                and self._clock() < previous.retry_at
            ):
                return previous
            current = previous
        else:
            current = self._new(name, size, mtime, previous, today)
        # The copy-finished check (also after a restart: cheap, and safe).
        now = self._monotonic()
        pending = self._pending.get(key)
        if pending is None or pending[:2] != (size, mtime):
            self._pending[key] = (size, mtime, now)
            return current
        if now - pending[2] < self._settle:
            return current
        return self._process(key, name, size, current, save_now)

    def _new(
        self, name: str, size: int, mtime: int, previous: UploadEntry | None, today: date
    ) -> UploadEntry:
        """A file not seen before, or a new copy of one (different size or time)."""
        prior = None
        if previous is not None:
            if previous.status in APPLIED and previous.sha256:
                prior = PriorImport(
                    sha256=previous.sha256,
                    status=previous.status,
                    detail=previous.detail,
                    exam_date=previous.exam_date,
                    version_id=previous.version_id,
                    kiosk_loaded=previous.kiosk_loaded,
                    kiosk_verified=previous.kiosk_verified,
                )
            else:
                prior = previous.prior  # compare with the last copy that WAS applied
        return UploadEntry(
            file=display_name(name),
            size=size,
            mtime_ns=mtime,
            status=UploadStatus.DETECTED,
            detected_on=today,
            prior=prior,
            at=self._clock(),
        )

    def _process(
        self,
        key: str,
        name: str,
        size: int,
        current: UploadEntry,
        save_now: Callable[[str, UploadEntry], None],
    ) -> UploadEntry:
        path = self._paths.uploads / name
        try:
            if not path.resolve(strict=True).is_relative_to(self._paths.uploads.resolve()):
                return self._final(current, UploadStatus.REJECTED, "outside_uploads_folder")
            data = read_schedule_bytes(path)  # read ONCE: .xlsx + size limits
        except PermissionError:
            return self._waiting(key, current)  # still copying, or open in Excel
        except ScheduleRejectedError as exc:
            self._pending.pop(key, None)
            return self._final(current, UploadStatus.REJECTED, exc.reason.value)
        except OSError:
            return current  # vanished for a moment: next scan
        self._locked_since.pop(key, None)
        if len(data) != size:
            return current  # changed while reading: wait for it to settle again
        digest = sha256_bytes(data)
        today = self._today()
        prior = current.prior
        if prior is not None and self._same_records(prior, digest, data, today):
            self._pending.pop(key, None)
            logger.info("Uploads file %s: unchanged records; not imported again", key[:8])
            return current.model_copy(
                update={
                    "status": prior.status,
                    "detail": prior.detail,
                    "sha256": digest,
                    "exam_date": prior.exam_date,
                    "version_id": prior.version_id,
                    "kiosk_loaded": prior.kiosk_loaded,
                    "kiosk_verified": prior.kiosk_verified,
                    "prior": None,
                    "attempts": 0,
                    "retry_at": None,
                    "at": self._clock(),
                }
            )
        replaces = None
        if prior is not None and prior.status in APPLIED and prior.exam_date == today:
            # A corrected copy of a file imported today: compared with what it replaces.
            replaces = self._dated.received_copy(prior.sha256)
            if replaces is None:
                logger.warning("Corrected uploads file: earlier copy not kept; additions only")
        working = current.model_copy(
            update={
                "status": UploadStatus.PROCESSING,
                "sha256": digest,
                "exam_date": today,
                "detail": "",
                "at": self._clock(),
            }
        )
        save_now(key, working)  # write-ahead: a restart knows this was for TODAY
        try:
            result = self._dated.import_file(today, display_name(name), data, replaces=replaces)
        except (OSError, PublicationBusyError) as exc:
            logger.warning("Uploads file %s: temporary problem: %s", key[:8], describe_failure(exc))
            return self._retry(working, type(exc).__name__)
        self._pending.pop(key, None)
        outcome = result.outcome
        if outcome is AutoOutcome.PUBLISHED and result.version_id is not None:
            loaded, verified = self._confirm(result.version_id, data)
            status = UploadStatus.PUBLISHED if verified else UploadStatus.UNCONFIRMED
            logger.info(
                "Uploads file %s published as %s (loaded: %s, verified: %s)",
                key[:8],
                result.version_id,
                loaded,
                verified,
            )
            return self._final(
                working,
                status,
                result.detail,
                version_id=result.version_id,
                draft_id=result.draft_id,
                kiosk_loaded=loaded,
                kiosk_verified=verified,
            )
        resumed = current.status in (UploadStatus.PROCESSING, UploadStatus.RETRYING)
        head = self._service.read_dated_head(today) if resumed else None
        if outcome is AutoOutcome.NO_NEW_RECORDS and head is not None:
            # An import interrupted (crash, restart) AFTER it published: confirm it, do not
            # call it "already imported" by someone else.
            loaded, verified = self._confirm(head.version_id, data)
            return self._final(
                working,
                UploadStatus.PUBLISHED if verified else UploadStatus.UNCONFIRMED,
                "recovered",
                version_id=head.version_id,
                kiosk_loaded=loaded,
                kiosk_verified=verified,
            )
        status = {
            AutoOutcome.NO_NEW_RECORDS: UploadStatus.NO_NEW_RECORDS,
            AutoOutcome.CONFLICT: UploadStatus.CONFLICT,
            AutoOutcome.REJECTED: UploadStatus.REJECTED,
        }.get(outcome, UploadStatus.FAILED)
        logger.info("Uploads file %s: %s (%s)", key[:8], status.value, result.detail)
        return self._final(
            working, status, result.detail or outcome.value, draft_id=result.draft_id
        )

    def _same_records(self, prior: PriorImport, digest: str, data: bytes, today: date) -> bool:
        """Is this copy the content already imported? Identical bytes always are. A copy of
        an EARLIER day's workbook that was only opened and saved again (no record changed)
        is too: it must never be imported into today by accident."""
        if prior.sha256 == digest:
            return True
        if prior.status not in APPLIED or prior.exam_date is None or prior.exam_date >= today:
            return False
        earlier = self._dated.received_copy(prior.sha256)
        if earlier is None:
            return False
        try:
            return _records(read_combinable_rows(earlier)) == _records(read_combinable_rows(data))
        except ScheduleRejectedError:
            return False

    def _confirm(self, version_id: str, data: bytes) -> tuple[bool, bool]:
        if self._verifier is None:
            return False, False  # no kiosk in this process: cannot claim it is served
        try:
            return self._verifier(version_id, read_combinable_rows(data))
        except Exception as exc:  # noqa: BLE001 - reported as "not confirmed", never raised
            logger.warning("Kiosk confirmation failed: %s", type(exc).__name__)
            return False, False

    def _reconfirm(self, entry: UploadEntry, today: date) -> UploadEntry:
        """A publication the kiosk had not confirmed: check again (bounded, every 30 s)."""
        if (
            self._verifier is None
            or entry.exam_date != today
            or entry.version_id is None
            or entry.sha256 is None
            or (self._clock() - entry.at).total_seconds() < RECONFIRM_SECONDS
        ):
            return entry
        data = self._dated.received_copy(entry.sha256)
        if data is None:
            return entry
        loaded, verified = self._confirm(entry.version_id, data)
        status = UploadStatus.PUBLISHED if verified else UploadStatus.UNCONFIRMED
        return entry.model_copy(
            update={
                "status": status,
                "kiosk_loaded": loaded,
                "kiosk_verified": verified,
                "at": self._clock(),
            }
        )

    def _from_earlier_day(self, name: str, entry: UploadEntry) -> UploadEntry:
        """Seen, but not finished, before its day ended (e.g. the computer was off). Never
        imported into the next day automatically. An import interrupted after publishing
        is recognised as done."""
        if (
            entry.status in (UploadStatus.PROCESSING, UploadStatus.RETRYING)
            and entry.exam_date is not None
            and entry.sha256 is not None
        ):
            try:
                data = read_schedule_bytes(self._paths.uploads / name)
                if sha256_bytes(data) == entry.sha256 and self._dated.already_applied(
                    entry.exam_date, data
                ):
                    return self._final(entry, UploadStatus.PUBLISHED, "recovered")
            except (OSError, PublishingError, ScheduleRejectedError) as exc:
                logger.warning("Interrupted import could not be checked (%s)", type(exc).__name__)
        return self._final(entry, UploadStatus.FAILED, "not_imported_before_day_ended")

    # ------------------------------------------------------------------ outcomes
    def _final(
        self, entry: UploadEntry, status: UploadStatus, detail: str, **fields: object
    ) -> UploadEntry:
        keep_prior = status not in APPLIED  # a rejected correction still compares with it
        return entry.model_copy(
            update={
                "status": status,
                "detail": detail[:80],
                "attempts": 0,
                "retry_at": None,
                "prior": entry.prior if keep_prior else None,
                "at": self._clock(),
                **fields,
            }
        )

    def _retry(self, entry: UploadEntry, code: str) -> UploadEntry:
        attempts = entry.attempts + 1
        if attempts >= MAX_ATTEMPTS:
            logger.error("Uploads file gave up after %d attempts (%s)", attempts, code)
            return self._final(entry, UploadStatus.FAILED, f"gave_up:{code}")
        delay = RETRY_DELAYS[min(attempts - 1, len(RETRY_DELAYS) - 1)]
        return entry.model_copy(
            update={
                "status": UploadStatus.RETRYING,
                "detail": code[:80],
                "attempts": attempts,
                "retry_at": self._clock() + timedelta(seconds=delay),
                "at": self._clock(),
            }
        )

    def _waiting(self, key: str, entry: UploadEntry) -> UploadEntry:
        since = self._locked_since.setdefault(key, self._monotonic())
        long = self._monotonic() - since >= LOCKED_ATTENTION_SECONDS
        detail = "file_in_use_long" if long else "file_in_use"
        if entry.status == UploadStatus.WAITING and entry.detail == detail:
            return entry
        return entry.model_copy(
            update={"status": UploadStatus.WAITING, "detail": detail, "at": self._clock()}
        )

    def _not_a_file(self, name: str, previous: UploadEntry | None, today: date) -> UploadEntry:
        if previous is not None and previous.detail == "not_a_regular_file":
            return previous
        return self._final(
            self._new(name, 0, 0, previous, today), UploadStatus.REJECTED, "not_a_regular_file"
        )

    # ------------------------------------------------------------------ staff status file
    def write_status_text(self, ledger: dict[str, UploadEntry], today: date) -> None:
        """data/uploads/IMPORT-STATUS.txt: what happened to each workbook, in plain words.
        Rewritten only when something changed. No student data."""
        present = sorted(
            (e for e in ledger.values() if not e.missing), key=lambda e: e.at, reverse=True
        )
        lines = [
            f"Today's exam date (this computer's clock): {today:%A, %B} {today.day}, {today.year}",
            "",
        ]
        if not present:
            lines.append("No workbooks in this folder yet.")
        for entry in present[:50]:
            lines += [entry.file, f"    {describe(entry, today)}", ""]
        removed = sum(1 for e in ledger.values() if e.missing)
        if removed:
            lines.append(
                f"{removed} workbook(s) removed from this folder earlier. Removing a workbook "
                "does NOT remove its students from the schedule."
            )
        body = "\n".join(lines).rstrip() + "\n"
        if body == self._last_status_body:
            return
        stamp = datetime.now().astimezone()
        text = (
            "EXAM SCHEDULE IMPORT STATUS  (written by the Student Dashboard - do not edit)\n"
            f"Last change: {stamp:%Y-%m-%d %H:%M}\n\n"
            "Copy Excel workbooks (.xlsx) into this folder. Each new workbook is checked and\n"
            "added to TODAY's schedule within a few seconds. Students can then search for it.\n"
            "Corrections to records already published: see 'Correcting a schedule' in\n"
            "docs/staff-guide.md (a manager uses the Staff Portal).\n\n" + body
        )
        try:
            atomic_write_bytes(self._paths.uploads_status_text, text.encode("utf-8"))
        except OSError as exc:  # e.g. open in a program that locks it: next change retries
            logger.warning("Status file not written: %s", describe_failure(exc))
            return
        self._last_status_body = body

    # ------------------------------------------------------------------ background loop
    def run_forever(self, interval: float, stop: threading.Event | None = None) -> None:
        """Scan every `interval` seconds until `stop` is set. Never raises."""
        stop = stop or threading.Event()
        logger.info("Watching the uploads folder every %.1f s (imported for today)", interval)
        while not stop.is_set():
            try:
                self.scan_once()
                self.last_scan_error = None
            except Exception as exc:  # noqa: BLE001 - keep watching whatever happens
                logger.error("Uploads folder scan failed: %s", describe_failure(exc))
                self.last_scan_error = type(exc).__name__
            self.last_scan_at = self._clock()
            stop.wait(interval)


_CONFLICT_WORDS = {
    "changed_record": "changes an exam already published",
    "overlapping_exam": "overlaps another exam of the same student",
    "removed_record": "leaves out an exam this file published earlier",
    "conflicting_records": "lists the same course twice with different details",
    "overlapping_exams": "gives a student two overlapping exams",
}
_REJECT_WORDS = {
    "not_xlsx": "it is not an Excel .xlsx workbook",
    "empty": "the file is empty",
    "file_too_large": "the file is larger than 10 MB",
    "header_not_found": "the expected column headings were not found",
    "corrupt_workbook": "the workbook could not be read (damaged, or not fully copied)",
    "no_matchable_rows": "no row has a valid student number",
    "not_a_regular_file": "it is a shortcut or link, not a normal file",
}


def _counts(detail: str, words: dict[str, str]) -> str:
    """'in_file:changed_record:2' -> '2 record(s): changes an exam ...' (codes only)."""
    body = detail.removeprefix("in_file:")
    parts = []
    for part in body.split(","):
        code, _, count = part.partition(":")
        if code in words:
            parts.append(f"{count or 1} record(s): {words[code]}")
    return "; ".join(parts) or detail


def _added(detail: str) -> str:
    counts = dict(part.partition(":")[::2] for part in detail.split(",") if ":" in part)
    return (
        f"{counts.get('added', '0')} record(s) added, "
        f"{counts.get('duplicates', '0')} already in the schedule"
    )


def describe(entry: UploadEntry, today: date) -> str:  # noqa: C901, PLR0911 - one sentence per state
    """One plain-English sentence for staff (codes and counts only, no student data)."""
    day = entry.exam_date.isoformat() if entry.exam_date else today.isoformat()
    detail = entry.detail
    match entry.status:
        case UploadStatus.DETECTED:
            return "Found. Waiting a few seconds for the copy to finish..."
        case UploadStatus.WAITING if detail == "file_in_use_long":
            return (
                "ACTION NEEDED: this file has been open in another program (for example "
                "Excel) for over 2 minutes. Close it; it is then imported automatically."
            )
        case UploadStatus.WAITING:
            return "Waiting: the file is still being copied or is open in another program."
        case UploadStatus.PROCESSING:
            return f"Checking and importing for {day}..."
        case UploadStatus.RETRYING:
            return (
                "A temporary file-access problem (Windows was busy with the file). Trying "
                f"again automatically (attempt {entry.attempts + 1} of {MAX_ATTEMPTS})."
            )
        case UploadStatus.PUBLISHED if detail == "recovered":
            return f"OK - imported for {day} (finished after an interruption, e.g. a restart)."
        case UploadStatus.PUBLISHED:
            return (
                f"OK - imported for {day} and live on the Student Dashboard; a test search "
                f"found every student in this file. ({_added(detail)})"
            )
        case UploadStatus.UNCONFIRMED:
            return (
                f"Published for {day}, but the Student Dashboard has not confirmed it yet (it "
                "keeps checking). If this lasts more than a few minutes, run Check-Status.cmd."
            )
        case UploadStatus.NO_NEW_RECORDS:
            return (
                f"Already imported: every record in this file is already in the schedule for "
                f"{day}. Nothing changed."
            )
        case UploadStatus.CONFLICT:
            return (
                f"REJECTED - {_counts(detail, _CONFLICT_WORDS)}. Nothing was changed: the "
                "schedule students see is the same as before. A manager must make corrections "
                "(docs/staff-guide.md, 'Correcting a schedule')."
            )
        case UploadStatus.REJECTED:
            reason = _REJECT_WORDS.get(detail, f"it is not a usable schedule ({detail})")
            return (
                f"REJECTED - {reason}. Nothing was changed. Fix the workbook and save it again "
                "(or copy it in again)."
            )
        case UploadStatus.FAILED if detail == "ledger_lost_old_file":
            return (
                "NOT IMPORTED - the import record was lost, and this file was last changed on "
                "an earlier day, so it may be an earlier day's workbook. If it is for TODAY, "
                "save it again (or copy it in under a new name); otherwise remove it."
            )
        case UploadStatus.FAILED if detail == "not_imported_before_day_ended":
            return (
                "NOT IMPORTED - this file was added on an earlier day and could not be imported "
                "that day. It is not moved to today by itself: to import it for today, save it "
                "again or copy it in under a new name."
            )
        case UploadStatus.FAILED if detail.startswith("gave_up:"):
            return (
                f"FAILED after {MAX_ATTEMPTS} attempts: Windows kept the files busy. Nothing "
                "was changed. Run Check-Status.cmd (or ask IT), then save the workbook again "
                "to retry."
            )
        case _:
            return (
                f"FAILED ({detail}). Nothing was changed. Save the workbook again to retry; if "
                "it happens again, ask IT to look at logs\\kiosk.log."
            )
