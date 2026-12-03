"""Parser tests: synthetic workbooks only. Every file is written into pytest's tmp_path."""

from __future__ import annotations

import zipfile
from collections.abc import Sequence
from dataclasses import fields, replace
from datetime import time
from pathlib import Path

import openpyxl
import pytest
from openpyxl import Workbook

from app.schedule import parser as parser_module
from app.schedule.models import (
    ExamAssignment,
    ExamLocation,
    IssueCategory,
    IssueCode,
    RejectReason,
    ScheduleRejectedError,
)
from app.schedule.parser import parse_schedule_file
from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    FACULTY,
    FIRST_NAMES,
    HEADERS,
    LAST_NAMES,
    SyntheticRow,
    build_rows,
    write_workbook,
)

STUDENT_A = 999_100_001
STUDENT_B = 999_100_002


def _row(student: int | None = STUDENT_A, **changes: object) -> SyntheticRow:
    base = SyntheticRow(
        begin=time(9, 0),
        end=time(12, 0),
        student_number=student,
        last_name="Example",
        first_name="Alex",
        subject="MATH",
        code_title="1020U Calculus II",
        test_room="SHA 356",
        seat="Seat 7",
        faculty="Instructor A",
        accommodation=ACCOMMODATION_SENTINEL,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _write(tmp_path: Path, rows: Sequence[SyntheticRow], name: str = "s.xlsx") -> Path:
    path = tmp_path / name
    write_workbook(rows, path)
    return path


def _write_raw(tmp_path: Path, rows: Sequence[Sequence[object]], name: str = "raw.xlsx") -> Path:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for row in rows:
        sheet.append(list(row))
    path = tmp_path / name
    workbook.save(path)
    return path


def _healthy_rows(n: int = 30) -> list[SyntheticRow]:
    return [_row(STUDENT_A + i) for i in range(n)]


# ------------------------------------------------------------- happy path
def test_parses_generated_workbook(tmp_path: Path) -> None:
    rows = build_rows(40, seed=11, edge_cases=False)
    parsed = parse_schedule_file(_write(tmp_path, rows))

    assert parsed.data_rows == len(rows)
    assert parsed.unmatched_rows == 0 and parsed.incomplete_rows == 0
    assert parsed.issues == ()  # clean synthetic file: nothing to review
    assert parsed.student_count == len({r.student_number for r in rows})
    assert parsed.assignment_count == len(rows)
    assert all(len(key) == 9 and key.isdigit() for key in parsed.index)


def test_record_contents(tmp_path: Path) -> None:
    parsed = parse_schedule_file(_write(tmp_path, [_row(seat="Seat 7"), *_healthy_rows()[1:]]))
    record = parsed.index[str(STUDENT_A)]
    assert record.needs_staff is False
    assert record.assignments == (
        ExamAssignment(
            course_code="MATH 1020U",
            course_title="Calculus II",
            start=time(9, 0),
            end=time(12, 0),
            location=ExamLocation("SHA 356"),  # "Seat 7" discarded
        ),
    )


def test_sas_room_in_seat_column_becomes_room_reference(tmp_path: Path) -> None:
    rows = [_row(test_room="SAS", seat="Room 345"), *_healthy_rows()[1:]]
    record = parse_schedule_file(_write(tmp_path, rows)).index[str(STUDENT_A)]
    assert record.assignments[0].location == ExamLocation("SAS Hallway", "Room 345")


def test_float_student_numbers_match(tmp_path: Path) -> None:
    """The real export stores student numbers as floats (999100001.0)."""
    data = [[None], list(HEADERS)]
    for i in range(10):
        data.append([time(9), time(12), float(STUDENT_A + i), "L", "F", None, None,
                     "MATH", "1020U Calculus II", "SHA 356", "Seat 1"])  # fmt: skip
    parsed = parse_schedule_file(_write_raw(tmp_path, data))
    assert str(STUDENT_A) in parsed.index


def test_multiple_exams_are_kept_and_sorted(tmp_path: Path) -> None:
    afternoon = _row(begin=time(14, 0), end=time(17, 0), subject="SOFE", code_title="3980U QA")
    morning = _row()
    rows = [afternoon, morning, *_healthy_rows()[1:]]  # afternoon listed first
    record = parse_schedule_file(_write(tmp_path, rows)).index[str(STUDENT_A)]
    assert [a.start for a in record.assignments] == [time(9, 0), time(14, 0)]
    assert record.needs_staff is False


# ------------------------------------------------------------- headers
def test_headers_found_on_row_one(tmp_path: Path) -> None:
    data = [list(HEADERS)] + [
        [time(9), time(12), STUDENT_A + i, "L", "F", None, None, "MATH", "1020U X", "SHA 356", ""]
        for i in range(5)
    ]
    assert parse_schedule_file(_write_raw(tmp_path, data)).student_count == 5


def test_headers_matched_case_and_space_insensitively(tmp_path: Path) -> None:
    headers = [f"  {h.upper()}  ".replace(" ", "   ") for h in HEADERS]
    data = [headers, [time(9), time(12), STUDENT_A, "L", "F", None, None, "MATH", "1020U X",
                      "SHA 356", ""]]  # fmt: skip
    assert parse_schedule_file(_write_raw(tmp_path, data)).student_count == 1


def test_columns_found_by_name_not_position(tmp_path: Path) -> None:
    headers = ["Test Room", "Code", "Course", "Student Number", "End Time", "Begin Time",
               "Seat Number"]  # fmt: skip
    data = [headers, ["SAS", "1020U X", "MATH", STUDENT_A, time(12), time(9), "Room 345"]]
    record = parse_schedule_file(_write_raw(tmp_path, data)).index[str(STUDENT_A)]
    assert record.assignments[0].location == ExamLocation("SAS Hallway", "Room 345")
    assert record.assignments[0].start == time(9)


def test_missing_required_column_is_named(tmp_path: Path) -> None:
    headers = [h for h in HEADERS if h != "Test Room"]
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write_raw(tmp_path, [headers]))
    assert excinfo.value.reason is RejectReason.HEADER_NOT_FOUND
    assert "Test Room" in excinfo.value.detail


