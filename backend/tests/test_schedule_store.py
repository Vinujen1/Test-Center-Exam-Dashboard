"""ScheduleStore: atomic swap, last-known-good fallback, lookups, staff metadata, CLI."""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, date, datetime
from pathlib import Path

import pytest

from app.schedule.__main__ import main as validate_main
from app.schedule.models import NoActiveScheduleError, RejectReason, ScheduleRejectedError
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import build_rows, write_workbook


def _schedule(tmp_path: Path, name: str, seed: int, *, edge_cases: bool = False) -> Path:
    path = tmp_path / name
    write_workbook(build_rows(30, seed=seed, edge_cases=edge_cases), path)
    return path


def _any_student(store: ScheduleStore) -> str:
    assert store.active is not None
    return next(iter(store.active.index))


def test_lookup_before_any_load_is_an_explicit_error() -> None:
    with pytest.raises(NoActiveScheduleError):
        ScheduleStore().lookup("999100001")


def test_load_records_staff_metadata(tmp_path: Path) -> None:
    path = _schedule(tmp_path, "day1.xlsx", seed=1)
    when = datetime(2026, 12, 10, 13, 0, tzinfo=UTC)
    active = ScheduleStore().load(path, exam_date=date(2026, 12, 10), now=when)

    assert active.source_name == "day1.xlsx"  # name only, never the full path
    assert active.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert active.loaded_at == when
    assert active.exam_date == date(2026, 12, 10)
    assert active.summary.students == len(active.index) > 0
    assert active.summary.unmatched_rows == 0


def test_exam_date_is_optional(tmp_path: Path) -> None:
    active = ScheduleStore().load(_schedule(tmp_path, "s.xlsx", seed=1))
    assert active.exam_date is None


def test_lookup_finds_student_from_any_input_shape(tmp_path: Path) -> None:
    store = ScheduleStore()
    store.load(_schedule(tmp_path, "s.xlsx", seed=2))
    student = _any_student(store)
    for typed in (student, f"  {student} ", int(student)):
        record = store.lookup(typed)
        assert record is not None and record.assignments


@pytest.mark.parametrize("typed", ["", "abc", "12345", "999 100 001", None])
def test_lookup_of_invalid_input_returns_none(tmp_path: Path, typed: object) -> None:
    store = ScheduleStore()
    store.load(_schedule(tmp_path, "s.xlsx", seed=2))
    assert store.lookup(typed) is None


def test_unknown_but_valid_student_returns_none(tmp_path: Path) -> None:
    store = ScheduleStore()
    store.load(_schedule(tmp_path, "s.xlsx", seed=2))
    assert store.lookup("100000000") is None  # real-looking prefix never in synthetic data


def test_new_schedule_replaces_old_one(tmp_path: Path) -> None:
    store = ScheduleStore()
    store.load(_schedule(tmp_path, "day1.xlsx", seed=3))
    old_student = _any_student(store)
    store.load(_schedule(tmp_path, "day2.xlsx", seed=4))

    assert store.active is not None and store.active.source_name == "day2.xlsx"
    assert store.lookup(old_student) is None  # day-1 students are gone, not merged


def test_rejected_file_keeps_last_known_good(tmp_path: Path) -> None:
    store = ScheduleStore()
    good = store.load(_schedule(tmp_path, "good.xlsx", seed=5))
    student = _any_student(store)

    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"not a workbook")
    with pytest.raises(ScheduleRejectedError):
        store.load(broken)

    assert store.active is good  # the very same object: nothing was swapped
    assert store.lookup(student) is not None
    assert store.last_failure is not None
    assert store.last_failure.source_name == "broken.xlsx"
    assert store.last_failure.reason is RejectReason.NOT_XLSX


def test_successful_load_clears_previous_failure(tmp_path: Path) -> None:
    store = ScheduleStore()
    with pytest.raises(ScheduleRejectedError):
        store.load(tmp_path / "missing.xlsx")
    assert store.last_failure is not None
    store.load(_schedule(tmp_path, "ok.xlsx", seed=6))
    assert store.last_failure is None


def test_index_is_read_only(tmp_path: Path) -> None:
    store = ScheduleStore()
    active = store.load(_schedule(tmp_path, "s.xlsx", seed=7))
    with pytest.raises(TypeError):
        active.index["999999999"] = active.index[_any_student(store)]  # type: ignore[index]


def test_load_logs_no_student_numbers(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    store = ScheduleStore()
    active = store.load(_schedule(tmp_path, "good.xlsx", seed=8, edge_cases=True))
    assert "Active schedule is now good.xlsx" in caplog.text  # logging did happen
    assert not any(student in caplog.text for student in active.index)


# ------------------------------------------------------------- CLI
def test_cli_accepts_and_prints_counts_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = build_rows(30, seed=9, edge_cases=True)
    path = tmp_path / "s.xlsx"
    write_workbook(rows, path)
    assert validate_main([str(path), "--exam-date", "2026-12-10"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("ACCEPTED")
    assert "missing_student_number" in out
    students = {str(r.student_number) for r in rows if r.student_number is not None}
    assert not any(student in out for student in students)  # counts and codes only


def test_cli_reports_rejection(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = tmp_path / "bad.xlsx"
    path.write_bytes(b"nope")
    assert validate_main([str(path)]) == 1
    out = capsys.readouterr().out
    assert out.startswith("REJECTED") and "not_xlsx" in out
