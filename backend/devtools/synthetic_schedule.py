"""Generate SYNTHETIC exam-schedule workbooks for development and tests.

The layout deliberately mirrors the Test Centre's real export (observed in Phase 0),
so the Phase 2 parser is tested against the same quirks:

* row 1 is blank and the headers are on row 2
* "Student Number" is stored as a NUMBER, not text
* "Code" combines course number and title ("1020U Calculus II")
* two different columns are both titled "Test Comment"
* times are Excel time-of-day values and there is NO date column
  (one workbook = one exam day; the date lives in the publication manifest)
* "Test Room" is often not a map room ("Test Center", "SAS", "U Class")

Privacy guarantees:

* every student number is in the reserved range 999000000-999999999
  (real Ontario Tech numbers begin with 100), so it can never collide with a real student
* names come from a fixed list of obviously fictional placeholders
* accommodation cells contain only a sentinel string, never realistic text

Usage (from backend/):
    python -m devtools.synthetic_schedule --exam-date 2026-12-10
"""

from __future__ import annotations

import argparse
import random
import sys
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, time
from pathlib import Path

from openpyxl import Workbook

HEADERS: tuple[str, ...] = (
    "Begin Time",
    "End Time",
    "Student Number",
    "Student Last Name",
    "Student First Name",
    "Check-IN Time",
    "Check-OUT Time",
    "Course",
    "Code",
    "Test Room",
    "Seat Number",
    "Faculty Name",
    "Class Time",
    "Test Accommodation",
    "Invigilator Comment",
    "Test Comment",
    "Test Comment",
)

SYNTHETIC_ID_MIN = 999_000_000
SYNTHETIC_ID_MAX = 999_999_999
ACCOMMODATION_SENTINEL = "SYNTHETIC-ACCOMMODATION-PLACEHOLDER"
UNKNOWN_ROOM = "ZZZ 999"
TIME_NUMBER_FORMAT = r"[$-409]h:mm\ AM/PM"  # same display format as the real export
MAX_STUDENTS = 5000

FIRST_NAMES = ("Alex", "Jordan", "Sam", "Taylor", "Riley", "Morgan", "Casey", "Jamie", "Quinn")
LAST_NAMES = ("Example", "Sample", "Placeholder", "Fixture", "Mockwell", "Testington", "Demo")
FACULTY = tuple(f"Instructor {letter}" for letter in "ABCDEF")

# Public course-catalogue style entries (subject, "number title").
COURSES = (
    ("MATH", "1020U Calculus II"),
    ("MECE", "2420U Solid Mechanics I"),
    ("BUSI", "3180U Inter. Managerial Accounting"),
    ("MLSC", "3231U Advanced Histotechnology"),
    ("SOFE", "3980U Software Quality"),
    ("CSCI", "2050U Computer Architecture I"),
)

MORNING = (time(9, 0), time(12, 0))
AFTERNOON = (time(14, 0), time(17, 0))
SESSIONS = (MORNING, (time(12, 0), time(13, 30)), AFTERNOON, (time(15, 30), time(18, 0)))

# (Test Room, Seat Number template) shapes seen in the real export.
# Which physical room each one means is UNVERIFIED and resolved in Phase 5.
LOCATIONS = (
    ("SHA 356", "Seat {n}"),
    ("Test Center", "Room {n}"),
    ("Test Center", "WS {n}"),
    ("SAS", "Room 345"),
    ("U Class", "Seat {n}"),
    ("U Class", "Room {n}"),
)


@dataclass(frozen=True)
class SyntheticRow:
    begin: time
    end: time
    student_number: int | None
    last_name: str
    first_name: str
    subject: str
    code_title: str
    test_room: str
    seat: str
    faculty: str
    accommodation: str | None


def _exam_row(
    rng: random.Random,
    student_number: int | None,
    first_name: str,
    last_name: str,
    session: tuple[time, time],
    course: tuple[str, str] | None = None,
) -> SyntheticRow:
    subject, code_title = course or rng.choice(COURSES)
    room, seat_template = rng.choice(LOCATIONS)
    return SyntheticRow(
        begin=session[0],
        end=session[1],
        student_number=student_number,
        last_name=last_name,
        first_name=first_name,
        subject=subject,
        code_title=code_title,
        test_room=room,
        seat=seat_template.format(n=rng.randint(1, 30)),
        faculty=rng.choice(FACULTY),
        accommodation=ACCOMMODATION_SENTINEL if rng.random() < 0.3 else None,
    )


