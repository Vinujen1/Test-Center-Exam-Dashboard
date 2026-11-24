"""Data shapes produced by the schedule parser.

Design rule: these types contain ONLY fields a student may see (requirements §4),
plus the room reference needed for navigation. Names, seats, accommodations,
faculty and comments have no field here, so they cannot leak by accident: there
is nowhere to put them.

Completeness rule (2026-11-23): a row with a valid student number is ALWAYS kept.
Every other field is optional (None = "Not provided" on the kiosk), because a
partial answer plus "see staff" is more useful to a student than "not found".

Everything is frozen (immutable). Once built, a schedule can be shared between
request threads without locks, because nobody can modify it.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time
from enum import StrEnum

# Agreed kiosk wording for absent data (requirements §4). Defined once here so the
# API (Phase 3) and UI (Phase 4) cannot drift apart.
NOT_PROVIDED_TEXT = "Not provided"
SEE_STAFF_TEXT = "Please see Test Centre staff for assistance."
NOT_FOUND_TEXT = "No exam information found. Please see Test Centre staff for assistance."


@dataclass(frozen=True, slots=True)
class ExamLocation:
    """Where the exam is, as the spreadsheet describes it. NOT yet a map position.

    ``area``  the "Test Room" cell exactly as staff wrote it, e.g. "SAS", "SHA 356".
    ``room``  a room reference taken from "Seat Number" ONLY when that cell names a
              room (e.g. "Room 345"); otherwise None. Seats are never kept.

    Mapping either value to a physical place on the floor plan is Phase 5's job and
    uses only on-site-verified entries. Phase 2 never guesses.
    """

    area: str
    room: str | None = None

    @property
    def label(self) -> str:
        return f"{self.area} - {self.room}" if self.room else self.area


@dataclass(frozen=True, slots=True)
class ExamAssignment:
    """One exam for one student. Any field may be None when the sheet left it blank."""

    course_code: str | None  # e.g. "MATH 1020U"
    course_title: str | None  # e.g. "Calculus II"
    start: time | None
    end: time | None
    location: ExamLocation | None  # None -> kiosk shows SEE_STAFF_TEXT


@dataclass(frozen=True, slots=True)
class StudentRecord:
    """Everything the kiosk may show for one student number."""

    assignments: tuple[ExamAssignment, ...]  # distinct entries, sorted by start time
    # True when the sheet contradicts itself for this student (conflicting or
    # overlapping entries, end time before start). The kiosk then shows what it has
    # AND refers the student to staff, instead of guessing which entry is right.
    needs_staff: bool = False


class IssueCategory(StrEnum):
    UNMATCHABLE = "unmatchable"  # row EXCLUDED: no valid student number to look it up by
    INCOMPLETE = "incomplete"  # row KEPT: a field is blank/unreadable -> "Not provided"
    REVIEW = "review"  # row KEPT: duplicate or contradictory data for staff to check


class IssueCode(StrEnum):
    # UNMATCHABLE
    MISSING_STUDENT_NUMBER = "missing_student_number"
    INVALID_STUDENT_NUMBER = "invalid_student_number"
    # INCOMPLETE
    MISSING_START_TIME = "missing_start_time"
    INVALID_START_TIME = "invalid_start_time"
    MISSING_END_TIME = "missing_end_time"
    INVALID_END_TIME = "invalid_end_time"
    MISSING_COURSE = "missing_course"
    MISSING_COURSE_TITLE = "missing_course_title"
    MISSING_TEST_ROOM = "missing_test_room"
    # REVIEW
    END_NOT_AFTER_START = "end_not_after_start"
    DUPLICATE_ROW = "duplicate_row"
    CONFLICTING_RECORDS = "conflicting_records"
    OVERLAPPING_EXAMS = "overlapping_exams"


ISSUE_CATEGORY: Mapping[IssueCode, IssueCategory] = {
    IssueCode.MISSING_STUDENT_NUMBER: IssueCategory.UNMATCHABLE,
    IssueCode.INVALID_STUDENT_NUMBER: IssueCategory.UNMATCHABLE,
    IssueCode.MISSING_START_TIME: IssueCategory.INCOMPLETE,
    IssueCode.INVALID_START_TIME: IssueCategory.INCOMPLETE,
    IssueCode.MISSING_END_TIME: IssueCategory.INCOMPLETE,
    IssueCode.INVALID_END_TIME: IssueCategory.INCOMPLETE,
    IssueCode.MISSING_COURSE: IssueCategory.INCOMPLETE,
    IssueCode.MISSING_COURSE_TITLE: IssueCategory.INCOMPLETE,
    IssueCode.MISSING_TEST_ROOM: IssueCategory.INCOMPLETE,
    IssueCode.END_NOT_AFTER_START: IssueCategory.REVIEW,
    IssueCode.DUPLICATE_ROW: IssueCategory.REVIEW,
    IssueCode.CONFLICTING_RECORDS: IssueCategory.REVIEW,
    IssueCode.OVERLAPPING_EXAMS: IssueCategory.REVIEW,
}


@dataclass(frozen=True, slots=True)
class RowIssue:
    """A problem in one spreadsheet row.

    PRIVACY: carries the row number, a code, and a column NAME, never a cell value,
    so issues can be shown to staff or logged without exposing student data.
    """

    row: int  # 1-based Excel row number, as staff see it
    code: IssueCode
    column: str | None = None

    @property
    def category(self) -> IssueCategory:
        return ISSUE_CATEGORY[self.code]

    @property
    def excluded(self) -> bool:
        """True only for rows that could not be indexed (no usable student number)."""
        return self.category is IssueCategory.UNMATCHABLE


@dataclass(frozen=True, slots=True)
class ParsedSchedule:
    index: Mapping[str, StudentRecord]  # read-only mapping: student number -> record
    issues: tuple[RowIssue, ...]
    sheet_name: str
    data_rows: int  # non-blank rows below the header
    unmatched_rows: int  # excluded: missing/invalid student number
    incomplete_rows: int  # kept, but at least one field is "Not provided"

    @property
    def student_count(self) -> int:
        return len(self.index)

    @property
    def assignment_count(self) -> int:
        return sum(len(record.assignments) for record in self.index.values())

    def issues_in(self, category: IssueCategory) -> tuple[RowIssue, ...]:
        return tuple(issue for issue in self.issues if issue.category is category)


@dataclass(frozen=True, slots=True)
class ScheduleSummary:
    """Counts only. Safe to display on a staff screen or write to a log."""

    sheet_name: str
    data_rows: int
    unmatched_rows: int
    incomplete_rows: int
    students: int
    assignments: int
    students_needing_staff: int
    issue_counts: Mapping[str, int]


@dataclass(frozen=True, slots=True)
class ActiveSchedule:
    """The schedule the kiosk is currently answering from, plus staff-facing metadata."""

    index: Mapping[str, StudentRecord]
    source_name: str  # file name only, never a full path
    sha256: str  # fingerprint: proves exactly which file is live
    loaded_at: datetime  # timezone-aware UTC
    exam_date: date | None  # optional, entered by staff; informational only
    summary: ScheduleSummary


class RejectReason(StrEnum):
    """Whole-file rejections: structural, unreadable, or unsafe files only.

    There is deliberately NO "too many incomplete rows" reason (2026-11-23):
    incomplete records are kept and reported, never a reason to refuse a schedule.
    """

    FILE_NOT_FOUND = "file_not_found"
    NOT_XLSX = "not_xlsx"
    FILE_TOO_LARGE = "file_too_large"
    UNSAFE_ARCHIVE = "unsafe_archive"
    MACROS_PRESENT = "macros_present"
    CORRUPT_WORKBOOK = "corrupt_workbook"
    HEADER_NOT_FOUND = "header_not_found"
    DUPLICATE_HEADER = "duplicate_header"
    TOO_MANY_ROWS = "too_many_rows"
    NO_MATCHABLE_ROWS = "no_matchable_rows"
    INTEGRITY_MISMATCH = "integrity_mismatch"  # Phase 6: bytes differ from the published hash


class ScheduleRejectedError(Exception):
    """The whole file is unusable. The previously active schedule stays in place."""

    def __init__(self, reason: RejectReason, detail: str) -> None:
        # ``detail`` must never contain cell values; only counts and column names.
        super().__init__(f"{reason.value}: {detail}")
        self.reason = reason
        self.detail = detail


class NoActiveScheduleError(Exception):
    """A lookup was attempted before any schedule was loaded."""
