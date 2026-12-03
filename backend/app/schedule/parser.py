"""Read an exam-schedule workbook into an immutable, lookup-ready index.

Pipeline. Stages 1-4 can reject the whole file (structural / unreadable / unsafe);
stages 5-6 never reject for incomplete data, they record issues instead:

    bytes on disk
      │ 1. read_schedule_bytes  extension, size cap, read ONCE into memory
      │ 2. _check_archive       zip structure, zip-bomb ratio, no macros
      │ 3. load_workbook        openpyxl (+ defusedxml) in read-only, values-only mode
      │ 4. _find_header         first 10 rows; normalised names; allow-list of columns
      │ 5. _parse_row           valid student number? keep row; other blanks -> None
      │ 6. _build_index         merge exact duplicates, sort, flag conflicts, freeze
      ▼
    ParsedSchedule  (only permitted fields; issues carry no cell values)

Nothing here touches global state, so a failed parse cannot damage the schedule
the kiosk is currently serving. Swapping schedules is store.py's job.
"""

from __future__ import annotations

import io
import logging
import re
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import time
from pathlib import Path
from types import MappingProxyType

from openpyxl import load_workbook
from openpyxl.workbook.workbook import Workbook
from openpyxl.worksheet._read_only import ReadOnlyWorksheet
from openpyxl.worksheet.worksheet import Worksheet

from app.schedule.locations import canonical_location, default_canonical_table
from app.schedule.models import (
    ExamAssignment,
    IssueCategory,
    IssueCode,
    ParsedSchedule,
    RejectReason,
    RowIssue,
    ScheduleRejectedError,
    StudentRecord,
)
from app.schedule.normalize import (
    interpret_location,
    normalize_course,
    normalize_student_number,
    normalize_time,
)

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------ limits
# Generous for one exam day (the real export is ~10 KB per 100 rows), tight enough
# that a wrong or hostile file cannot exhaust kiosk memory.
MAX_FILE_BYTES = 10 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_COMPRESSION_RATIO = 100  # real .xlsx files compress roughly 5-20x
MAX_SHEET_ROWS = 50_000
HEADER_SEARCH_ROWS = 10

# ------------------------------------------------------------------ columns
# ALLOW-LIST: the only columns the parser reads. Everything else in the sheet
# (names, accommodation, faculty, comments, check-in times, ...) is never copied
# out of openpyxl's row tuple, so it cannot reach the index, a log, or the API.
REQUIRED_COLUMNS: Mapping[str, str] = MappingProxyType(
    {
        "begin": "Begin Time",
        "end": "End Time",
        "student_number": "Student Number",
        "subject": "Course",
        "code": "Code",
        "test_room": "Test Room",
    }
)
# Read when present, never required (decision 2026-11-23). Seat Number is used only to
# find an explicit room reference ("Room 345"); seat values themselves are discarded.
OPTIONAL_COLUMNS: Mapping[str, str] = MappingProxyType({"seat": "Seat Number"})

# Accepted header SYNONYMS per field (deterministic; compared after _normalize_header).
# The first name of each field is the canonical one shown in reports. Deliberately
# conservative: only names that cannot mean anything else. A bare "Room" is NOT accepted
# (it could be the test room or the seat/room column), nor is "ID" alone. If two columns
# map to the same field, the workbook is rejected as ambiguous (DUPLICATE_HEADER).
HEADER_SYNONYMS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "begin": ("Begin Time", "Start Time", "Exam Start Time", "Exam Start"),
        "end": ("End Time", "Finish Time", "Exam End Time", "Exam End"),
        "student_number": ("Student Number", "Student ID", "Student No"),
        "subject": ("Course", "Subject"),
        "code": ("Code", "Course Code"),
        "test_room": ("Test Room", "Exam Room", "Exam Location", "Test Location"),
        "seat": ("Seat Number", "Seat", "Seat No"),
    }
)

_NON_ALNUM = re.compile(r"[^0-9a-z]+")


def _normalize_header(value: object) -> str | None:
    """' Student   No. ' -> 'student no'. Case, spacing and punctuation never matter.
    Non-text cells are not headers."""
    if not isinstance(value, str):
        return None
    return _NON_ALNUM.sub(" ", value.casefold()).strip() or None


_ALL_COLUMNS: Mapping[str, str] = MappingProxyType({**REQUIRED_COLUMNS, **OPTIONAL_COLUMNS})
_COLUMN_KEYS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        field: frozenset(_normalize_header(name) or "" for name in HEADER_SYNONYMS[field])
        for field in _ALL_COLUMNS
    }
)


