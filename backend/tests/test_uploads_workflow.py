"""The single-folder workflow: workbooks copied into data/uploads/ become TODAY's schedule.

Everything here is real except time: the importer (UploadsImporter), the publishing
pipeline, and a real kiosk side (PublicationWatcher + ScheduleStore, queried by lookups
exactly as POST /api/v1/lookup does) share one temporary data folder. The local date
("today") and the copy-settle clock are injected so midnight, restarts and retries are
deterministic. The live HTTP end-to-end test is in test_uploads_live_server.py.

SYNTHETIC student numbers only (999xxxxxx).
"""

from __future__ import annotations

import io
import json
import logging
import os
import socket
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.main import create_app
from app.publishing import uploads as uploads_module
from app.publishing.autoimport import DatedImporter
from app.publishing.models import UploadEntry
from app.publishing.service import PublishingService
from app.publishing.uploads import (
    LOCKED_ATTENTION_SECONDS,
    MAX_ATTEMPTS,
    UploadsImporter,
    UploadStatus,
    display_name,
)
from app.publishing.watcher import PublicationWatcher
from app.schedule.models import NoActiveScheduleError
from app.schedule.parser import read_schedule_bytes
from app.schedule.store import ScheduleStore
from tests.conftest import KIOSK_ORIGIN, make_settings
from tests.test_auto_import import ADMIN, HEADERS, Clock, Row, Today, row, workbook

ANA, BEN, CAL = "999300101", "999300102", "999300103"
DAY = date(2026, 12, 10)

A_MATH = row(ANA, 9, 12, "MATH", "1020U Calculus II", "SHA 361")
B_PHYS = row(BEN, 13, 15, "PHYS", "1010U Physics I", "SHA 356")
C_CHEM = row(CAL, 16, 18, "CHEM", "1800U Chemistry", "SHA 361")
MATH_ANA = [("MATH 1020U", "09:00", "SHA 361")]


def workbook_by(faculty: str, rows: list[Row]) -> bytes:
    """Same records, different bytes (a column the kiosk never shows differs)."""
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    sheet.append([])
    sheet.append(list(HEADERS))
    for begin, end, student, course, code, room in rows:
        sheet.append([begin, end, float(student), course, code, room, faculty])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


