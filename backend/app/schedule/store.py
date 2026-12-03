"""Holds the ONE schedule the kiosk answers from, and swaps it safely.

Pattern: "build aside, then swap a single reference".

    load(new_file)
      ├─ parse completely into a brand-new immutable ActiveSchedule   (slow, may fail)
      │     failure -> raise; self._active is untouched (last known good keeps serving)
      └─ self._active = new_schedule                                    (one assignment)

Readers do `active = self._active` once and use that snapshot for the whole request.
Assigning an attribute is atomic in CPython, so a reader sees either the complete old
schedule or the complete new one, never a half-loaded mix, without any lock on the
read path. The lock only stops two loads from racing each other.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from app.schedule.models import (
    ActiveSchedule,
    NoActiveScheduleError,
    ParsedSchedule,
    RejectReason,
    ScheduleRejectedError,
    ScheduleSummary,
    StudentRecord,
)
from app.schedule.normalize import normalize_student_number
from app.schedule.parser import parse_schedule_bytes, read_schedule_bytes

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LoadFailure:
    """Staff-facing record of the most recent rejected file (no cell values)."""

    source_name: str
    reason: RejectReason
    detail: str
    failed_at: datetime


def summarize(parsed: ParsedSchedule) -> ScheduleSummary:
    return ScheduleSummary(
        sheet_name=parsed.sheet_name,
        data_rows=parsed.data_rows,
        unmatched_rows=parsed.unmatched_rows,
        incomplete_rows=parsed.incomplete_rows,
        students=parsed.student_count,
        assignments=parsed.assignment_count,
        students_needing_staff=sum(1 for r in parsed.index.values() if r.needs_staff),
        issue_counts=dict(Counter(issue.code.value for issue in parsed.issues)),
    )


class ScheduleStore:
    def __init__(self) -> None:
        self._active: ActiveSchedule | None = None
        self._last_failure: LoadFailure | None = None
        self._load_lock = threading.Lock()

    @property
    def active(self) -> ActiveSchedule | None:
        return self._active

    @property
    def last_failure(self) -> LoadFailure | None:
        return self._last_failure

    def load(
        self,
        path: Path,
        *,
        exam_date: date | None = None,
        now: datetime | None = None,
        expected_sha256: str | None = None,
        source_name: str | None = None,
    ) -> ActiveSchedule:
        """Validate ``path`` and, only if it is fully valid, make it the active schedule.

        Raises ScheduleRejectedError on any problem; the previous schedule stays active.
        ``exam_date`` is optional staff metadata and is never used to filter records.
        ``expected_sha256`` (Phase 6): the fingerprint recorded at publication. The file's
        bytes are checked against it BEFORE parsing, so a modified file never goes live.
        ``source_name``: label shown to staff (defaults to the file name).
        """
        label = source_name or path.name
        with self._load_lock:
            timestamp = now or datetime.now(UTC)
            try:
                data = read_schedule_bytes(path)
                digest = hashlib.sha256(data).hexdigest()
                if expected_sha256 is not None and digest != expected_sha256:
                    raise ScheduleRejectedError(
                        RejectReason.INTEGRITY_MISMATCH,
                        "file does not match the fingerprint recorded when it was published",
                    )
                parsed = parse_schedule_bytes(data)
            except ScheduleRejectedError as exc:
                self._last_failure = LoadFailure(label, exc.reason, exc.detail, timestamp)
                logger.warning(
                    "Rejected schedule %s (%s); keeping %s",
                    label,
                    exc.reason.value,
                    self._active.source_name if self._active else "no active schedule",
                )
                raise

            new_schedule = ActiveSchedule(
                index=parsed.index,
                source_name=label,
                sha256=digest,
                loaded_at=timestamp,
                exam_date=exam_date,
                summary=summarize(parsed),
            )
            self._active = new_schedule  # the atomic swap
            self._last_failure = None
            logger.info(
                "Active schedule is now %s (sha256 %s..., %d students)",
                new_schedule.source_name,
                new_schedule.sha256[:12],
                new_schedule.summary.students,
            )
            return new_schedule

    def unload(self, reason: str) -> None:
        """Stop serving (one assignment, like a load). Lookups then answer "not available,
        see staff". Used when a dated schedule's exam day has passed."""
        with self._load_lock:
            if self._active is not None:
                logger.info("Schedule %s withdrawn (%s)", self._active.source_name, reason)
            self._active = None

    def lookup(self, student_number: object) -> StudentRecord | None:
        """O(1) lookup. None if the input is not a valid student number or has no exams."""
        active = self._active  # one snapshot for the whole lookup
        if active is None:
            raise NoActiveScheduleError("no schedule has been loaded")
        canonical = normalize_student_number(student_number)
        if canonical is None:
            return None
        return active.index.get(canonical)