def test_seat_number_column_is_optional(tmp_path: Path) -> None:
    headers = ["Begin Time", "End Time", "Student Number", "Course", "Code", "Test Room"]
    data = [headers, [time(9), time(12), STUDENT_A, "MATH", "1020U Calculus II", "SAS"]]
    parsed = parse_schedule_file(_write_raw(tmp_path, data))
    assignment = parsed.index[str(STUDENT_A)].assignments[0]
    assert assignment.location == ExamLocation("SAS Hallway")  # no room reference available
    assert parsed.issues == ()


def test_duplicate_seat_number_column_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write_raw(tmp_path, [[*HEADERS, "Seat Number"]]))
    assert excinfo.value.reason is RejectReason.DUPLICATE_HEADER
    assert "Seat Number" in excinfo.value.detail


def test_header_below_search_window_is_rejected(tmp_path: Path) -> None:
    data: list[list[object]] = [[None]] * 12 + [list(HEADERS)]
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write_raw(tmp_path, data))
    assert excinfo.value.reason is RejectReason.HEADER_NOT_FOUND


def test_duplicate_required_header_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write_raw(tmp_path, [[*HEADERS, "Student Number"]]))
    assert excinfo.value.reason is RejectReason.DUPLICATE_HEADER


def test_duplicate_ignored_header_is_fine(tmp_path: Path) -> None:
    assert list(HEADERS).count("Test Comment") == 2  # the real export's quirk
    assert parse_schedule_file(_write(tmp_path, _healthy_rows())).student_count == 30


def test_header_on_second_sheet_is_found(tmp_path: Path) -> None:
    path = _write(tmp_path, _healthy_rows())
    workbook = openpyxl.load_workbook(path)
    notes = workbook.create_sheet("Notes", 0)  # staff notes sheet placed first
    notes.append(["Remember to print the room signs"])
    workbook.save(path)
    assert parse_schedule_file(path).sheet_name == "Sheet1"