class WallClock:
    """The UTC clock for ledger times and retry back-off (advanced by tests)."""

    def __init__(self) -> None:
        self.now = datetime(2026, 12, 10, 14, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


class Site:
    """data/ + the uploads importer + the kiosk's schedule, as on the Test Centre PC."""

    def __init__(self, data_dir: Path, today: Today) -> None:
        self.data_dir = data_dir
        self.uploads = data_dir / "uploads"
        self.today = today
        self.settle = Clock()
        self.wall = WallClock()
        self.svc = PublishingService(data_dir)
        self.restart()

    def restart(self) -> None:
        """The kiosk process stops and starts again: memory is lost, files remain."""
        self.store = ScheduleStore()
        self.watcher = PublicationWatcher(self.svc, self.store, interval=1, today=self.today)
        self.watcher.sync_once()
        self.importer = UploadsImporter(
            self.svc,
            settle_seconds=3,
            monotonic=self.settle,
            clock=self.wall,
            today=self.today,
            verifier=lambda v, rows: self.watcher.confirm_serving(
                v, rows, attempts=2, delay=0, sleep=lambda _: None
            ),
        )

    # ---------------------------------------------------------------- staff actions
    def put(self, name: str, data: bytes, *, mtime: float | None = None) -> Path:
        self.uploads.mkdir(parents=True, exist_ok=True)
        path = self.uploads / name
        path.write_bytes(data)
        if mtime is not None:  # File Explorer keeps the source file's timestamp
            os.utime(path, (mtime, mtime))
        return path

    def scan(self) -> list[UploadEntry]:
        """The first scan notices a new copy; after the settle time the next imports it."""
        self.importer.scan_once()
        self.settle.now += 10
        return self.importer.scan_once()

    def copy_in(self, name: str, data: bytes, *, mtime: float | None = None) -> UploadEntry:
        self.put(name, data, mtime=mtime)
        self.scan()
        return self.entry(name)

    def entry(self, name: str) -> UploadEntry:
        return self.importer.load_ledger().entries[uploads_module.name_key(name)]

    # ---------------------------------------------------------------- student side
    def lookup(self, student: str) -> list[tuple[str | None, str | None, str | None]] | None:
        """(course, start, room area) per exam; None when not found or nothing is served."""
        self.watcher.sync_once()
        try:
            record = self.store.lookup(student)
        except NoActiveScheduleError:
            return None
        if record is None:
            return None
        return [
            (
                a.course_code,
                a.start.strftime("%H:%M") if a.start else None,
                a.location.area if a.location else None,
            )
            for a in record.assignments
        ]

    def versions(self) -> int:
        return len([v for v in self.svc.list_versions() if not isinstance(v, str)])

    def status_text(self) -> str:
        return (self.uploads / "IMPORT-STATUS.txt").read_text(encoding="utf-8")


@pytest.fixture
def today() -> Today:
    return Today(DAY)


@pytest.fixture
def site(tmp_path: Path, today: Today) -> Site:
    return Site(tmp_path / "data", today)


# ===================================================================== happy path
def test_new_workbook_is_imported_published_loaded_and_verified(site: Site) -> None:
    entry = site.copy_in("morning-exams.xlsx", workbook([A_MATH, B_PHYS]))
    assert entry.status == UploadStatus.PUBLISHED
    assert (entry.kiosk_loaded, entry.kiosk_verified) == (True, True)
    assert entry.exam_date == DAY and entry.detail == "added:2,duplicates:0"
    assert site.lookup(ANA) == MATH_ANA
    assert site.lookup(BEN) == [("PHYS 1010U", "13:00", "SHA 356")]
    pointer = site.svc.read_active_pointer()
    assert pointer is not None and pointer.exam_date == DAY
    assert site.watcher.loaded_version == entry.version_id
    assert "OK - imported for 2026-12-10" in site.status_text()


def test_a_second_workbook_is_added_without_a_restart(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    entry = site.copy_in("afternoon.xlsx", workbook([B_PHYS, C_CHEM]))
    assert entry.status == UploadStatus.PUBLISHED
    for student in (ANA, BEN, CAL):  # earlier students are preserved
        assert site.lookup(student) is not None
    assert site.versions() == 2


def test_several_workbooks_copied_together(site: Site) -> None:
    site.put("a.xlsx", workbook([A_MATH]))
    site.put("b.xlsx", workbook([B_PHYS]))
    site.put("c.xlsx", workbook([C_CHEM]))
    site.scan()
    statuses = {site.entry(n).status for n in ("a.xlsx", "b.xlsx", "c.xlsx")}
    assert statuses == {UploadStatus.PUBLISHED}
    assert all(site.lookup(s) for s in (ANA, BEN, CAL))


def test_nothing_happens_until_the_copy_has_settled(site: Site) -> None:
    site.put("morning.xlsx", workbook([A_MATH]))
    site.importer.scan_once()  # seen for the first time
    assert site.entry("morning.xlsx").status == UploadStatus.DETECTED
    assert "Waiting a few seconds" in site.status_text()
    site.settle.now += 1  # not settled yet (3 s)
    site.importer.scan_once()
    assert site.versions() == 0
    site.settle.now += 5
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


# ===================================================================== duplicates
def test_unchanged_file_is_never_imported_twice(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    for _ in range(3):
        site.scan()
    assert site.versions() == 1
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


def test_same_bytes_copied_again_with_a_new_timestamp(site: Site) -> None:
    data = workbook([A_MATH])
    site.copy_in("morning.xlsx", data, mtime=1_700_000_000)
    entry = site.copy_in("morning.xlsx", data, mtime=1_700_000_500)
    assert entry.status == UploadStatus.PUBLISHED and entry.kiosk_verified
    assert site.versions() == 1


def test_duplicate_records_in_another_file_change_nothing(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH, B_PHYS]))
    entry = site.copy_in("copy of morning.xlsx", workbook([A_MATH]))
    assert entry.status == UploadStatus.NO_NEW_RECORDS and entry.detail == "duplicates:1"
    assert site.versions() == 1
    assert "Already imported" in site.status_text()


def test_partly_duplicate_file_adds_only_the_new_records(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    entry = site.copy_in("more.xlsx", workbook([A_MATH, B_PHYS]))
    assert entry.status == UploadStatus.PUBLISHED and entry.detail == "added:1,duplicates:1"
    assert site.lookup(ANA) == MATH_ANA  # exactly one exam: no duplicate record


# ===================================================================== conflicts and corrections
def test_conflicting_workbook_is_rejected_and_the_schedule_is_unchanged(site: Site) -> None:
    first = site.copy_in("morning.xlsx", workbook([A_MATH]))
    moved = row(ANA, 9, 12, "MATH", "1020U Calculus II", "SHA 356")  # another room
    entry = site.copy_in("late.xlsx", workbook([moved, B_PHYS]))
    assert entry.status == UploadStatus.CONFLICT and entry.detail == "changed_record:1"
    assert site.lookup(ANA) == MATH_ANA  # still the published room
    assert site.lookup(BEN) is None  # the WHOLE file was rejected
    pointer = site.svc.read_active_pointer()
    assert pointer is not None and pointer.version_id == first.version_id
    assert "REJECTED" in site.status_text() and "Nothing was changed" in site.status_text()


def test_overlapping_exam_is_rejected(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    overlap = row(ANA, 10, 11, "CHEM", "1800U Chemistry", "SHA 361")
    assert site.copy_in("x.xlsx", workbook([overlap])).status == UploadStatus.CONFLICT


def test_conflict_inside_one_workbook_is_rejected(site: Site) -> None:
    twice = row(ANA, 13, 16, "MATH", "1020U Calculus II", "SHA 361")
    entry = site.copy_in("x.xlsx", workbook([A_MATH, twice]))
    assert entry.status == UploadStatus.CONFLICT and entry.detail.startswith("in_file:")
    assert site.versions() == 0


def test_corrected_copy_that_adds_a_student_is_applied(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]), mtime=1_700_000_000)
    entry = site.copy_in("morning.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_700_000_100)
    assert entry.status == UploadStatus.PUBLISHED and entry.detail == "added:1,duplicates:1"
    assert site.lookup(BEN) is not None


def test_corrected_copy_that_changes_a_record_is_rejected(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]), mtime=1_700_000_000)
    moved = row(ANA, 13, 16, "MATH", "1020U Calculus II", "SHA 361")
    entry = site.copy_in("morning.xlsx", workbook([moved]), mtime=1_700_000_100)
    assert entry.status == UploadStatus.CONFLICT
    assert site.lookup(ANA) == MATH_ANA  # never silently overwritten


