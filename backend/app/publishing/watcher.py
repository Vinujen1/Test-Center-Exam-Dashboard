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

Dated schedules (automatic import from data/incoming/YYYY-MM-DD/) carry an exam date in
active.json. The kiosk serves such a schedule ONLY on that local date: from midnight on it
withdraws it by itself (lookups answer "not available, see staff"), even if the staff app
that would activate the next day's schedule is not running.

At startup the same check runs once, which is how the last published (known-good)
schedule survives restarts.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import UTC, date, datetime
from enum import StrEnum

from app.publishing.errors import IntegrityError, PublishingError
from app.publishing.service import PublishingService
from app.schedule.models import ScheduleRejectedError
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

    @property
    def loaded_version(self) -> str | None:
        return self._loaded

    def sync_once(self) -> SyncResult:
        try:
            result = self._sync()
        except OSError as exc:
            # Transient (e.g. antivirus or a copy holding the file): keep the current
            # schedule and try again at the next poll. Not remembered as a bad version.
            logger.warning(
                "Publication check could not read a file (%s); will retry", type(exc).__name__
            )
            result = SyncResult.FAILED
        self.last_result = result
        self.last_checked_at = datetime.now(UTC)
        return result

    def _sync(self) -> SyncResult:
        try:
            pointer = self._service.read_active_pointer()
        except PublishingError:
            logger.error("active.json is unreadable; keeping the current schedule")
            return SyncResult.FAILED
        if pointer is None:
            return SyncResult.NONE
        if pointer.exam_date is not None and pointer.exam_date != self._today():
            if self._loaded is not None or self._store.active is not None:
                self._store.unload("exam day is over")
                logger.info("Dated schedule %s is not for today; not served", pointer.version_id)
            self._loaded = None
            return SyncResult.EXPIRED
        if pointer.version_id in (self._loaded, self._failed):
            return SyncResult.UNCHANGED

        try:
            version, path = self._service.version_file(pointer.version_id)
            if version.sha256 != pointer.sha256:
                raise IntegrityError("pointer and version fingerprints differ")
            self._store.load(
                path,
                expected_sha256=pointer.sha256,
                source_name=f"{version.version_id} ({version.original_filename})",
            )
        except (PublishingError, ScheduleRejectedError) as exc:
            self._failed = pointer.version_id
            logger.error(
                "Could not activate %s (%s); keeping the current schedule",
                pointer.version_id,
                type(exc).__name__,
            )
            return SyncResult.FAILED

        self._loaded = pointer.version_id
        self._failed = None
        logger.info("Kiosk now serving %s", pointer.version_id)
        return SyncResult.LOADED

    async def run_forever(self) -> None:
        while True:
            await asyncio.sleep(self._interval)
            try:
                await asyncio.to_thread(self.sync_once)
            except Exception:  # never let the poller die
                logger.exception("Publication check failed unexpectedly")
