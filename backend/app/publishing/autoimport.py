"""Automatic import of DATED workbooks (opt-in: KIOSK_AUTO_IMPORT_DATED_FOLDERS=true).

    data/incoming/2026-12-10/day1.xlsx      the folder name is the exam date
        -> validate the workbook ALONE (same parser as every upload)
        -> combine with that day's current schedule (rules below)
        -> write the combined day schedule as a new workbook (the export's own layout)
        -> the SAME pipeline as an upload: stage -> validate -> publish (new immutable
           version, atomic active.json swap, audited, can be rolled back)
        -> live at once if the date is TODAY; stored for later if it is in the future

Combining rules (per student; checked against the day's schedule AND earlier rows of the
same file). A record = course + start + end + room, exactly as the kiosk would show it:
    identical record already present             -> duplicate, skipped (re-import is safe)
    same course, different time or room          -> CONFLICT ("changed_record")
    different course, overlapping times          -> CONFLICT ("overlapping_exam")
    otherwise                                    -> added
ANY conflict rejects the WHOLE file: nothing goes live and the day's schedule is unchanged.
An existing record is never overwritten or removed by this workflow; corrections go
through the Admin-approved upload workflow (or a rollback).

Dates: a folder for a past date is refused. Only the local date's schedule is ever
activated here; a future day's schedule is activated by `roll_over()` once that day
begins (the kiosk itself also refuses to serve a dated schedule on any other day).

Authority: the trusted folder itself (Windows permissions on data/incoming), like the
local CLI operator. Nothing here prints or logs student data: counts and codes only.
"""

from __future__ import annotations

import io
import logging
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from openpyxl import Workbook

from app.publishing.auth import Actor
from app.publishing.errors import IntegrityError, StateError
from app.publishing.fsutil import sha256_bytes
from app.publishing.models import DraftState
from app.publishing.service import PublishingService
from app.schedule.models import IssueCode, ScheduleRejectedError
from app.schedule.parser import (
    COMBINED_COLUMNS,
    SEAT_COLUMN,
    CombinableRow,
    parse_schedule_bytes,
    read_combinable_rows,
)

logger = logging.getLogger(__name__)

AUTO_IMPORT_ACTOR = Actor(
    kind="folder-auto-import", name="incoming-folder-dated", filesystem_authorised=True
)
_CONFLICT_CODES = frozenset({IssueCode.CONFLICTING_RECORDS, IssueCode.OVERLAPPING_EXAMS})


class AutoOutcome(StrEnum):
    PUBLISHED = "published"  # live now (today's date)
    SCHEDULED = "scheduled"  # stored for a future date
    NO_NEW_RECORDS = "no_new_records"  # every record was already in the day's schedule
    CONFLICT = "conflict"  # whole file rejected; nothing changed
    REJECTED = "rejected"  # the workbook itself is not usable; nothing changed
    PAST_DATE = "past_date"  # folder date already over; nothing changed


@dataclass(frozen=True)
class AutoResult:
    outcome: AutoOutcome
    detail: str = ""  # codes and counts only, e.g. "changed_record:2"
    draft_id: str | None = None
    version_id: str | None = None


@dataclass(frozen=True)
class Combination:
    rows: tuple[CombinableRow, ...]  # the day's schedule after adding the new rows
    added: int
    duplicates: int
    conflicts: Counter[str]


def _overlaps(a: CombinableRow, b: CombinableRow) -> bool:
    x, y = a.assignment, b.assignment
    if x.start is None or x.end is None or y.start is None or y.end is None:
        return False  # unknown times cannot be proven to overlap (same rule as the parser)
    return x.start < y.end and y.start < x.end


def combine(base: Sequence[CombinableRow], new: Sequence[CombinableRow]) -> Combination:
    """Apply the combining rules in the module docstring. Pure function."""
    by_student: dict[str, list[CombinableRow]] = defaultdict(list)
    for row in base:
        by_student[row.student_number].append(row)
    added: list[CombinableRow] = []
    duplicates = 0
    conflicts: Counter[str] = Counter()
    for row in new:
        existing = by_student[row.student_number]
        if any(e.assignment == row.assignment for e in existing):
            duplicates += 1
            continue
        code = row.assignment.course_code
        if code is not None and any(e.assignment.course_code == code for e in existing):
            conflicts["changed_record"] += 1
            continue
        if any(_overlaps(e, row) for e in existing):
            conflicts["overlapping_exam"] += 1
            continue
        existing.append(row)
        added.append(row)
    return Combination(
        rows=(*base, *added), added=len(added), duplicates=duplicates, conflicts=conflicts
    )