# ------------------------------------------------------------- privacy: sensitive columns
def test_sensitive_values_never_reach_the_parsed_schedule(tmp_path: Path) -> None:
    rows = build_rows(60, seed=12)
    parsed = parse_schedule_file(_write(tmp_path, rows))
    dump = repr(parsed)
    for secret in (ACCOMMODATION_SENTINEL, *FACULTY, *FIRST_NAMES, *LAST_NAMES):
        assert secret not in dump, f"sensitive value leaked: {secret!r}"
    assert "Seat " not in dump and "WS " not in dump


def test_assignment_has_only_permitted_fields() -> None:
    assert {f.name for f in fields(ExamAssignment)} == {
        "course_code",
        "course_title",
        "start",
        "end",
        "location",
    }


def test_issues_contain_no_cell_values(tmp_path: Path) -> None:
    rows = [*_healthy_rows(50), _row(student=None), _row(begin=time(13), end=time(12))]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    assert parsed.issues
    dump = repr(parsed.issues)
    assert str(STUDENT_A)[:6] not in dump and "MATH" not in dump and "SHA" not in dump


# ------------------------------------------------------------- unmatchable rows
def test_rows_without_valid_student_number_are_excluded_and_reported(tmp_path: Path) -> None:
    rows = [*_healthy_rows(40), _row(student=None), _row(student=12345)]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    unmatchable = parsed.issues_in(IssueCategory.UNMATCHABLE)
    assert {i.code for i in unmatchable} == {
        IssueCode.MISSING_STUDENT_NUMBER,
        IssueCode.INVALID_STUDENT_NUMBER,
    }
    assert all(i.excluded for i in unmatchable)
    assert parsed.unmatched_rows == 2
    assert parsed.student_count == 40
    assert all(issue.row > 2 for issue in parsed.issues)  # real Excel row numbers


def test_many_unmatchable_rows_do_not_reject_the_file(tmp_path: Path) -> None:
    rows = [*_healthy_rows(5), *[_row(student=None) for _ in range(20)]]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    assert parsed.unmatched_rows == 20 and parsed.student_count == 5


# ------------------------------------------------------------- incomplete records (kept)
def test_row_with_only_a_student_number_is_kept(tmp_path: Path) -> None:
    data = [list(HEADERS), [None, None, STUDENT_A, "L", "F", None, None, None, None, None, None]]
    parsed = parse_schedule_file(_write_raw(tmp_path, data))
    record = parsed.index[str(STUDENT_A)]
    assert record.assignments == (ExamAssignment(None, None, None, None, None),)
    assert record.needs_staff is False  # incomplete is not contradictory
    assert parsed.incomplete_rows == 1
    assert {i.code for i in parsed.issues} == {
        IssueCode.MISSING_START_TIME,
        IssueCode.MISSING_END_TIME,
        IssueCode.MISSING_COURSE,
        IssueCode.MISSING_TEST_ROOM,
    }
    assert all(i.category is IssueCategory.INCOMPLETE for i in parsed.issues)


def test_missing_room_keeps_rest_of_record(tmp_path: Path) -> None:
    rows = [_row(test_room="", seat="Seat 4"), *_healthy_rows()[1:]]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    assignment = parsed.index[str(STUDENT_A)].assignments[0]
    assert assignment.location is None  # kiosk: "Please see Test Centre staff..."
    assert assignment.course_code == "MATH 1020U" and assignment.start == time(9)
    assert [i.code for i in parsed.issues] == [IssueCode.MISSING_TEST_ROOM]


def test_unreadable_time_is_kept_as_not_provided(tmp_path: Path) -> None:
    data = [list(HEADERS), ["sometime", time(12), STUDENT_A, "", "", None, None, "MATH",
                            "1020U Calculus II", "SHA 356", ""]]  # fmt: skip
    parsed = parse_schedule_file(_write_raw(tmp_path, data))
    assignment = parsed.index[str(STUDENT_A)].assignments[0]
    assert assignment.start is None and assignment.end == time(12)
    assert [i.code for i in parsed.issues] == [IssueCode.INVALID_START_TIME]


