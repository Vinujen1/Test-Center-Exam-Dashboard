"""Local folder import: workbooks dropped into <data_dir>/incoming/ become DRAFTS.

    staff copy x.xlsx into incoming/ (File Explorer)
        -> FolderImporter notices it (periodic scan, no OS-specific watcher needed)
        -> waits until the file has stopped changing (copy finished)
        -> reads it ONCE, checks it, hashes it
        -> the SAME pipeline as a portal upload: PublishingService.stage_upload()
           (parse -> clean -> validate -> draft)                    via="folder"
        -> records the outcome in publish/import-ledger.json

It NEVER publishes: it acts as a Staff-role actor, and Staff may not publish. Publishing
stays an explicit Admin action in the staff portal (or CLI).

Robustness rules:
  * "~$..." Excel lock files, hidden files and non-.xlsx files are ignored;
  * symbolic links and anything that is not a regular file are refused (and the path is
    re-checked by PublishPaths.resolve_incoming, so ".." can never escape incoming/);
  * a file is processed only after it has had the same size and timestamp for
    `settle_seconds` AND can be opened (Windows locks a file that is still being copied);
  * an unchanged file is never processed twice (ledger: name + size + timestamp), and a
    file whose bytes already exist as a draft is recorded as a duplicate, not re-imported;
  * a CHANGED file (same name, new size or timestamp, e.g. a corrected copy) is processed
    again. The ledger keeps only each file's latest outcome; EVERY outcome is also
    appended to publish/import-history.jsonl, which is never rewritten;
  * every error is caught and recorded: a bad file can never stop the watcher or touch
    the active schedule. An UNEXPECTED error ("error" in the ledger, e.g. a disk or lock
    problem) is retried after ERROR_RETRY_SECONDS; refusals and conflicts are not (the
    file itself must change). Re-processing is safe: identical bytes are a duplicate
    draft, and a dated file's records already in the day's schedule are skipped;
  * an unreadable dated sub-folder is skipped (and logged) without stopping the others.

Runs as its own background process (python -m app.publishing watch), independent of
any editor or terminal, so it can later become a Windows service unchanged.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

from app.publishing.auth import Actor
from app.publishing.autoimport import DatedImporter
from app.publishing.errors import PublishingError, SourceRejectedError
from app.publishing.fsutil import (
    append_json_line,
    atomic_write_model,
    describe_failure,
    read_model,
    sha256_bytes,
    unlink_with_retry,
)
from app.publishing.models import ImportEntry, ImportLedger
from app.publishing.paths import DATED_FOLDER, safe_display_name
from app.publishing.service import PublishingService
from app.schedule import parser as limits
from app.schedule.models import ScheduleRejectedError
from app.schedule.parser import read_schedule_bytes

logger = logging.getLogger(__name__)

# The folder itself is the authority (only authorised Windows accounts can write there);
# the importer may stage and validate, never publish.
FOLDER_IMPORT_ACTOR = Actor(
    kind="folder-import", name="incoming-folder", roles=frozenset({"ExamSchedule.Staff"})
)
MAX_LEDGER_ENTRIES = 500
# The scan lock is refreshed before every file, so a live scan never looks stale; a lock
# left by a process that crashed or was stopped mid-scan is taken over after this long.
LOCK_STALE_SECONDS = 120.0
ERROR_RETRY_SECONDS = 300.0
# Dated-import outcomes whose records are in the day's schedule.
_APPLIED = frozenset({"published", "scheduled", "no_new_records"})


def safe_display_key(key: str) -> str:
    """'2026-12-10/name.xlsx' -> the folder (a date) + the sanitised display name."""
    folder, _, name = key.rpartition("/")
    return f"{folder}/{safe_display_name(name)}" if folder else safe_display_name(name)


def _code(exc: Exception) -> str:
    """'not_xlsx: only .xlsx ...' -> 'not_xlsx' (a short reason code, never file content)."""
    return str(exc).split(":", 1)[0][:40]


class _ImportLock:
    """One importer at a time (e.g. the background watcher and a manual `watch --once`)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._held = False

    def acquire(self) -> bool:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                stale = time.time() - self._path.stat().st_mtime > LOCK_STALE_SECONDS
            except FileNotFoundError:
                stale = True
            if not stale:
                return False
            try:
                unlink_with_retry(self._path)
            except PermissionError:
                return False  # still held open elsewhere: try again next scan
            return self.acquire()
        except PermissionError:
            # Windows: the lock file is briefly open elsewhere (e.g. being scanned).
            logger.info("Import lock busy (import-lock); will try again next scan")
            return False
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"pid": os.getpid(), "since": time.time()}, handle)
        self._held = True
        return True

    def refresh(self) -> None:
        """Mark the lock as still in use (a long scan must not look abandoned)."""
        if self._held:
            try:
                os.utime(self._path)
            except OSError:
                pass

    def release(self) -> None:
        if self._held:
            self._held = False
            try:
                unlink_with_retry(self._path)
            except PermissionError:
                # Never fail a finished scan over its lock: the file goes stale and is
                # taken over after LOCK_STALE_SECONDS.
                logger.warning("Import lock could not be removed (%s)", "import-lock")


