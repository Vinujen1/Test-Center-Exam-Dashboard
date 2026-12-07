"""How the RUNNING kiosk notices a newly published (or rolled-back) schedule.

There are deliberately no admin HTTP endpoints. Instead the kiosk polls one small
file, active.json, every few seconds (KIOSK_PUBLISH_POLL_SECONDS, default 5):

    active.json names version X
      X already loaded?           -> nothing to do
      otherwise                   -> read versions/X/schedule.xlsx, check its SHA-256
                                     against active.json, parse, ScheduleStore swap
      anything wrong              -> log it, KEEP the current schedule, and do not retry
                                     X until active.json names a different version

So publishing never requires a restart, and a bad or tampered file can never replace a
good schedule.

Dated schedules (automatic import from data/incoming/YYYY-MM-DD/) carry an exam date. The
kiosk decides BY ITSELF, every poll, which schedule is today's (`todays_choice`, the same
rule the staff app uses): at midnight it withdraws yesterday's dated schedule and, if one
was stored for the new day (publish/dated/YYYY-MM-DD.json), serves that one at once,
whether or not the staff app is running to record the change in active.json. With nothing
stored for the day, lookups answer "not available, see staff".

At startup the same check runs once, which is how the last published (known-good)
schedule survives restarts.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime
from enum import StrEnum

from app.publishing.autoimport import todays_choice
from app.publishing.errors import IntegrityError, PublishingError
from app.publishing.service import PublishingService
from app.schedule.models import NoActiveScheduleError, ScheduleRejectedError
from app.schedule.parser import CombinableRow
from app.schedule.store import ScheduleStore

logger = logging.getLogger(__name__)


class SyncResult(StrEnum):
    NONE = "none"  # nothing has ever been published
    UNCHANGED = "unchanged"
    LOADED = "loaded"
    FAILED = "failed"
    EXPIRED = "expired"  # a dated schedule whose exam day is not today: not served


class PublicationWatcher:
    def __init__(
        self,
        service: PublishingService,
        store: ScheduleStore,
        *,
        interval: float,
        today: Callable[[], date] = date.today,  # LOCAL date of the Test Centre computer
    ) -> None:
        self._service = service
        self._store = store
        self._interval = interval
        self._today = today
        self._loaded: str | None = None
        self._failed: str | None = None
        self.last_result: SyncResult | None = None  # for the status file (diagnostics)
        self.last_checked_at: datetime | None = None
        # The poller AND the uploads importer (confirm_serving) call sync_once.
        self._sync_lock = threading.Lock()

    @property
    def loaded_version(self) -> str | None:
        return self._loaded

    def sync_once(self) -> SyncResult:
        with self._sync_lock:
            try:
                result = self._sync()
            except OSError as exc:
                # Transient (e.g. antivirus or a copy holding the file): keep the current
                # schedule and try again at the next poll. Not remembered as a bad version.
                logger.warning(
                    "Publication check could not read a file (%s); will retry",
                    type(exc).__name__,
                )
                result = SyncResult.FAILED
            self.last_result = result
            self.last_checked_at = datetime.now(UTC)
            return result

    def serves(self, rows: Iterable[CombinableRow]) -> bool:
        """True if a lookup of each row's student returns exactly that exam right now."""
        try:
            for row in rows:
                record = self._store.lookup(row.student_number)
                if record is None or row.assignment not in record.assignments:
                    return False
        except NoActiveScheduleError:
            return False
        return True

    def confirm_serving(
        self,
        version_id: str,
        rows: Iterable[CombinableRow],
        *,
        attempts: int = 10,
        delay: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
    ) -> tuple[bool, bool]:
        """After a publication: make the kiosk load it NOW (no waiting for the next poll)
        and check that its students can really be looked up. Bounded (~5 s by default).

        Returns (loaded, verified). `loaded`: this kiosk serves `version_id` (or a newer
        publication already replaced it); `verified`: every row is answered by a lookup.
        """
        wanted = tuple(rows)
        for attempt in range(max(attempts, 1)):
            self.sync_once()
            if self._loaded == version_id or (self._loaded is not None and self.serves(wanted)):
                break
            if attempt + 1 < attempts:
                sleep(delay)
        else:
            return False, False
        return True, self.serves(wanted)

    def _sync(self) -> SyncResult:
        try:
            pointer = self._service.read_active_pointer()
        except PublishingError:
            logger.error("active.json is unreadable; keeping the current schedule")
            return SyncResult.FAILED
        today = self._today()
        try:
            head = self._service.read_dated_head(today)
        except PublishingError:
            logger.error("Today's stored schedule record is unreadable; ignoring it")
            head = None
        choice = todays_choice(pointer, head, today)
        if choice is None:
            if pointer is None:
                if self._loaded is not None:  # e.g. a stored day we served is over
                    self._store.unload("exam day is over")
                    self._loaded = None
                return SyncResult.NONE
            if self._loaded is not None or self._store.active is not None:
                self._store.unload("exam day is over")
                logger.info("Dated schedule %s is not for today; not served", pointer.version_id)
            self._loaded = None
            return SyncResult.EXPIRED
        if choice.version_id in (self._loaded, self._failed):
            return SyncResult.UNCHANGED

        try:
            version, path = self._service.version_file(choice.version_id)
            if version.sha256 != choice.sha256:
                raise IntegrityError("pointer and version fingerprints differ")
            self._store.load(
                path,
                expected_sha256=choice.sha256,
                source_name=f"{version.version_id} ({version.original_filename})",
            )
        except (PublishingError, ScheduleRejectedError) as exc:
            self._failed = choice.version_id
            logger.error(
                "Could not activate %s (%s); keeping the current schedule",
                choice.version_id,
                type(exc).__name__,
            )
            return SyncResult.FAILED

        self._loaded = choice.version_id
        self._failed = None
        if pointer is None or choice.version_id != pointer.version_id:
            logger.info(
                "Kiosk now serving %s: the schedule stored for %s (exam day began)",
                choice.version_id,
                today.isoformat(),
            )
        else:
            logger.info("Kiosk now serving %s", choice.version_id)
        return SyncResult.LOADED

    async def run_forever(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            try:
                await asyncio.to_thread(self.sync_once)
            except Exception:  # never let the poller die
                logger.exception("Publication check failed unexpectedly")