def test_missing_course_title_is_reported(tmp_path: Path) -> None:
    rows = [_row(code_title="1020U"), *_healthy_rows()[1:]]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    assignment = parsed.index[str(STUDENT_A)].assignments[0]
    assert (assignment.course_code, assignment.course_title) == ("MATH 1020U", None)
    assert [i.code for i in parsed.issues] == [IssueCode.MISSING_COURSE_TITLE]


def test_many_incomplete_rows_do_not_reject_the_file(tmp_path: Path) -> None:
    incomplete = [_row(STUDENT_B + 100 + i, test_room="", begin=None) for i in range(30)]
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(5), *incomplete]))
    assert parsed.student_count == 35
    assert parsed.incomplete_rows == 30
    assert parsed.unmatched_rows == 0


def test_end_before_start_keeps_start_and_flags_end(tmp_path: Path) -> None:
    rows = [*_healthy_rows(), _row(STUDENT_B + 500, begin=time(12), end=time(9))]
    parsed = parse_schedule_file(_write(tmp_path, rows))
    record = parsed.index[str(STUDENT_B + 500)]
    assert record.needs_staff is True
    assert record.assignments[0].start == time(12)  # independently valid: preserved
    assert record.assignments[0].end is None  # contradicts start: treated as invalid
    assert record.assignments[0].course_code == "MATH 1020U"  # rest preserved
    assert [(i.code, i.column) for i in parsed.issues] == [
        (IssueCode.END_NOT_AFTER_START, "End Time")
    ]
    assert parsed.issues[0].category is IssueCategory.REVIEW


# ------------------------------------------------------------- duplicates and conflicts
def test_exact_duplicates_are_merged_and_flagged_for_review(tmp_path: Path) -> None:
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(), _row()]))
    record = parsed.index[str(STUDENT_A)]
    assert len(record.assignments) == 1  # identical: merging loses nothing
    assert record.needs_staff is False  # harmless for the student
    assert [i.code for i in parsed.issues] == [IssueCode.DUPLICATE_ROW]
    assert parsed.issues[0].category is IssueCategory.REVIEW


def test_same_course_with_different_room_is_a_conflict(tmp_path: Path) -> None:
    conflicting = _row(test_room="Test Center", seat="Room 2")
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(), conflicting]))
    record = parsed.index[str(STUDENT_A)]
    assert record.needs_staff is True
    assert len(record.assignments) == 2  # both kept so staff can see the conflict
    assert [i.code for i in parsed.issues] == [IssueCode.CONFLICTING_RECORDS]


def test_partial_copy_of_a_course_is_a_conflict_not_lost(tmp_path: Path) -> None:
    partial = _row(test_room="", seat="")  # same course, room missing on second row
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(), partial]))
    record = parsed.index[str(STUDENT_A)]
    assert len(record.assignments) == 2 and record.needs_staff is True
    assert IssueCode.CONFLICTING_RECORDS in {i.code for i in parsed.issues}


def test_different_courses_at_overlapping_times_flag_student(tmp_path: Path) -> None:
    other = _row(subject="SOFE", code_title="3980U Software Quality", begin=time(10))
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(), other]))
    record = parsed.index[str(STUDENT_A)]
    assert record.needs_staff is True and len(record.assignments) == 2
    assert [i.code for i in parsed.issues] == [IssueCode.OVERLAPPING_EXAMS]


def test_distinct_exams_for_one_student_are_preserved(tmp_path: Path) -> None:
    afternoon = _row(begin=time(14), end=time(17), subject="SOFE", code_title="3980U QA")
    parsed = parse_schedule_file(_write(tmp_path, [*_healthy_rows(), afternoon]))
    record = parsed.index[str(STUDENT_A)]
    assert len(record.assignments) == 2 and record.needs_staff is False
    assert parsed.issues == ()