class FolderImporter:
    def __init__(
        self,
        service: PublishingService,
        *,
        settle_seconds: float = 3.0,
        monotonic: Callable[[], float] = time.monotonic,
        clock: Callable[[], datetime] | None = None,
        auto_dated: bool = False,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._service = service
        # Opt-in: data/incoming/YYYY-MM-DD/*.xlsx are combined and published automatically.
        # Off: dated folders are not looked at. Files directly in incoming/ always become
        # DRAFTS for an Admin to publish (their exam date is never guessed).
        self._dated = DatedImporter(service, today=today) if auto_dated else None
        self._paths = service.paths
        self._settle = settle_seconds
        self._monotonic = monotonic
        self._clock = clock or (lambda: datetime.now(UTC))
        # name -> (size, mtime_ns, first seen with that size/time): the copy-finished check
        self._pending: dict[str, tuple[int, int, float]] = {}
        self._lock: _ImportLock | None = None
        # For the staff status file (diagnostics): when the folder was last looked at.
        self.last_scan_at: datetime | None = None
        self.last_scan_error: str | None = None

    # ------------------------------------------------------------------ ledger
    def _load_ledger(self) -> ImportLedger:
        try:
            return read_model(self._paths.import_ledger, ImportLedger)
        except FileNotFoundError:
            return ImportLedger()
        except PublishingError:  # damaged: start fresh rather than stop importing
            logger.warning("Import ledger unreadable; starting a new one")
            return ImportLedger()

    def _append_history(self, recorded: list[tuple[str, ImportEntry]]) -> None:
        """Append-only record of every outcome (ids, counts and codes; no student data)."""
        for key, entry in recorded:
            append_json_line(
                self._paths.import_history,
                {"key": safe_display_key(key), **entry.model_dump(mode="json")},
            )

    def _save_ledger(self, entries: dict[str, ImportEntry]) -> None:
        newest = sorted(entries.items(), key=lambda kv: kv[1].at, reverse=True)
        atomic_write_model(
            self._paths.import_ledger, ImportLedger(entries=dict(newest[:MAX_LEDGER_ENTRIES]))
        )

    def _entry(
        self,
        name: str,
        size: int,
        mtime_ns: int,
        status: str,
        *,
        detail: str = "",
        sha256: str | None = None,
        draft_id: str | None = None,
        exam_date: date | None = None,
        version_id: str | None = None,
    ) -> ImportEntry:
        return ImportEntry(
            exam_date=exam_date,
            version_id=version_id,
            file=safe_display_name(name),
            size=size,
            mtime_ns=mtime_ns,
            sha256=sha256,
            status=status,
            detail=detail,
            draft_id=draft_id,
            at=self._clock(),
        )

    # ------------------------------------------------------------------ scanning
    def scan_once(self) -> list[ImportEntry]:
        """Look at incoming/ once. Returns the outcomes recorded in THIS scan."""
        self._paths.ensure()
        lock = _ImportLock(self._paths.import_lock)
        if not lock.acquire():
            return []  # another importer is working; try again next time
        self._lock = lock
        try:
            return self._scan()
        finally:
            self._lock = None
            lock.release()

    def _candidates(self) -> list[tuple[str, os.DirEntry[str], date | None]]:
        """(ledger key, file, exam date). Root files: key = name, no date. Dated files
        (opt-in): key = "YYYY-MM-DD/name", date from the folder name."""
        found: list[tuple[str, os.DirEntry[str], date | None]] = []
        with os.scandir(self._paths.incoming) as listing:
            entries = sorted(listing, key=lambda e: e.name)
        for item in entries:
            if not item.is_dir(follow_symlinks=False):
                found.append((item.name, item, None))
                continue
            if self._dated is None or not DATED_FOLDER.fullmatch(item.name):
                continue  # other sub-folders are never read
            try:
                exam_date = date.fromisoformat(item.name)
            except ValueError:
                continue  # e.g. 2026-13-40: not a date
            try:
                with os.scandir(item.path) as inner:
                    children = sorted(inner, key=lambda e: e.name)
            except OSError as exc:  # deleted or no permission: never stop the other folders
                logger.warning("Cannot read incoming folder %s (%s)", item.name, type(exc).__name__)
                continue
            found += [(f"{item.name}/{child.name}", child, exam_date) for child in children]
        return found

    def _scan(self) -> list[ImportEntry]:
        ledger = dict(self._load_ledger().entries)
        now = self._monotonic()
        recorded: list[tuple[str, ImportEntry]] = []
        seen: set[str] = set()
        for key, item, exam_date in self._candidates():
            name = item.name
            if name.startswith(("~$", ".")) or not name.lower().endswith(".xlsx"):
                continue  # Excel lock file, hidden/temporary file, or not a workbook
            seen.add(key)
            try:
                if item.is_symlink() or not item.is_file(follow_symlinks=False):
                    refused = self._refuse_once(ledger, key, 0, 0, "not_a_regular_file", exam_date)
                    recorded += [(key, refused)] if refused else []
                    continue
                stat = item.stat(follow_symlinks=False)
            except OSError:
                continue  # vanished or unreadable right now: try again next scan
            size, mtime = stat.st_size, stat.st_mtime_ns
            previous = ledger.get(key)
            if previous and (previous.size, previous.mtime_ns) == (size, mtime):
                if not self._retry_due(previous):
                    continue  # this exact file was already handled
            if size > limits.MAX_FILE_BYTES:
                refused = self._refuse_once(ledger, key, size, mtime, "file_too_large", exam_date)
                recorded += [(key, refused)] if refused else []
                continue
            pending = self._pending.get(key)
            if pending is None or pending[:2] != (size, mtime):
                self._pending[key] = (size, mtime, now)  # new or still changing: wait
                continue
            if now - pending[2] < self._settle:
                continue
            if self._lock is not None:
                self._lock.refresh()
            entry = self._process(key, size, mtime, exam_date, previous)
            if entry is None:
                continue  # still locked by the copy; keep waiting
            self._pending.pop(key, None)
            ledger[key] = entry
            recorded.append((key, entry))
        self._pending = {k: v for k, v in self._pending.items() if k in seen}
        if recorded:
            self._append_history(recorded)  # first: history is never lost to a crash
            self._save_ledger(ledger)
        if self._dated is not None:
            try:
                self._dated.roll_over()  # a new exam day began: make its schedule live
            except Exception as exc:  # noqa: BLE001 - never stop the watcher
                logger.error("Exam-day roll-over failed: %s", describe_failure(exc))
        return [entry for _, entry in recorded]

    def _retry_due(self, previous: ImportEntry) -> bool:
        """An unexpected error may have been temporary: try the same file again later."""
        if previous.status != "error":
            return False
        return (self._clock() - previous.at).total_seconds() >= ERROR_RETRY_SECONDS

    def _refuse_once(
        self,
        ledger: dict[str, ImportEntry],
        name: str,
        size: int,
        mtime: int,
        code: str,
        exam_date: date | None = None,
    ) -> ImportEntry | None:
        """Record a refusal once per file version (not on every scan)."""
        previous = ledger.get(name)
        if (
            previous
            and previous.status == "refused"
            and previous.detail == code
            and (previous.size, previous.mtime_ns) == (size, mtime)
        ):
            return None
        entry = self._entry(name, size, mtime, "refused", detail=code, exam_date=exam_date)
        ledger[name] = entry
        logger.warning("Incoming file refused (%s)", code)
        return entry

    def _process(
        self,
        name: str,
        size: int,
        mtime: int,
        exam_date: date | None = None,
        previous: ImportEntry | None = None,
    ) -> ImportEntry | None:
        try:
            path = self._paths.resolve_incoming(name)  # traversal / symlink re-check
            data = read_schedule_bytes(path)  # read ONCE: .xlsx + size limits
        except PermissionError:
            return None  # Windows: the copy is still in progress
        except SourceRejectedError as exc:
            return self._entry(name, size, mtime, "refused", detail=_code(exc), exam_date=exam_date)
        except ScheduleRejectedError as exc:
            return self._entry(
                name, size, mtime, "refused", detail=exc.reason.value, exam_date=exam_date
            )
        except OSError:
            return None
        if len(data) != size:
            return None  # changed while reading: wait for it to settle again
        digest = sha256_bytes(data)
        if exam_date is not None and self._dated is not None:
            return self._process_dated(name, size, mtime, exam_date, data, digest, previous)
        duplicate = self._service.find_draft_by_sha256(digest)
        if duplicate is not None:
            logger.info("Incoming file is a duplicate of draft %s", duplicate.draft_id)
            return self._entry(
                name, size, mtime, "duplicate", sha256=digest, draft_id=duplicate.draft_id
            )
        try:
            draft = self._service.stage_upload(data, name, FOLDER_IMPORT_ACTOR, via="folder")
        except SourceRejectedError as exc:
            return self._entry(name, size, mtime, "refused", sha256=digest, detail=_code(exc))
        except Exception as exc:  # noqa: BLE001 - one bad file must never stop the watcher
            logger.error("Incoming file import failed: %s", describe_failure(exc))
            return self._entry(name, size, mtime, "error", sha256=digest, detail=type(exc).__name__)
        logger.info("Incoming file imported as draft %s (%s)", draft.draft_id, draft.state.value)
        return self._entry(
            name,
            size,
            mtime,
            "draft_created",
            sha256=digest,
            draft_id=draft.draft_id,
            detail=draft.state.value,
        )

    def _process_dated(
        self,
        name: str,
        size: int,
        mtime: int,
        exam_date: date,
        data: bytes,
        digest: str,
        previous: ImportEntry | None = None,
    ) -> ImportEntry:
        assert self._dated is not None  # noqa: S101 - caller checked
        try:
            replaces = None
            if (
                previous is not None
                and previous.sha256 not in (None, digest)
                and previous.status in _APPLIED
            ):
                # The same file was replaced: compare with the version whose records are
                # in the day's schedule (a copy is kept from the time it was imported).
                replaces = self._dated.received_copy(previous.sha256 or "")
                if replaces is None:
                    logger.warning("Replaced file: earlier version not kept; additions only")
            result = self._dated.import_file(exam_date, name, data, replaces=replaces)
        except Exception as exc:  # noqa: BLE001 - one bad file must never stop the watcher
            # Type + failing file operation and path category (never a name or record).
            logger.error("Dated import failed: %s", describe_failure(exc))
            return self._entry(
                name,
                size,
                mtime,
                "error",
                sha256=digest,
                detail=type(exc).__name__,
                exam_date=exam_date,
            )
        return self._entry(
            name,
            size,
            mtime,
            result.outcome.value,
            sha256=digest,
            detail=result.detail,
            draft_id=result.draft_id,
            exam_date=exam_date,
            version_id=result.version_id,
        )

    # ------------------------------------------------------------------ background loop
    def run_forever(self, interval: float, stop: threading.Event | None = None) -> None:
        """Scan every `interval` seconds until `stop` is set. Never raises."""
        stop = stop or threading.Event()
        logger.info(
            "Watching the incoming folder every %.1f s (%s)",
            interval,
            "drafts; dated folders published automatically" if self._dated else "drafts only",
        )
        while not stop.is_set():
            try:
                self.scan_once()
                self.last_scan_error = None
            except Exception as exc:  # noqa: BLE001 - keep watching whatever happens
                logger.error("Incoming folder scan failed: %s", describe_failure(exc))
                self.last_scan_error = type(exc).__name__
            self.last_scan_at = self._clock()
            stop.wait(interval)
