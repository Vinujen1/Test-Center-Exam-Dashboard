"""One publish or rollback at a time, across threads AND processes.

A lock FILE created with O_CREAT | O_EXCL: the OS guarantees only one creator succeeds,
even if two CLI windows run at once. It holds the owner's pid and start time.

If a process dies while holding the lock, the file stays behind. A lock older than
``stale_after`` seconds is treated as abandoned (a real publish takes well under a
second) and taken over, with a warning in the log.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from types import TracebackType

from app.publishing.errors import PublicationBusyError

logger = logging.getLogger(__name__)

_THREAD_LOCK = threading.Lock()  # serialises threads of this process first


class PublicationLock:
    def __init__(self, path: Path, *, timeout: float = 10.0, stale_after: float = 600.0) -> None:
        self._path = path
        self._timeout = timeout
        self._stale_after = stale_after
        self._held = False

    def __enter__(self) -> PublicationLock:
        if not _THREAD_LOCK.acquire(timeout=self._timeout):
            raise PublicationBusyError("another publication is in progress")
        try:
            self._acquire_file()
        except BaseException:
            _THREAD_LOCK.release()
            raise
        return self

    def _acquire_file(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                fd = os.open(self._path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if self._is_stale():
                    logger.warning("Removing abandoned publication lock")
                    self._path.unlink(missing_ok=True)
                    continue
                if time.monotonic() >= deadline:
                    raise PublicationBusyError("another publication is in progress") from None
                time.sleep(0.05)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "since": time.time()}, handle)
            self._held = True
            return

    def _is_stale(self) -> bool:
        try:
            age = time.time() - self._path.stat().st_mtime
        except FileNotFoundError:
            return False
        return age > self._stale_after

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        try:
            if self._held:
                self._path.unlink(missing_ok=True)
                self._held = False
        finally:
            _THREAD_LOCK.release()