def test_entries_without_times_sort_last(tmp_path: Path) -> None:
    untimed = _row(begin=None, end=None, subject="SOFE", code_title="3980U QA")
    parsed = parse_schedule_file(_write(tmp_path, [untimed, *_healthy_rows()]))
    starts = [a.start for a in parsed.index[str(STUDENT_A)].assignments]
    assert starts == [time(9), None]


# ------------------------------------------------------------- misc
def test_unknown_room_is_kept_as_written(tmp_path: Path) -> None:
    rows = [*_healthy_rows(), _row(STUDENT_B + 900, test_room="ZZZ 999")]
    record = parse_schedule_file(_write(tmp_path, rows)).index[str(STUDENT_B + 900)]
    assert record.assignments[0].location == ExamLocation("ZZZ 999")


def test_blank_rows_are_ignored(tmp_path: Path) -> None:
    data: list[list[object]] = [[None], list(HEADERS)]
    for i in range(5):
        data.append([time(9), time(12), STUDENT_A + i, "", "", None, None, "MATH", "1020U X",
                     "SHA 356", ""])  # fmt: skip
        data.append([None] * len(HEADERS))
        data.append(["", "  ", None])
    parsed = parse_schedule_file(_write_raw(tmp_path, data))
    assert parsed.data_rows == 5 and parsed.unmatched_rows == 0


def test_generator_edge_case_file_is_accepted_with_issues(tmp_path: Path) -> None:
    parsed = parse_schedule_file(_write(tmp_path, build_rows(40, seed=4110)))
    codes = {issue.code for issue in parsed.issues}
    assert IssueCode.MISSING_STUDENT_NUMBER in codes
    assert codes & {IssueCode.DUPLICATE_ROW, IssueCode.CONFLICTING_RECORDS}


# ------------------------------------------------------------- whole-file rejection
def test_header_only_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write(tmp_path, []))
    assert excinfo.value.reason is RejectReason.NO_MATCHABLE_ROWS


def test_file_with_no_valid_student_numbers_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(_write(tmp_path, [_row(student=None), _row(student=42)]))
    assert excinfo.value.reason is RejectReason.NO_MATCHABLE_ROWS


def test_non_xlsx_extension_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "schedule.csv"
    path.write_text("Student Number\n999100001\n")
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.NOT_XLSX


def test_missing_file_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(tmp_path / "nope.xlsx")
    assert excinfo.value.reason is RejectReason.FILE_NOT_FOUND


def test_random_bytes_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.xlsx"
    path.write_bytes(b"this is not a zip file" * 50)
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.NOT_XLSX


def test_zip_that_is_not_a_workbook_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "fake.xlsx"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", "hello")
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.CORRUPT_WORKBOOK


def test_zip_bomb_is_rejected_before_parsing(tmp_path: Path) -> None:
    path = tmp_path / "bomb.xlsx"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/worksheets/sheet1.xml", b"\0" * (20 * 1024 * 1024))
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.UNSAFE_ARCHIVE


def test_macro_bearing_workbook_is_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, _healthy_rows())
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("xl/vbaProject.bin", b"fake macro")
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.MACROS_PRESENT


def test_oversized_file_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path, _healthy_rows())
    monkeypatch.setattr(parser_module, "MAX_FILE_BYTES", 100)
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.FILE_TOO_LARGE


def test_too_many_rows_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _write(tmp_path, _healthy_rows(30))
    monkeypatch.setattr(parser_module, "MAX_SHEET_ROWS", 20)
    with pytest.raises(ScheduleRejectedError) as excinfo:
        parse_schedule_file(path)
    assert excinfo.value.reason is RejectReason.TOO_MANY_ROWS


def test_xml_hardening_is_active() -> None:
    """openpyxl only uses defusedxml if it is installed; make that a tested guarantee."""
    assert openpyxl.DEFUSEDXML is True
