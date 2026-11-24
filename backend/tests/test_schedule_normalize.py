"""Unit tests for the per-cell normalisation rules (no files involved)."""

from __future__ import annotations

from datetime import datetime, time

import pytest

from app.schedule.models import ExamLocation
from app.schedule.normalize import (
    MAX_TEXT_LENGTH,
    clean_text,
    interpret_location,
    normalize_course,
    normalize_student_number,
    normalize_time,
)


# ------------------------------------------------------------- student numbers
@pytest.mark.parametrize(
    "value",
    [
        999123456,  # int cell
        999123456.0,  # float cell: how the real export stores it
        "999123456",
        "  999123456 ",
        " 999123456 ",  # non-breaking spaces copied from a web page
    ],
)
def test_student_number_shapes_that_match(value: object) -> None:
    assert normalize_student_number(value) == "999123456"


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,  # bool is an int subclass
        99912345,  # 8 digits
        9991234567,  # 10 digits
        999123456.5,  # not a whole number
        -999123456,
        "999 123 456",
        "999-123-456",
        "99912345a",
        "",
        "９９９１２３４５６",  # full-width digits
        "٩٩٩١٢٣٤٥٦",  # Arabic-Indic digits
        b"999123456",
    ],
)
def test_student_number_shapes_that_are_rejected(value: object) -> None:
    assert normalize_student_number(value) is None


# ------------------------------------------------------------- times
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (time(9, 0), time(9, 0)),
        (time(8, 59, 59, 999_999), time(9, 0)),  # float-conversion artefact
        (datetime(2026, 12, 10, 14, 30), time(14, 30)),
        (0.375, time(9, 0)),  # unformatted Excel fraction
        ("9:00 AM", time(9, 0)),
        ("2:30 pm", time(14, 30)),
        ("9:00 a.m.", time(9, 0)),
        ("14:30", time(14, 30)),
    ],
)
def test_time_shapes(value: object, expected: time) -> None:
    assert normalize_time(value) == expected


@pytest.mark.parametrize("value", [None, "", "noon", "25:00", 1.5, -0.1, True])
def test_invalid_times(value: object) -> None:
    assert normalize_time(value) is None


# ------------------------------------------------------------- courses
def test_course_code_and_title_are_split() -> None:
    assert normalize_course("MATH", "1020U Calculus II") == ("MATH 1020U", "Calculus II")


def test_course_with_number_only_has_no_title() -> None:
    assert normalize_course("SOFE", "3980U") == ("SOFE 3980U", None)


def test_unrecognised_code_is_kept_as_written_not_guessed() -> None:
    assert normalize_course("BUSI", "Special Exam") == ("BUSI Special Exam", None)


def test_missing_course() -> None:
    assert normalize_course(None, "  ") == (None, None)


# ------------------------------------------------------------- locations
@pytest.mark.parametrize(
    ("test_room", "seat", "expected"),
    [
        ("SAS", "Room 345", ExamLocation("SAS", "Room 345")),
        ("U Class", "room 12", ExamLocation("U Class", "Room 12")),
        ("Test Center", "Room #2", ExamLocation("Test Center", "Room 2")),
        ("SHA 356", "Seat 12", ExamLocation("SHA 356")),
        ("Test Center", "WS 4", ExamLocation("Test Center")),
        ("Test Center", None, ExamLocation("Test Center")),
        ("  SHA   356 ", "", ExamLocation("SHA 356")),
        (356.0, None, ExamLocation("356")),  # room typed as a number
        ("UNKNOWN 999", "Seat 1", ExamLocation("UNKNOWN 999")),  # kept as written
    ],
)
def test_location_interpretation(test_room: object, seat: object, expected: ExamLocation) -> None:
    assert interpret_location(test_room, seat) == expected


def test_seat_values_never_survive_in_the_location() -> None:
    location = interpret_location("SHA 356", "Seat 17")
    assert location is not None
    assert "17" not in location.label and "Seat" not in location.label


def test_room_reference_requires_a_test_room() -> None:
    assert interpret_location(None, "Room 345") is None


def test_label_combines_area_and_room() -> None:
    assert ExamLocation("SAS", "Room 345").label == "SAS - Room 345"
    assert ExamLocation("SHA 356").label == "SHA 356"


def test_clean_text_is_bounded() -> None:
    assert len(clean_text("x" * 10_000)) == MAX_TEXT_LENGTH