@dataclass(frozen=True, slots=True)
class _Header:
    row: int  # 1-based
    columns: Mapping[str, int]  # field -> 0-based column index


# ------------------------------------------------------------------ stage 1-2: intake
def read_schedule_bytes(path: Path) -> bytes:
    """Read the file exactly once. Every later check and the SHA-256 use these bytes,
    so the file cannot change between "validated" and "loaded" (no TOCTOU race), and
    no file handle stays open to lock the file on Windows."""
    if path.suffix.lower() != ".xlsx":
        raise ScheduleRejectedError(RejectReason.NOT_XLSX, "only .xlsx workbooks are accepted")
    try:
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ScheduleRejectedError(
                RejectReason.FILE_TOO_LARGE, f"file is larger than {MAX_FILE_BYTES} bytes"
            )
        data = path.read_bytes()
    except FileNotFoundError as exc:
        raise ScheduleRejectedError(RejectReason.FILE_NOT_FOUND, "file does not exist") from exc
    if len(data) > MAX_FILE_BYTES:  # the file grew after stat()
        raise ScheduleRejectedError(
            RejectReason.FILE_TOO_LARGE, f"file is larger than {MAX_FILE_BYTES} bytes"
        )
    return data


def _check_archive(data: bytes) -> None:
    """An .xlsx is a ZIP of XML files. Inspect the ZIP directory BEFORE parsing XML."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise ScheduleRejectedError(
            RejectReason.NOT_XLSX, "file is not a valid .xlsx (ZIP) workbook"
        ) from exc

    uncompressed = sum(entry.file_size for entry in entries)
    if uncompressed > MAX_UNCOMPRESSED_BYTES or uncompressed > len(data) * MAX_COMPRESSION_RATIO:
        # A "zip bomb": tiny on disk, enormous once decompressed.
        raise ScheduleRejectedError(
            RejectReason.UNSAFE_ARCHIVE, "workbook expands to an unsafe size when decompressed"
        )
    if any(entry.filename.lower().endswith("vbaproject.bin") for entry in entries):
        # openpyxl never runs macros, but a macro-bearing file renamed to .xlsx is a red
        # flag that this is not the Test Centre's normal export.
        raise ScheduleRejectedError(RejectReason.MACROS_PRESENT, "workbook contains macros")


# ------------------------------------------------------------------ stage 4: headers
def _find_header(rows: Sequence[Sequence[object]]) -> _Header:
    """Locate the header row among the first rows and map each required field to a column.

    The real export has a blank row 1 and headers on row 2, but staff may delete that
    blank row, so we search instead of hard-coding the position.
    """
    best_missing: list[str] | None = None
    for row_number, row in enumerate(rows, start=1):
        normalized = [_normalize_header(cell) for cell in row]
        present = {
            field: [i for i, h in enumerate(normalized) if h in keys]
            for field, keys in _COLUMN_KEYS.items()
        }
        missing = [header for field, header in REQUIRED_COLUMNS.items() if not present[field]]
        if missing:
            if best_missing is None or len(missing) < len(best_missing):
                best_missing = missing
            continue
        duplicated = [header for field, header in _ALL_COLUMNS.items() if len(present[field]) > 1]
        if duplicated:
            # Two "Student Number" (or two "Seat Number") columns: we cannot know which one
            # is right. Duplicates among IGNORED columns (the real file has two
            # "Test Comment") are fine.
            raise ScheduleRejectedError(
                RejectReason.DUPLICATE_HEADER,
                f"column(s) appear more than once: {', '.join(duplicated)}",
            )
        return _Header(
            row=row_number,
            columns=MappingProxyType(
                {field: indexes[0] for field, indexes in present.items() if indexes}
            ),
        )

    detail = (
        f"missing required column(s): {', '.join(best_missing)}"
        if best_missing and len(best_missing) < len(REQUIRED_COLUMNS)
        else f"no header row with the required columns in the first {HEADER_SEARCH_ROWS} rows"
    )
    raise ScheduleRejectedError(RejectReason.HEADER_NOT_FOUND, detail)


# ------------------------------------------------------------------ stage 5: rows
@dataclass(frozen=True, slots=True)
class _ParsedRow:
    row: int
    student_number: str
    assignment: ExamAssignment
    contradictory: bool = False  # the row disagrees with itself (end before start)


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _read_time(
    row_number: int,
    value: object,
    column: str,
    missing: IssueCode,
    invalid: IssueCode,
    issues: list[RowIssue],
) -> time | None:
    if _is_blank(value):
        issues.append(RowIssue(row_number, missing, column))
        return None
    parsed = normalize_time(value)
    if parsed is None:
        issues.append(RowIssue(row_number, invalid, column))
    return parsed


def _parse_row(
    row_number: int, cells: Mapping[str, object]
) -> tuple[_ParsedRow | None, list[RowIssue]]:
    """One spreadsheet row -> (parsed row or None, every issue found).

    Only the student number can exclude a row: without it the row cannot be looked
    up. Every other field degrades to None ("Not provided") and is reported, so a
    student with a partially filled row still gets their partial information.
    """
    issues: list[RowIssue] = []
    raw_number = cells["student_number"]
    if _is_blank(raw_number):
        return None, [RowIssue(row_number, IssueCode.MISSING_STUDENT_NUMBER, "Student Number")]
    student_number = normalize_student_number(raw_number)
    if student_number is None:
        return None, [RowIssue(row_number, IssueCode.INVALID_STUDENT_NUMBER, "Student Number")]

    start = _read_time(
        row_number,
        cells["begin"],
        "Begin Time",
        IssueCode.MISSING_START_TIME,
        IssueCode.INVALID_START_TIME,
        issues,
    )
    end = _read_time(
        row_number,
        cells["end"],
        "End Time",
        IssueCode.MISSING_END_TIME,
        IssueCode.INVALID_END_TIME,
        issues,
    )
    contradictory = False
    if start is not None and end is not None and end <= start:
        # Decision 2026-11-23: the start time is independently valid, so keep it; the
        # end time is what contradicts it, so treat the END as invalid ("Not provided")
        # and send the student to staff to confirm.
        issues.append(RowIssue(row_number, IssueCode.END_NOT_AFTER_START, "End Time"))
        end = None
        contradictory = True

    course_code, course_title = normalize_course(cells["subject"], cells["code"])
    if course_code is None:
        issues.append(RowIssue(row_number, IssueCode.MISSING_COURSE, "Code"))
    elif course_title is None:
        issues.append(RowIssue(row_number, IssueCode.MISSING_COURSE_TITLE, "Code"))

    location = interpret_location(cells["test_room"], cells.get("seat"))  # seat column optional
    # Deterministic room-name cleaning: known aliases -> official names ("sas" -> "SAS Hallway").
    location = canonical_location(location, default_canonical_table())
    if location is None:
        issues.append(RowIssue(row_number, IssueCode.MISSING_TEST_ROOM, "Test Room"))

    parsed = _ParsedRow(
        row=row_number,
        student_number=student_number,
        assignment=ExamAssignment(
            course_code=course_code,
            course_title=course_title,
            start=start,
            end=end,
            location=location,
        ),
        contradictory=contradictory,
    )
    return parsed, issues


# ------------------------------------------------------------------ stage 6: index
def _overlaps(a: ExamAssignment, b: ExamAssignment) -> bool:
    if a.start is None or a.end is None or b.start is None or b.end is None:
        return False  # unknown times cannot be proven to overlap
    return a.start < b.end and b.start < a.end


def _sort_key(a: ExamAssignment) -> tuple[bool, time, time, str]:
    # Known start times first, in order; entries without a time go last.
    return (a.start is None, a.start or time.min, a.end or time.max, a.course_code or "")


def _build_index(
    parsed: Iterable[_ParsedRow],
) -> tuple[Mapping[str, StudentRecord], list[RowIssue]]:
    """Group rows by student, merge exact duplicates, flag conflicts, and freeze.

    Building a dict is O(n); afterwards each lookup is O(1) on average, regardless of
    how many students sit exams that day. A linear scan of the sheet per lookup
    would also work at this size, but would re-touch every row (including the
    sensitive columns) on every request.

    Nothing distinct is ever discarded:
      * exact duplicate rows   -> merged (no information lost), reported for review
      * same course, different details -> both kept, CONFLICTING_RECORDS, needs_staff
      * different exams at overlapping times -> both kept, OVERLAPPING_EXAMS, needs_staff
    """
    by_student: dict[str, list[_ParsedRow]] = defaultdict(list)
    for item in parsed:
        by_student[item.student_number].append(item)

    issues: list[RowIssue] = []
    index: dict[str, StudentRecord] = {}
    for student_number, items in by_student.items():
        unique: dict[ExamAssignment, int] = {}  # assignment -> first row it appeared on
        needs_staff = False
        for item in items:
            needs_staff = needs_staff or item.contradictory
            if item.assignment in unique:
                issues.append(RowIssue(item.row, IssueCode.DUPLICATE_ROW))
            else:
                unique[item.assignment] = item.row

        ordered = sorted(unique, key=_sort_key)
        # Pairwise check. A student has a handful of exams per day, so O(k^2) is trivial.
        for i, first in enumerate(ordered):
            for second in ordered[i + 1 :]:
                if first.course_code is not None and first.course_code == second.course_code:
                    code = IssueCode.CONFLICTING_RECORDS
                elif _overlaps(first, second):
                    code = IssueCode.OVERLAPPING_EXAMS
                else:
                    continue
                # The sheet contradicts itself for this student. Never guess which
                # entry is right: keep both and send the student to staff.
                needs_staff = True
                issues.append(RowIssue(unique[second], code))
        index[student_number] = StudentRecord(assignments=tuple(ordered), needs_staff=needs_staff)

    return MappingProxyType(index), issues


# ------------------------------------------------------------------ public API
def parse_schedule_bytes(data: bytes) -> ParsedSchedule:
    """Validate and parse workbook bytes. Raises ScheduleRejectedError if unusable."""
    _check_archive(data)
    try:
        # read_only: stream rows instead of building every cell object in memory.
        # data_only: read the value Excel last calculated, never formula text.
        # keep_links=False: ignore references to external workbooks.
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:  # untrusted input: any parse failure means "corrupt file"
        logger.warning("Workbook could not be opened (%s)", type(exc).__name__)
        raise ScheduleRejectedError(
            RejectReason.CORRUPT_WORKBOOK, "the workbook could not be read"
        ) from exc

    try:
        return _parse_workbook(workbook)
    finally:
        workbook.close()  # read-only workbooks hold resources until closed


def _parse_workbook(workbook: Workbook) -> ParsedSchedule:
    """Use the first worksheet that has the required header row (extra note sheets are fine)."""
    header_error: ScheduleRejectedError | None = None
    for sheet in workbook.worksheets:
        if not isinstance(sheet, ReadOnlyWorksheet | Worksheet):
            continue  # chartsheets etc. hold no rows
        top = [tuple(r) for r in sheet.iter_rows(max_row=HEADER_SEARCH_ROWS, values_only=True)]
        try:
            header = _find_header(top)
        except ScheduleRejectedError as exc:
            if exc.reason is RejectReason.DUPLICATE_HEADER:
                raise
            header_error = header_error or exc
            continue
        return _parse_sheet(sheet, header)
    raise header_error or ScheduleRejectedError(
        RejectReason.HEADER_NOT_FOUND, "workbook has no sheets"
    )


def _parse_sheet(sheet: ReadOnlyWorksheet | Worksheet, header: _Header) -> ParsedSchedule:
    # Columns to the right of the last required one are never even read.
    width = max(header.columns.values()) + 1

    parsed: list[_ParsedRow] = []
    issues: list[RowIssue] = []
    data_rows = unmatched_rows = incomplete_rows = 0
    # types-openpyxl declares iter_rows' `self` as Worksheet only, although
    # ReadOnlyWorksheet shares the same implementation at runtime (stub limitation).
    rows = sheet.iter_rows(min_row=header.row + 1, max_col=width, values_only=True)  # type: ignore[misc]
    for offset, raw in enumerate(rows):
        row_number = header.row + 1 + offset
        if row_number > MAX_SHEET_ROWS:
            raise ScheduleRejectedError(
                RejectReason.TOO_MANY_ROWS, f"sheet has more than {MAX_SHEET_ROWS} rows"
            )
        # Copy ONLY the allow-listed cells out of the row; the rest of `raw` is discarded
        # at the end of this iteration.
        cells = {f: raw[i] if i < len(raw) else None for f, i in header.columns.items()}
        if all(_is_blank(v) for v in cells.values()):
            continue  # blank row (the real export reports ~1000 rows, mostly empty)
        data_rows += 1
        row, row_issues = _parse_row(row_number, cells)
        issues.extend(row_issues)
        if row is None:
            unmatched_rows += 1
        else:
            parsed.append(row)
            if any(i.category is IssueCategory.INCOMPLETE for i in row_issues):
                incomplete_rows += 1

    # The only content-based rejection: a schedule in which NO row can be looked up
    # would answer "not found" to every student, which is never what staff intended.
    # Incomplete rows, however many, never cause a rejection.
    if not parsed:
        raise ScheduleRejectedError(
            RejectReason.NO_MATCHABLE_ROWS,
            f"none of {data_rows} data rows has a valid nine-digit student number",
        )

    index, index_issues = _build_index(parsed)
    issues.extend(index_issues)
    issues.sort(key=lambda issue: (issue.row, issue.code))
    counts = Counter(issue.code.value for issue in issues)
    logger.info(
        "Parsed schedule: %d data rows, %d unmatched, %d incomplete, %d students, issues=%s",
        data_rows,
        unmatched_rows,
        incomplete_rows,
        len(index),
        dict(counts),
    )
    return ParsedSchedule(
        index=index,
        issues=tuple(issues),
        sheet_name=sheet.title,
        data_rows=data_rows,
        unmatched_rows=unmatched_rows,
        incomplete_rows=incomplete_rows,
    )


def parse_schedule_file(path: Path) -> ParsedSchedule:
    return parse_schedule_bytes(read_schedule_bytes(path))


# ------------------------------------------------------------------ combining (auto import)
# The layout of a combined day schedule: the Test Centre export's own columns, in its own
# order ("Faculty Name" is carried through; it is never read for the kiosk). "Seat Number"
# is added only when a source has it, because it can hold a room reference.
COMBINED_COLUMNS: tuple[str, ...] = (
    "Begin Time",
    "End Time",
    "Student Number",
    "Course",
    "Code",
    "Test Room",
    "Faculty Name",
)
SEAT_COLUMN = "Seat Number"
_FACULTY_KEYS = frozenset({"faculty name", "faculty"})


@dataclass(frozen=True, slots=True)
class CombinableRow:
    """One lookup-able row: what the kiosk would see, plus the cells to write back out."""

    row: int  # 1-based row number in its source workbook
    student_number: str
    assignment: ExamAssignment
    cells: tuple[object, ...]  # COMBINED_COLUMNS order, then the seat cell


def read_combinable_rows(data: bytes) -> tuple[CombinableRow, ...]:
    """The rows of a workbook that can be looked up, read with EXACTLY the parser's rules
    (same header detection, same normalisation). Rows without a valid student number are
    left out; validate the workbook with parse_schedule_bytes first to report them."""
    _check_archive(data)
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:  # untrusted input
        raise ScheduleRejectedError(
            RejectReason.CORRUPT_WORKBOOK, "the workbook could not be read"
        ) from exc
    try:
        for sheet in workbook.worksheets:
            if not isinstance(sheet, ReadOnlyWorksheet | Worksheet):
                continue
            top = [tuple(r) for r in sheet.iter_rows(max_row=HEADER_SEARCH_ROWS, values_only=True)]
            try:
                header = _find_header(top)
            except ScheduleRejectedError as exc:
                if exc.reason is RejectReason.DUPLICATE_HEADER:
                    raise
                continue
            return _combinable_rows(sheet, header, top[header.row - 1])
        raise ScheduleRejectedError(RejectReason.HEADER_NOT_FOUND, "no usable sheet")
    finally:
        workbook.close()


def _combinable_rows(
    sheet: ReadOnlyWorksheet | Worksheet, header: _Header, header_cells: Sequence[object]
) -> tuple[CombinableRow, ...]:
    faculty = next(
        (i for i, cell in enumerate(header_cells) if _normalize_header(cell) in _FACULTY_KEYS),
        None,
    )
    width = max([*header.columns.values(), faculty or 0]) + 1
    out: list[CombinableRow] = []
    rows = sheet.iter_rows(min_row=header.row + 1, max_col=width, values_only=True)  # type: ignore[misc]
    for offset, raw in enumerate(rows):
        row_number = header.row + 1 + offset
        if row_number > MAX_SHEET_ROWS:
            raise ScheduleRejectedError(
                RejectReason.TOO_MANY_ROWS, f"sheet has more than {MAX_SHEET_ROWS} rows"
            )
        cells = {f: raw[i] if i < len(raw) else None for f, i in header.columns.items()}
        if all(_is_blank(v) for v in cells.values()):
            continue
        parsed, _ = _parse_row(row_number, cells)
        if parsed is None:
            continue  # no valid student number: cannot be looked up, never combined
        faculty_cell = raw[faculty] if faculty is not None and faculty < len(raw) else None
        out.append(
            CombinableRow(
                row=row_number,
                student_number=parsed.student_number,
                assignment=parsed.assignment,
                cells=(
                    cells["begin"],
                    cells["end"],
                    parsed.student_number,  # canonical text: leading zeros can never be lost
                    cells["subject"],
                    cells["code"],
                    cells["test_room"],
                    faculty_cell,
                    cells.get("seat"),
                ),
            )
        )
    return tuple(out)