def build_workbook(rows: Sequence[CombinableRow]) -> bytes:
    """The combined day schedule in the Test Centre export's own layout: blank row 1,
    headers on row 2, records from row 3. Re-read with the same parser as any upload."""
    has_seat = any(r.cells[-1] not in (None, "") for r in rows)
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None  # noqa: S101 - a new Workbook always has one sheet
    sheet.title = "Sheet1"
    sheet.append([])  # row 1 blank, as in the export
    sheet.append([*COMBINED_COLUMNS, *([SEAT_COLUMN] if has_seat else [])])
    for row in rows:
        cells = list(row.cells if has_seat else row.cells[:-1])
        sheet.append(cells)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _counts(counter: Counter[str]) -> str:
    return ",".join(f"{code}:{n}" for code, n in sorted(counter.items()))


class DatedImporter:
    def __init__(
        self, service: PublishingService, *, today: Callable[[], date] = date.today
    ) -> None:
        self._service = service
        self._today = today

    def _base_rows(self, exam_date: date) -> tuple[CombinableRow, ...]:
        """The day's current schedule (its newest version), integrity-checked."""
        head = self._service.read_dated_head(exam_date)
        if head is None:
            return ()
        version, path = self._service.version_file(head.version_id)
        data = path.read_bytes()
        if sha256_bytes(data) != head.sha256 or version.sha256 != head.sha256:
            raise IntegrityError("the day's current schedule failed its integrity check")
        return read_combinable_rows(data)

    def import_file(self, exam_date: date, name: str, data: bytes) -> AutoResult:
        today = self._today()
        if exam_date < today:
            return AutoResult(AutoOutcome.PAST_DATE)
        # 1. The workbook on its own, with the existing validation.
        try:
            parsed = parse_schedule_bytes(data)
        except ScheduleRejectedError as exc:
            return AutoResult(AutoOutcome.REJECTED, exc.reason.value)
        internal = Counter(i.code.value for i in parsed.issues if i.code in _CONFLICT_CODES)
        if internal:
            return AutoResult(AutoOutcome.CONFLICT, "in_file:" + _counts(internal))
        # 2. Combine with the day's schedule.
        combined = combine(self._base_rows(exam_date), read_combinable_rows(data))
        if combined.conflicts:
            return AutoResult(AutoOutcome.CONFLICT, _counts(combined.conflicts))
        if combined.added == 0:
            return AutoResult(AutoOutcome.NO_NEW_RECORDS, f"duplicates:{combined.duplicates}")
        # 3. The existing pipeline: stage -> validate -> publish (atomic, audited).
        label = f"{exam_date.isoformat()} combined.xlsx"
        draft = self._service.stage_upload(
            build_workbook(combined.rows), label, AUTO_IMPORT_ACTOR, via="auto"
        )
        if draft.state is not DraftState.VALIDATED:
            code = draft.rejection.reason if draft.rejection else "not_validated"
            return AutoResult(AutoOutcome.REJECTED, code, draft_id=draft.draft_id)
        live = exam_date == today
        version = self._service.publish(
            draft.draft_id,
            AUTO_IMPORT_ACTOR,
            reason=f"Automatic import for {exam_date.isoformat()}",
            # Not a replacement: the day's schedule only grows. The size-drop guard is for
            # an Admin replacing one schedule with another.
            acknowledge_drop=True,
            exam_date=exam_date,
            activate=live,
        )
        logger.info(
            "Dated import for %s: %d record(s) added, %d duplicate(s); %s",
            exam_date.isoformat(),
            combined.added,
            combined.duplicates,
            "live" if live else "scheduled",
        )
        return AutoResult(
            AutoOutcome.PUBLISHED if live else AutoOutcome.SCHEDULED,
            f"added:{combined.added},duplicates:{combined.duplicates}",
            draft_id=draft.draft_id,
            version_id=version.version_id,
        )

    def roll_over(self) -> str | None:
        """When a new exam day has begun, make that day's stored schedule live.

        Activates today's schedule unless something chosen for TODAY is already live:
        today's dated schedule (including an Admin's rollback to one of its versions), or
        an Admin publish/rollback made today. Returns the activated version id, if any.
        """
        today = self._today()
        head = self._service.read_dated_head(today)
        if head is None:
            return None
        pointer = self._service.read_active_pointer()
        if pointer is not None:
            if pointer.exam_date == today:
                return None
            if pointer.exam_date is None and pointer.activated_at.astimezone().date() == today:
                return None  # an Admin acted today: their choice stands
        try:
            self._service.activate_scheduled(
                head.version_id, AUTO_IMPORT_ACTOR, f"Exam day {today.isoformat()} began"
            )
        except StateError:
            return None
        logger.info("Exam day %s began: %s is now live", today.isoformat(), head.version_id)
        return head.version_id
