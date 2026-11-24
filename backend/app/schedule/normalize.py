"""Pure functions that turn ONE messy cell value into a clean value, or None.

They do no I/O and keep no state, so each rule is trivially unit-testable.
``normalize_student_number`` is also what Phase 3 will apply to the kiosk input,
so the spreadsheet side and the keyboard side are canonicalised identically.
That shared rule is what makes matching exact and predictable.
"""

from __future__ import annotations

import re
from datetime import datetime, time

from app.schedule.models import ExamLocation

# [0-9], not \d: in Python 3, \d also matches non-ASCII digits such as "١٢٣"
# (Arabic-Indic) or full-width "１２３", which must never count as a student number.
STUDENT_NUMBER_PATTERN = re.compile(r"[0-9]{9}")

MAX_TEXT_LENGTH = 120  # longest course title / room text we keep; bounds memory and UI

_WHITESPACE = re.compile(r"\s+")
_COURSE_NUMBER_AND_TITLE = re.compile(r"(?P<number>[0-9]{4}[A-Za-z]?)(?:\s+(?P<title>.+))?")
# "Room 345", "room 2", "Room #12", "Room A101". Anything else ("Seat 4", "WS 7") is a seat.
_ROOM_REFERENCE = re.compile(r"room\s*#?\s*(?P<room>[A-Za-z]?[0-9]{1,4}[A-Za-z]?)", re.IGNORECASE)
_TIME_TEXT_FORMATS = ("%I:%M %p", "%I:%M%p", "%I %p", "%H:%M")
_SECONDS_PER_DAY = 24 * 60 * 60


def clean_text(value: object) -> str:
    """Cell -> trimmed single-spaced text ("" when empty). Numbers become their digits."""
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        value = int(value)  # a room typed as 356 is stored by Excel as 356.0
    text = _WHITESPACE.sub(" ", str(value)).strip()
    return text[:MAX_TEXT_LENGTH]


def normalize_student_number(value: object) -> str | None:
    """Return the canonical 9-digit string, or None if ``value`` is not a student number.

    Accepts the shapes a spreadsheet or keyboard really produces:
      int 999123456, float 999123456.0 (Excel stores every number as a float),
      text " 999123456 " (spaces, including non-breaking ones, are trimmed).
    Rejects everything else: decimals, wrong length, signs, dashes, non-ASCII digits.
    """
    if isinstance(value, bool):  # bool is a subclass of int; True must not become "1"
        return None
    if isinstance(value, int):
        text = str(value)
    elif isinstance(value, float):
        if not value.is_integer():
            return None
        text = str(int(value))
    elif isinstance(value, str):
        text = value.strip()
    else:
        return None
    return text if STUDENT_NUMBER_PATTERN.fullmatch(text) else None


def _round_to_minute(total_seconds: float) -> time | None:
    minutes = round(total_seconds / 60)
    if not 0 <= minutes < 24 * 60:
        return None
    return time(minutes // 60, minutes % 60)


def normalize_time(value: object) -> time | None:
    """Cell -> time of day rounded to the nearest minute, or None.

    Excel stores a time as a fraction of a day (0.375 = 9:00 AM). Converting that
    float can produce 8:59:59.999999, so every result is rounded to the minute.
    """
    if isinstance(value, datetime):  # check before `time`; some exports add a date
        value = value.time()
    if isinstance(value, time):
        return _round_to_minute(
            value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1e6
        )
    if isinstance(value, float | int) and not isinstance(value, bool):
        if 0 <= value < 1:  # an unformatted Excel time fraction
            return _round_to_minute(value * _SECONDS_PER_DAY)
        return None
    if isinstance(value, str):
        text = clean_text(value).upper().replace(".", "")  # "9:00 a.m." -> "9:00 AM"
        for fmt in _TIME_TEXT_FORMATS:
            try:
                return datetime.strptime(text, fmt).time()
            except ValueError:
                continue
    return None


def normalize_course(subject: object, code: object) -> tuple[str | None, str | None]:
    """("MATH", "1020U Calculus II") -> ("MATH 1020U", "Calculus II").

    Returns (course_code, course_title); either may be None ("Not provided").
    If "Code" does not start with a course number, keep what staff wrote as the code
    and leave the title absent, rather than guessing how to split it.
    """
    subject_text, code_text = clean_text(subject), clean_text(code)
    if not subject_text and not code_text:
        return None, None
    match = _COURSE_NUMBER_AND_TITLE.fullmatch(code_text)
    if match:
        course_code = " ".join(p for p in (subject_text, match["number"].upper()) if p)
        return course_code, match["title"] or None
    return " ".join(p for p in (subject_text, code_text) if p), None


def interpret_location(test_room: object, seat_number: object) -> ExamLocation | None:
    """Combine "Test Room" and "Seat Number" into a location, discarding seats.

    Test Room  Seat Number  ->  ExamLocation
    SAS        Room 345         area="SAS",         room="Room 345"
    U Class    Room 12          area="U Class",     room="Room 12"
    SHA 356    Seat 12          area="SHA 356",     room=None   (seat discarded)
    Test Ctr   WS 4             area="Test Center", room=None   (workstation discarded)
    (blank)    Room 345         None                -> row reported as MISSING_TEST_ROOM
    """
    area = clean_text(test_room)
    if not area:
        return None
    match = _ROOM_REFERENCE.fullmatch(clean_text(seat_number))
    room = f"Room {match['room'].upper()}" if match else None
    return ExamLocation(area=area, room=room)
