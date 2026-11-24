"""The synthetic generator must reproduce the real export's quirks AND stay obviously fake."""

from __future__ import annotations

from collections import Counter
from datetime import time
from pathlib import Path

import pytest
from openpyxl import load_workbook

from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    HEADERS,
    SYNTHETIC_ID_MAX,
    SYNTHETIC_ID_MIN,
    TIME_NUMBER_FORMAT,
    UNKNOWN_ROOM,
    build_rows,
    generate,
    main,
)


@pytest.fixture
def workbook_rows(tmp_path: Path) -> list[tuple[object, ...]]:
    path = tmp_path / "synthetic.xlsx"
    generate(path, n_students=25, seed=1)
    sheet = load_workbook(path).active
    assert sheet is not None
    return list(sheet.iter_rows(values_only=True))


# ------------------------------------------------------------- layout quirks
def test_row_one_is_blank_and_headers_are_on_row_two(
    workbook_rows: list[tuple[object, ...]],
) -> None:
    assert all(value is None for value in workbook_rows[0])
    assert workbook_rows[1] == HEADERS


def test_duplicate_test_comment_header_is_reproduced() -> None:
    assert Counter(HEADERS)["Test Comment"] == 2


def test_student_numbers_are_numeric_cells(workbook_rows: list[tuple[object, ...]]) -> None:
    numbers = [row[2] for row in workbook_rows[2:] if row[2] is not None]
    assert numbers and all(isinstance(n, int) for n in numbers)


def test_times_are_time_values_with_real_display_format(tmp_path: Path) -> None:
    path = tmp_path / "t.xlsx"
    generate(path, n_students=3, seed=2, edge_cases=False)
    sheet = load_workbook(path).active
    assert sheet is not None
    cell = sheet["A3"]
    assert isinstance(cell.value, time)
    assert cell.number_format == TIME_NUMBER_FORMAT


# ------------------------------------------------------------- privacy guarantees
def test_all_student_numbers_are_in_reserved_synthetic_range() -> None:
    for row in build_rows(500, seed=3):
        if row.student_number is not None:
            assert SYNTHETIC_ID_MIN <= row.student_number <= SYNTHETIC_ID_MAX
            assert not str(row.student_number).startswith("100")


def test_accommodation_cells_contain_only_the_sentinel() -> None:
    values = {row.accommodation for row in build_rows(500, seed=4)}
    assert values <= {None, ACCOMMODATION_SENTINEL}


# ------------------------------------------------------------- determinism + edge cases
def test_same_seed_gives_identical_rows() -> None:
    assert build_rows(30, seed=7) == build_rows(30, seed=7)


def test_different_seed_gives_different_rows() -> None:
    assert build_rows(30, seed=7) != build_rows(30, seed=8)


def test_edge_cases_are_included_by_default() -> None:
    rows = build_rows(20, seed=5)
    assert any(row.student_number is None for row in rows), "missing student number"
    assert any(row.test_room == UNKNOWN_ROOM for row in rows), "unknown room"
    assert len(rows) != len(set(rows)), "exact duplicate row"
    assert any(row.first_name == "" for row in rows), "blank name"


def test_edge_cases_can_be_disabled() -> None:
    rows = build_rows(20, seed=5, edge_cases=False)
    assert all(row.student_number is not None for row in rows)
    assert len(rows) == len(set(rows))


def test_some_students_have_multiple_exams() -> None:
    counts = Counter(row.student_number for row in build_rows(200, seed=6, edge_cases=False))
    assert max(counts.values()) >= 2


# ------------------------------------------------------------- safety of the CLI / writer
@pytest.mark.parametrize("n", [0, 1, 5001])
def test_student_count_is_bounded(n: int) -> None:
    with pytest.raises(ValueError):
        build_rows(n)


def test_refuses_non_xlsx_output(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        generate(tmp_path / "schedule.csv")


def test_refuses_to_overwrite_without_force(tmp_path: Path) -> None:
    path = tmp_path / "s.xlsx"
    generate(path, n_students=2)
    with pytest.raises(FileExistsError):
        generate(path, n_students=2)
    generate(path, n_students=2, overwrite=True)  # explicit overwrite is allowed


def test_cli_reports_existing_file_cleanly(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "exists.xlsx"
    args = ["--students", "2", "--out", str(out)]
    assert main(args) == 0
    assert main(args) == 2  # refuses, without a traceback
    assert "already exists" in capsys.readouterr().err


def test_cli_writes_file_and_prints_no_row_contents(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "cli.xlsx"
    assert main(["--exam-date", "2026-12-10", "--students", "5", "--out", str(out)]) == 0
    assert out.exists()
    printed = capsys.readouterr().out
    assert "synthetic rows" in printed
    assert "999" not in printed.replace(str(out), "")