def _edge_case_rows(rng: random.Random, normal_rows: Sequence[SyntheticRow]) -> list[SyntheticRow]:
    """Deliberately problematic rows the Phase 2 validator must detect."""
    first = normal_rows[0]
    second = normal_rows[1]
    return [
        # 1. exact duplicate of an existing row
        first,
        # 2. conflict: same student, overlapping time, different room
        replace(second, test_room="Test Center", seat="Room 2"),
        # 3. missing student number
        _exam_row(rng, None, "Riley", "Placeholder", MORNING),
        # 4. room that does not exist on any map
        replace(
            _exam_row(rng, SYNTHETIC_ID_MAX, "Quinn", "Fixture", AFTERNOON),
            test_room=UNKNOWN_ROOM,
            seat="Seat 1",
        ),
        # 5. blank name
        _exam_row(rng, SYNTHETIC_ID_MAX - 1, "", "", MORNING),
    ]


def build_rows(
    n_students: int = 40, *, seed: int = 4110, edge_cases: bool = True
) -> list[SyntheticRow]:
    """Build deterministic synthetic rows. Same seed -> identical output."""
    if not 2 <= n_students <= MAX_STUDENTS:
        raise ValueError(f"n_students must be between 2 and {MAX_STUDENTS}")

    rng = random.Random(seed)
    # Leave the top two IDs free for the edge-case rows.
    student_numbers = rng.sample(range(SYNTHETIC_ID_MIN, SYNTHETIC_ID_MAX - 1), n_students)

    rows: list[SyntheticRow] = []
    for student_number in student_numbers:
        first, last = rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES)
        # ~15% of students sit two (non-overlapping) exams on the same day.
        sessions = [MORNING, AFTERNOON] if rng.random() < 0.15 else [rng.choice(SESSIONS)]
        # A student never writes the same course twice in one day: distinct courses.
        courses = rng.sample(COURSES, len(sessions))
        rows.extend(
            _exam_row(rng, student_number, first, last, s, c)
            for s, c in zip(sessions, courses, strict=True)
        )

    if edge_cases:
        rows.extend(_edge_case_rows(rng, rows))
    return rows


def write_workbook(rows: Sequence[SyntheticRow], path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None  # a new Workbook always has one sheet  # noqa: S101
    sheet.title = "Sheet1"

    sheet.append([])  # row 1 intentionally blank, like the real export
    sheet.append(list(HEADERS))
    for row in rows:
        sheet.append(
            [
                row.begin,
                row.end,
                row.student_number,  # numeric on purpose: reproduces the real quirk
                row.last_name,
                row.first_name,
                None,
                None,
                row.subject,
                row.code_title,
                row.test_room,
                row.seat,
                row.faculty,
                row.begin,  # "Class Time" duplicates Begin Time in the real export
                row.accommodation,
                None,
                None,
                None,
            ]
        )
        for column in ("A", "B", "M"):
            sheet[f"{column}{sheet.max_row}"].number_format = TIME_NUMBER_FORMAT

    workbook.save(path)


def generate(
    path: Path,
    *,
    n_students: int = 40,
    seed: int = 4110,
    edge_cases: bool = True,
    overwrite: bool = False,
) -> int:
    """Write a synthetic workbook to ``path``. Returns the number of data rows."""
    if path.suffix.lower() != ".xlsx":
        raise ValueError("output file must have a .xlsx extension")
    if path.exists() and not overwrite:
        raise FileExistsError(f"{path.name} already exists; pass overwrite=True / --force")

    rows = build_rows(n_students, seed=seed, edge_cases=edge_cases)
    path.parent.mkdir(parents=True, exist_ok=True)
    write_workbook(rows, path)
    return len(rows)


def _default_output(exam_date: date) -> Path:
    project_root = Path(__file__).resolve().parents[2]
    return project_root / "data" / "incoming" / f"synthetic-schedule-{exam_date.isoformat()}.xlsx"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a SYNTHETIC exam schedule workbook.")
    parser.add_argument(
        "--exam-date",
        type=date.fromisoformat,
        default=date.today(),
        help="exam day this file represents (YYYY-MM-DD); used in the file name",
    )
    parser.add_argument("--students", type=int, default=40)
    parser.add_argument("--seed", type=int, default=4110)
    parser.add_argument("--no-edge-cases", action="store_true")
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--force", action="store_true", help="overwrite an existing file")
    args = parser.parse_args(argv)

    out: Path = args.out or _default_output(args.exam_date)
    try:
        count = generate(
            out,
            n_students=args.students,
            seed=args.seed,
            edge_cases=not args.no_edge_cases,
            overwrite=args.force,
        )
    except (FileExistsError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    # Print only counts and the path: no row contents, even synthetic ones.
    print(f"Wrote {count} synthetic rows to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