def test_corrected_copy_that_drops_a_record_is_rejected(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_700_000_000)
    entry = site.copy_in("morning.xlsx", workbook([A_MATH]), mtime=1_700_000_100)
    assert entry.status == UploadStatus.CONFLICT and entry.detail == "removed_record:1"
    assert site.lookup(BEN) is not None  # the record stays, and staff are told why


def test_putting_back_the_original_after_a_rejected_correction(site: Site) -> None:
    original = workbook([A_MATH])
    site.copy_in("morning.xlsx", original, mtime=1_700_000_000)
    moved = row(ANA, 13, 16, "MATH", "1020U Calculus II", "SHA 361")
    site.copy_in("morning.xlsx", workbook([moved]), mtime=1_700_000_100)
    entry = site.copy_in("morning.xlsx", original, mtime=1_700_000_000)
    assert entry.status == UploadStatus.PUBLISHED and site.versions() == 1


def test_removing_a_file_never_removes_its_students(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    (site.uploads / "morning.xlsx").unlink()
    site.scan()
    assert site.entry("morning.xlsx").missing
    assert site.lookup(ANA) == MATH_ANA
    assert "removed from this folder" in site.status_text()


def test_putting_a_removed_file_back_unchanged_does_not_reimport(site: Site) -> None:
    data = workbook([A_MATH])
    site.copy_in("morning.xlsx", data, mtime=1_700_000_000)
    (site.uploads / "morning.xlsx").unlink()
    site.scan()
    entry = site.copy_in("morning.xlsx", data, mtime=1_700_000_000)
    assert not entry.missing and entry.status == UploadStatus.PUBLISHED
    assert site.versions() == 1


# ===================================================================== invalid files
@pytest.mark.parametrize(
    ("data", "code"), [(b"this is not a workbook", "not_xlsx"), (b"", "not_xlsx")]
)
def test_invalid_file_is_rejected_and_later_files_still_import(
    site: Site, data: bytes, code: str
) -> None:
    entry = site.copy_in("broken.xlsx", data)
    assert entry.status == UploadStatus.REJECTED and entry.detail == code
    assert site.copy_in("good.xlsx", workbook([A_MATH])).status == UploadStatus.PUBLISHED
    assert "REJECTED" in site.status_text()


def test_workbook_without_the_expected_headings_is_rejected(site: Site) -> None:
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    sheet.append(["Name", "Favourite colour"])
    sheet.append(["Someone", "blue"])
    buffer = io.BytesIO()
    wb.save(buffer)
    entry = site.copy_in("other.xlsx", buffer.getvalue())
    assert entry.status == UploadStatus.REJECTED
    assert site.versions() == 0


def test_lock_files_hidden_files_and_other_types_are_ignored(site: Site) -> None:
    site.put("~$morning.xlsx", b"excel owner file")
    site.put(".hidden.xlsx", workbook([A_MATH]))
    site.put("notes.txt", b"hello")
    site.put("old.xls", b"old format")
    site.scan()
    assert site.importer.load_ledger().entries == {}
    assert site.versions() == 0


def test_partial_copy_is_not_imported_and_the_finished_copy_is(site: Site) -> None:
    data = workbook([A_MATH])
    path = site.put("morning.xlsx", data[: len(data) // 2])
    site.importer.scan_once()
    path.write_bytes(data)  # the copy finished: the size changed, so it settles again
    site.importer.scan_once()
    assert site.versions() == 0
    site.settle.now += 10
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


def test_copy_left_truncated_is_rejected_then_imported_when_completed(site: Site) -> None:
    data = workbook([A_MATH])
    site.copy_in("morning.xlsx", data[: len(data) // 2], mtime=1_700_000_000)
    assert site.entry("morning.xlsx").status == UploadStatus.REJECTED
    entry = site.copy_in("morning.xlsx", data, mtime=1_700_000_100)
    assert entry.status == UploadStatus.PUBLISHED


# ===================================================================== Windows file access
def _locked(monkeypatch: pytest.MonkeyPatch, file_name: str) -> list[bool]:
    """Reads of one upload fail like a Windows sharing violation while flag[0] is True."""
    flag = [True]
    real = read_schedule_bytes

    def fake(path: Path) -> bytes:
        if flag[0] and Path(path).name == file_name:
            raise PermissionError(13, "The process cannot access the file")
        return real(path)

    monkeypatch.setattr(uploads_module, "read_schedule_bytes", fake)
    return flag


def test_file_open_in_excel_waits_then_imports(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    flag = _locked(monkeypatch, "morning.xlsx")
    entry = site.copy_in("morning.xlsx", workbook([A_MATH]))
    assert entry.status == UploadStatus.WAITING and entry.detail == "file_in_use"
    flag[0] = False
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


def test_long_lock_is_reported_and_never_blocks_other_files(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    flag = _locked(monkeypatch, "morning.xlsx")
    site.put("morning.xlsx", workbook([A_MATH]))
    site.put("other.xlsx", workbook([B_PHYS]))
    site.scan()
    site.settle.now += LOCKED_ATTENTION_SECONDS + 1
    site.importer.scan_once()
    assert site.entry("morning.xlsx").detail == "file_in_use_long"
    assert site.entry("other.xlsx").status == UploadStatus.PUBLISHED
    assert "ACTION NEEDED" in site.status_text()
    flag[0] = False
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


@pytest.mark.skipif(os.name != "nt", reason="a real Windows sharing violation")
def test_real_windows_exclusive_lock(site: Site) -> None:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.restype = wintypes.HANDLE
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    path = site.put("morning.xlsx", workbook([A_MATH]))
    generic_read, no_sharing, open_existing = 0x80000000, 0, 3
    handle = kernel32.CreateFileW(str(path), generic_read, no_sharing, None, open_existing, 0, None)
    assert handle not in (None, wintypes.HANDLE(-1).value)
    try:
        site.scan()
        assert site.entry("morning.xlsx").status == UploadStatus.WAITING
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


def _flaky_publish(monkeypatch: pytest.MonkeyPatch, failures: int) -> list[int]:
    """The publication fails like a Windows rename blocked by antivirus `failures` times."""
    calls = [0]
    real = DatedImporter.import_file

    def flaky(self: DatedImporter, *args: Any, **kwargs: Any) -> Any:
        calls[0] += 1
        if calls[0] <= failures:
            raise PermissionError(5, "Access is denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(DatedImporter, "import_file", flaky)
    return calls


def test_temporary_publish_failure_is_retried_with_backoff(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    _flaky_publish(monkeypatch, failures=2)
    entry = site.copy_in("morning.xlsx", workbook([A_MATH]))
    assert entry.status == UploadStatus.RETRYING and entry.attempts == 1
    assert "Trying again automatically" in site.status_text()
    site.scan()  # the back-off has not passed: nothing happens
    assert site.entry("morning.xlsx").attempts == 1
    for _ in range(2):
        site.wall.now += timedelta(minutes=5)
        site.importer.scan_once()
    entry = site.entry("morning.xlsx")
    assert entry.status == UploadStatus.PUBLISHED and entry.kiosk_verified
    assert site.versions() == 1  # retries never duplicate a publication
    assert site.lookup(ANA) == MATH_ANA


def test_permanent_failure_stops_after_bounded_attempts(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = _flaky_publish(monkeypatch, failures=1000)
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    for _ in range(MAX_ATTEMPTS + 3):
        site.wall.now += timedelta(minutes=10)
        site.importer.scan_once()
    entry = site.entry("morning.xlsx")
    assert entry.status == UploadStatus.FAILED and entry.detail == "gave_up:PermissionError"
    assert calls[0] == MAX_ATTEMPTS  # not retried forever
    assert "FAILED after" in site.status_text()
    monkeypatch.undo()
    assert site.copy_in("next.xlsx", workbook([B_PHYS])).status == UploadStatus.PUBLISHED


def test_a_busy_import_lock_just_waits_for_the_next_scan(site: Site) -> None:
    lock = site.svc.paths.import_lock
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_text("{}", encoding="utf-8")  # the staff portal's importer is scanning
    site.put("morning.xlsx", workbook([A_MATH]))
    assert site.scan() == []
    lock.unlink()
    site.scan()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


# ===================================================================== restarts and crashes
def test_restart_keeps_everything_and_reimports_nothing(site: Site) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    site.restart()
    site.scan()
    site.scan()
    assert site.versions() == 1
    assert site.lookup(ANA) == MATH_ANA
    assert site.copy_in("more.xlsx", workbook([B_PHYS])).status == UploadStatus.PUBLISHED


class Crash(BaseException):
    """The process is killed (not an ordinary error: nothing catches it)."""


def _crash(monkeypatch: pytest.MonkeyPatch, *, after_publish: bool) -> None:
    real = DatedImporter.import_file

    def crashing(self: DatedImporter, *args: Any, **kwargs: Any) -> Any:
        if after_publish:
            real(self, *args, **kwargs)
        raise Crash

    monkeypatch.setattr(DatedImporter, "import_file", crashing)


def test_crash_after_publishing_is_recovered_without_duplicates(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.put("morning.xlsx", workbook([A_MATH]))
    _crash(monkeypatch, after_publish=True)
    with pytest.raises(Crash):
        site.scan()
    assert site.entry("morning.xlsx").status == UploadStatus.PROCESSING  # write-ahead
    assert not site.svc.paths.import_lock.exists()  # the lock was released
    monkeypatch.undo()
    site.restart()
    site.scan()
    entry = site.entry("morning.xlsx")
    assert entry.status == UploadStatus.PUBLISHED and entry.detail == "recovered"
    assert entry.kiosk_verified
    assert site.versions() == 1


def test_crash_before_publishing_resumes_the_import(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.put("morning.xlsx", workbook([A_MATH]))
    _crash(monkeypatch, after_publish=False)
    with pytest.raises(Crash):
        site.scan()
    monkeypatch.undo()
    site.restart()
    site.scan()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED
    assert site.versions() == 1


ON_DAY = datetime(2026, 12, 10, 8, 30).timestamp()  # local time, on DAY
DAY_BEFORE = datetime(2026, 12, 9, 8, 30).timestamp()


def test_damaged_ledger_is_kept_and_importing_continues(site: Site) -> None:
    site.svc.paths.publish.mkdir(parents=True, exist_ok=True)
    site.svc.paths.uploads_ledger.write_text("{ not json", encoding="utf-8")
    entry = site.copy_in("morning.xlsx", workbook([A_MATH]), mtime=ON_DAY)
    assert entry.status == UploadStatus.PUBLISHED
    kept = list(site.svc.paths.publish.glob("uploads-ledger.damaged-*.json"))
    assert [p.read_text(encoding="utf-8") for p in kept] == ["{ not json"]  # for IT


def test_damaged_ledger_never_moves_an_earlier_days_workbook_to_today(
    site: Site, today: Today
) -> None:
    site.copy_in("monday.xlsx", workbook([A_MATH]), mtime=DAY_BEFORE)  # imported on DAY
    today.value = DAY + timedelta(days=1)
    site.svc.paths.uploads_ledger.write_text("{ damaged", encoding="utf-8")
    site.restart()
    site.put("tuesday.xlsx", workbook([B_PHYS]), mtime=datetime(2026, 12, 11, 8).timestamp())
    site.scan()
    old = site.entry("monday.xlsx")
    assert old.status == UploadStatus.FAILED and old.detail == "ledger_lost_old_file"
    assert site.entry("tuesday.xlsx").status == UploadStatus.PUBLISHED
    assert site.lookup(ANA) is None and site.lookup(BEN) is not None
    assert "import record was lost" in site.status_text()
    # Staff confirm it is for today by saving it again: then it is imported.
    entry = site.copy_in(
        "monday.xlsx", workbook([A_MATH]), mtime=datetime(2026, 12, 11, 9).timestamp()
    )
    assert entry.status == UploadStatus.PUBLISHED and entry.exam_date == DAY + timedelta(days=1)


# ===================================================================== dates and midnight
def test_midnight_withdraws_yesterday_and_never_reimports_its_files(
    site: Site, today: Today
) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    today.value = DAY + timedelta(days=1)
    site.scan()
    site.scan()
    assert site.lookup(ANA) is None  # yesterday's students are not served today
    assert site.versions() == 1  # yesterday's file was NOT imported into today
    assert site.entry("morning.xlsx").exam_date == DAY
    entry = site.copy_in("tuesday.xlsx", workbook([B_PHYS]))
    assert entry.exam_date == DAY + timedelta(days=1)
    assert site.lookup(BEN) is not None and site.lookup(ANA) is None


def test_restart_after_midnight_does_not_move_yesterdays_files(site: Site, today: Today) -> None:
    site.copy_in("morning.xlsx", workbook([A_MATH]))
    site.copy_in("bad.xlsx", workbook([row(ANA, 10, 11, "X", "1U Y", "SHA 361")]))
    today.value = DAY + timedelta(days=1)
    site.restart()
    site.scan()
    assert site.versions() == 1
    assert site.lookup(ANA) is None


def test_yesterdays_workbook_opened_and_saved_again_is_not_imported_today(
    site: Site, today: Today
) -> None:
    site.copy_in("morning.xlsx", workbook_by("Instructor X", [A_MATH]), mtime=1_700_000_000)
    today.value = DAY + timedelta(days=1)
    # Saved again: different bytes and timestamp, the SAME records.
    resaved = workbook_by("Instructor Y", [A_MATH])
    entry = site.copy_in("morning.xlsx", resaved, mtime=1_700_090_000)
    assert entry.status == UploadStatus.PUBLISHED and entry.exam_date == DAY
    assert site.versions() == 1
    assert site.lookup(ANA) is None


def test_a_name_reused_the_next_day_with_new_students_is_todays_workbook(
    site: Site, today: Today
) -> None:
    site.copy_in("exams.xlsx", workbook([A_MATH]), mtime=1_700_000_000)
    today.value = DAY + timedelta(days=1)
    entry = site.copy_in("exams.xlsx", workbook([B_PHYS]), mtime=1_700_090_000)
    assert entry.status == UploadStatus.PUBLISHED
    assert entry.exam_date == DAY + timedelta(days=1)
    assert site.lookup(BEN) is not None and site.lookup(ANA) is None


def test_file_not_imported_before_its_day_ended_is_reported_not_moved(
    site: Site, today: Today, monkeypatch: pytest.MonkeyPatch
) -> None:
    flag = _locked(monkeypatch, "late.xlsx")
    site.copy_in("late.xlsx", workbook([A_MATH]))
    assert site.entry("late.xlsx").status == UploadStatus.WAITING
    today.value = DAY + timedelta(days=1)
    flag[0] = False
    site.scan()
    entry = site.entry("late.xlsx")
    assert entry.status == UploadStatus.FAILED and entry.detail == "not_imported_before_day_ended"
    assert site.versions() == 0
    assert "NOT IMPORTED" in site.status_text()


def test_crash_after_publishing_late_yesterday_is_recognised_today(
    site: Site, today: Today, monkeypatch: pytest.MonkeyPatch
) -> None:
    site.put("morning.xlsx", workbook([A_MATH]))
    _crash(monkeypatch, after_publish=True)
    with pytest.raises(Crash):
        site.scan()
    monkeypatch.undo()
    today.value = DAY + timedelta(days=1)
    site.restart()
    site.scan()
    entry = site.entry("morning.xlsx")
    assert entry.status == UploadStatus.PUBLISHED and entry.detail == "recovered"
    assert entry.exam_date == DAY and site.versions() == 1
    assert site.lookup(ANA) is None


def test_a_future_dated_schedule_is_kept_and_combined_on_its_day(site: Site, today: Today) -> None:
    # The advanced dated-folder workflow stored DAY's schedule the day before.
    today.value = DAY - timedelta(days=1)
    stored = DatedImporter(site.svc, today=today).import_file(DAY, "d.xlsx", workbook([A_MATH]))
    assert stored.outcome.value == "scheduled"
    today.value = DAY
    entry = site.copy_in("walk-ins.xlsx", workbook([B_PHYS]))
    assert entry.status == UploadStatus.PUBLISHED
    assert site.lookup(ANA) == MATH_ANA and site.lookup(BEN) is not None


# ===================================================================== rollback
def test_rollback_is_respected_and_later_uploads_build_on_it(site: Site) -> None:
    first = site.copy_in("morning.xlsx", workbook([A_MATH]))
    site.copy_in("afternoon.xlsx", workbook([B_PHYS]))
    assert first.version_id is not None
    site.svc.rollback(first.version_id, ADMIN, "afternoon file was wrong")
    assert site.lookup(BEN) is None
    site.scan()  # the unchanged afternoon file is NOT re-imported over the rollback
    assert site.lookup(BEN) is None
    site.copy_in("evening.xlsx", workbook([C_CHEM]))
    assert site.lookup(ANA) is not None and site.lookup(CAL) is not None
    assert site.lookup(BEN) is None


def test_kiosk_that_cannot_confirm_is_reported_and_rechecked(site: Site) -> None:
    confirmed = [False]
    real = site.watcher.confirm_serving
    site.importer._verifier = lambda v, rows: (  # noqa: SLF001 - simulate a slow kiosk
        real(v, rows, attempts=1, delay=0) if confirmed[0] else (False, False)
    )
    entry = site.copy_in("morning.xlsx", workbook([A_MATH]))
    assert entry.status == UploadStatus.UNCONFIRMED
    assert not entry.kiosk_loaded and not entry.kiosk_verified
    assert "has not confirmed it yet" in site.status_text()
    confirmed[0] = True
    site.wall.now += timedelta(minutes=1)
    site.importer.scan_once()
    assert site.entry("morning.xlsx").status == UploadStatus.PUBLISHED


# ===================================================================== privacy and offline
def test_no_student_number_in_ledger_history_status_logs_or_audit(
    site: Site, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    site.copy_in(f"Student_{ANA}_exam.xlsx", workbook([A_MATH, B_PHYS]))
    site.copy_in("conflict.xlsx", workbook([row(ANA, 9, 12, "MATH", "1020U Calculus II", "X 1")]))
    texts = {
        "ledger": site.svc.paths.uploads_ledger.read_text(encoding="utf-8"),
        "history": site.svc.paths.import_history.read_text(encoding="utf-8"),
        "audit": site.svc.paths.audit.read_text(encoding="utf-8"),
        "status": site.status_text(),
        "logs": caplog.text,
    }
    for where, text in texts.items():
        for student in (ANA, BEN):
            assert student not in text, f"student number found in {where}"
    assert "Student_[number]_exam.xlsx" in texts["status"]


def test_display_name_masks_long_numbers() -> None:
    assert display_name("Student_100870390_Dec05.xlsx") == "Student_[number]_Dec05.xlsx"
    assert display_name("2026-12-05 morning.xlsx") == "2026-12-05 morning.xlsx"


def test_works_with_no_network_at_all(site: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    def offline(*_: object, **__: object) -> None:
        raise OSError("network is unreachable (test: no internet)")

    monkeypatch.setattr(socket, "create_connection", offline)
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket.socket, "connect", offline)
    assert site.copy_in("morning.xlsx", workbook([A_MATH])).status == UploadStatus.PUBLISHED
    assert site.lookup(ANA) == MATH_ANA


# ===================================================================== staff portal + kiosk app
def test_uploads_appear_in_the_staff_portal_import_list(site: Site) -> None:
    site.copy_in(f"S_{BEN}.xlsx", workbook([A_MATH]))
    [item] = site.svc.import_status()
    assert item["file"] == "uploads\\S_[number].xlsx"
    assert item["status"] == "published" and item["exam_date"] == "2026-12-10"


@pytest.fixture
def kiosk(tmp_path: Path, today: Today) -> Iterator[TestClient]:
    """The REAL kiosk app, with its own background uploads importer and poller."""
    settings = make_settings(
        data_dir=tmp_path / "data",
        uploads_auto_import=True,
        import_poll_seconds=0.5,
        import_settle_seconds=0.5,
        publish_poll_seconds=1,
        lookup_max_requests=600,
        frontend_dist=tmp_path / "no-frontend",
    )
    with TestClient(create_app(settings, today=today), base_url=KIOSK_ORIGIN) as client:
        yield client


def _wait_for(client: TestClient, student: str, timeout: float = 15.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        response = client.post("/api/v1/lookup", json={"student_number": student})
        body = response.json()
        if body.get("status") == "found" or time.monotonic() > deadline:
            return {"http": response.status_code, **body}
        time.sleep(0.25)


def test_running_kiosk_imports_by_itself_and_answers_lookups(
    kiosk: TestClient, tmp_path: Path
) -> None:
    uploads = tmp_path / "data" / "uploads"
    assert uploads.is_dir()  # created at start-up, ready for staff
    (uploads / "morning.xlsx").write_bytes(workbook([A_MATH]))
    found = _wait_for(kiosk, ANA)
    assert found["http"] == 200 and found["status"] == "found"
    [exam] = found["exams"]
    assert (exam["course_code"], exam["start_time"], exam["end_time"]) == (
        "MATH 1020U",
        "09:00",
        "12:00",
    )
    assert exam["location"]["area"] == "SHA 361"
    (uploads / "afternoon.xlsx").write_bytes(workbook([B_PHYS]))  # no restart
    assert _wait_for(kiosk, BEN)["status"] == "found"
    assert _wait_for(kiosk, ANA)["status"] == "found"
    ledger = json.loads((tmp_path / "data" / "publish" / "uploads-ledger.json").read_text())
    deadline = time.monotonic() + 5
    while {e["status"] for e in ledger["entries"].values()} != {"published"}:
        assert time.monotonic() < deadline, ledger
        time.sleep(0.2)
        ledger = json.loads((tmp_path / "data" / "publish" / "uploads-ledger.json").read_text())
    assert {e["kiosk_verified"] for e in ledger["entries"].values()} == {True}
