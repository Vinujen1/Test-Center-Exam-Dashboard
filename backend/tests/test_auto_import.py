"""Trusted-folder automatic import: data/incoming/YYYY-MM-DD/*.xlsx (opt-in).

Workbooks use the Test Centre export layout exactly (blank row 1, headers on row 2,
records from row 3, "Faculty Name" column). SYNTHETIC student numbers only (999xxxxxx).
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook, load_workbook

from app.main import create_app
from app.publishing.auth import Actor
from app.publishing.autoimport import AutoOutcome, DatedImporter, combine
from app.publishing.importer import FolderImporter
from app.publishing.service import PublishingService
from app.publishing.watcher import PublicationWatcher, SyncResult
from app.schedule.parser import read_combinable_rows
from app.schedule.store import ScheduleStore
from tests.conftest import KIOSK_ORIGIN, make_settings

HEADERS = (
    "Begin Time",
    "End Time",
    "Student Number",
    "Course",
    "Code",
    "Test Room",
    "Faculty Name",
)
ADMIN = Actor(kind="test", name="admin", roles=frozenset({"ExamSchedule.Admin"}))
ALICE, BOB, CARA = "999100390", "999100391", "999100392"  # synthetic
DAY = date(2026, 12, 10)

Row = tuple[clock_time, clock_time, str, str, str, str]


def row(student: str, start: int, end: int, course: str, code: str, room: str) -> Row:
    return (clock_time(start), clock_time(end), student, course, code, room)


def workbook(rows: list[Row]) -> bytes:
    """The export's own layout. Student numbers as numbers, as Excel stores them."""
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    sheet.append([])  # row 1 blank
    sheet.append(list(HEADERS))  # row 2 headers
    for begin, end, student, course, code, room in rows:
        sheet.append([begin, end, float(student), course, code, room, "Instructor X"])
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


A_MATH = row(ALICE, 9, 12, "MATH", "1020U Calculus II", "SHA 361")
B_PHYS = row(BOB, 13, 15, "PHYS", "1010U Physics I", "SHA 356")


class Today:
    def __init__(self, value: date = DAY) -> None:
        self.value = value

    def __call__(self) -> date:
        return self.value


@pytest.fixture
def svc(tmp_path: Path) -> PublishingService:
    return PublishingService(tmp_path / "data")


@pytest.fixture
def today() -> Today:
    return Today()


@pytest.fixture
def importer(svc: PublishingService, today: Today) -> DatedImporter:
    return DatedImporter(svc, today=today)


def live(svc: PublishingService) -> str | None:
    pointer = svc.read_active_pointer()
    return pointer.version_id if pointer else None


def kiosk_store(svc: PublishingService, today: Callable[[], date]) -> ScheduleStore:
    store = ScheduleStore()
    PublicationWatcher(svc, store, interval=5, today=today).sync_once()
    return store


# ===================================================================== combining rules
def _rows(*rows: Row) -> Any:
    return read_combinable_rows(workbook(list(rows)))


def test_identical_record_is_a_duplicate_not_a_conflict() -> None:
    result = combine(_rows(A_MATH), _rows(A_MATH, B_PHYS))
    assert (result.added, result.duplicates, dict(result.conflicts)) == (1, 1, {})


@pytest.mark.parametrize(
    "changed",
    [
        row(ALICE, 10, 13, "MATH", "1020U Calculus II", "SHA 361"),  # new time
        row(ALICE, 9, 12, "MATH", "1020U Calculus II", "SHA 356"),  # new room
    ],
    ids=["time", "room"],
)
def test_same_course_with_different_details_is_a_conflict(changed: Row) -> None:
    result = combine(_rows(A_MATH), _rows(changed))
    assert result.conflicts == {"changed_record": 1} and result.added == 0


def test_overlapping_exam_for_the_same_student_is_a_conflict() -> None:
    other = row(ALICE, 11, 13, "CHEM", "1800U Chemistry", "SHA 356")
    assert combine(_rows(A_MATH), _rows(other)).conflicts == {"overlapping_exam": 1}


def test_a_second_exam_at_another_time_is_added() -> None:
    later = row(ALICE, 13, 15, "CHEM", "1800U Chemistry", "SHA 356")
    result = combine(_rows(A_MATH), _rows(later))
    assert result.added == 1 and not result.conflicts


def test_combined_rows_keep_the_export_layout_and_faculty_column(
    importer: DatedImporter, svc: PublishingService
) -> None:
    result = importer.import_file(DAY, "a.xlsx", workbook([A_MATH, B_PHYS]))
    assert result.version_id is not None
    _, path = svc.version_file(result.version_id)
    sheet = load_workbook(path, read_only=True).worksheets[0]
    rows = list(sheet.iter_rows(max_row=3, values_only=True))
    assert all(v is None for v in rows[0])  # blank row 1
    assert list(rows[1]) == list(HEADERS)  # headers on row 2
    assert rows[2][2] == ALICE and rows[2][6] == "Instructor X"  # records from row 3


# ===================================================================== going live
def test_todays_workbook_goes_live_without_publish_and_kiosk_finds_sha_361(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    result = importer.import_file(DAY, "day.xlsx", workbook([A_MATH]))
    assert result.outcome is AutoOutcome.PUBLISHED
    assert live(svc) == result.version_id
    pointer = svc.read_active_pointer()
    assert pointer is not None and pointer.exam_date == DAY and pointer.action == "publish"
    record = kiosk_store(svc, today).lookup(ALICE)
    assert record is not None
    [exam] = record.assignments
    assert exam.location is not None and exam.location.area == "SHA 361"


def test_more_workbooks_for_the_same_day_are_added_not_replacing(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    first = importer.import_file(DAY, "morning.xlsx", workbook([A_MATH]))
    second = importer.import_file(DAY, "late.xlsx", workbook([B_PHYS]))
    assert second.outcome is AutoOutcome.PUBLISHED and live(svc) == second.version_id
    store = kiosk_store(svc, today)
    assert store.lookup(ALICE) is not None and store.lookup(BOB) is not None  # both kept
    versions = {v.version_id for v in svc.list_versions() if not isinstance(v, str)}
    assert {first.version_id, second.version_id} <= versions  # rollback history kept


def test_reimporting_the_same_records_publishes_nothing(
    importer: DatedImporter, svc: PublishingService
) -> None:
    importer.import_file(DAY, "day.xlsx", workbook([A_MATH]))
    before = live(svc)
    again = importer.import_file(DAY, "copy.xlsx", workbook([A_MATH]))
    assert again.outcome is AutoOutcome.NO_NEW_RECORDS and live(svc) == before


# ===================================================================== protecting the schedule
def test_conflicting_workbook_is_rejected_whole_and_changes_nothing(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    importer.import_file(DAY, "day.xlsx", workbook([A_MATH]))
    before = live(svc)
    moved = row(ALICE, 9, 12, "MATH", "1020U Calculus II", "SHA 356")
    result = importer.import_file(DAY, "fix.xlsx", workbook([B_PHYS, moved]))
    assert result.outcome is AutoOutcome.CONFLICT and result.detail == "changed_record:1"
    assert live(svc) == before  # not even Bob's harmless row went live
    store = kiosk_store(svc, today)
    assert store.lookup(BOB) is None
    record = store.lookup(ALICE)
    assert record is not None and record.assignments[0].location is not None
    assert record.assignments[0].location.area == "SHA 361"  # never silently overwritten


def test_workbook_that_contradicts_itself_is_rejected(
    importer: DatedImporter, svc: PublishingService
) -> None:
    clash = row(ALICE, 10, 11, "CHEM", "1800U Chemistry", "SHA 356")
    result = importer.import_file(DAY, "bad.xlsx", workbook([A_MATH, clash]))
    assert result.outcome is AutoOutcome.CONFLICT and result.detail.startswith("in_file:")
    assert live(svc) is None


@pytest.mark.parametrize(
    "data",
    [b"not a workbook at all", b""],
    ids=["corrupt", "empty"],
)
def test_invalid_workbook_is_rejected_and_the_last_schedule_stays(
    importer: DatedImporter, svc: PublishingService, data: bytes
) -> None:
    importer.import_file(DAY, "day.xlsx", workbook([A_MATH]))
    before = live(svc)
    result = importer.import_file(DAY, "broken.xlsx", data)
    assert result.outcome is AutoOutcome.REJECTED and live(svc) == before


def test_wrong_layout_is_rejected(importer: DatedImporter, svc: PublishingService) -> None:
    wb = Workbook()
    sheet = wb.active
    assert sheet is not None
    sheet.append(["Name", "Something else"])
    buffer = io.BytesIO()
    wb.save(buffer)
    result = importer.import_file(DAY, "wrong.xlsx", buffer.getvalue())
    assert result.outcome is AutoOutcome.REJECTED and result.detail == "header_not_found"
    assert live(svc) is None


# ===================================================================== dates
def test_future_day_is_stored_but_not_live_until_that_day(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    importer.import_file(DAY, "today.xlsx", workbook([A_MATH]))
    current = live(svc)
    tomorrow = DAY + timedelta(days=1)
    result = importer.import_file(tomorrow, "next.xlsx", workbook([B_PHYS]))
    assert result.outcome is AutoOutcome.SCHEDULED and live(svc) == current
    assert importer.roll_over() is None  # still the same day
    today.value = tomorrow
    assert importer.roll_over() == result.version_id
    pointer = svc.read_active_pointer()
    assert pointer is not None and pointer.action == "scheduled"
    store = kiosk_store(svc, today)
    assert store.lookup(BOB) is not None and store.lookup(ALICE) is None  # days kept apart


def test_past_day_is_refused(importer: DatedImporter, svc: PublishingService) -> None:
    result = importer.import_file(DAY - timedelta(days=1), "old.xlsx", workbook([A_MATH]))
    assert result.outcome is AutoOutcome.PAST_DATE and live(svc) is None


def test_kiosk_stops_serving_a_dated_schedule_when_its_day_is_over(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    importer.import_file(DAY, "day.xlsx", workbook([A_MATH]))
    store = ScheduleStore()
    watcher = PublicationWatcher(svc, store, interval=5, today=today)
    assert watcher.sync_once() is SyncResult.LOADED and store.lookup(ALICE) is not None
    today.value = DAY + timedelta(days=1)  # midnight; no schedule for the new day
    assert watcher.sync_once() is SyncResult.EXPIRED
    assert store.active is None  # lookups now answer "not available, see staff"


def test_an_admin_action_today_is_not_overridden_by_the_day_roll_over(
    tmp_path: Path, today: Today
) -> None:
    """Tomorrow's dated schedule is waiting; an Admin publishes by hand on that day; the
    roll-over must leave the Admin's choice live. On a day the Admin did NOT act, it runs."""
    tomorrow = DAY + timedelta(days=1)
    noon = {"at": datetime.combine(DAY, clock_time(12)).astimezone(UTC)}
    svc = PublishingService(tmp_path / "data", clock=lambda: noon["at"])
    dated = DatedImporter(svc, today=today)
    waiting = dated.import_file(tomorrow, "next.xlsx", workbook([B_PHYS]))
    assert waiting.outcome is AutoOutcome.SCHEDULED
    noon["at"] = datetime.combine(tomorrow, clock_time(8)).astimezone(UTC)
    today.value = tomorrow
    draft = svc.stage_upload(workbook([A_MATH]), "manual.xlsx", ADMIN)
    manual = svc.publish(draft.draft_id, ADMIN, "manual correction")
    assert dated.roll_over() is None
    assert live(svc) == manual.version_id  # the Admin's publication stands
    today.value = tomorrow + timedelta(days=1)  # a later day: nothing scheduled for it
    assert dated.roll_over() is None


def test_day_roll_over_replaces_an_old_admin_publication(tmp_path: Path, today: Today) -> None:
    tomorrow = DAY + timedelta(days=1)
    noon = {"at": datetime.combine(DAY, clock_time(12)).astimezone(UTC)}
    svc = PublishingService(tmp_path / "data", clock=lambda: noon["at"])
    dated = DatedImporter(svc, today=today)
    draft = svc.stage_upload(workbook([A_MATH]), "manual.xlsx", ADMIN)
    svc.publish(draft.draft_id, ADMIN, "yesterday")  # an Admin publication on DAY
    waiting = dated.import_file(tomorrow, "next.xlsx", workbook([B_PHYS]))
    today.value = tomorrow  # the next morning
    noon["at"] = datetime.combine(tomorrow, clock_time(7)).astimezone(UTC)
    assert dated.roll_over() == waiting.version_id


def test_rollback_restores_an_earlier_day_version_and_imports_build_on_it(
    importer: DatedImporter, svc: PublishingService, today: Today
) -> None:
    first = importer.import_file(DAY, "a.xlsx", workbook([A_MATH]))
    importer.import_file(DAY, "b.xlsx", workbook([B_PHYS]))
    assert first.version_id is not None
    svc.rollback(first.version_id, ADMIN, "undo b")
    assert live(svc) == first.version_id
    cara = row(CARA, 9, 10, "BIOL", "1010U Biology", "SHA 356")
    third = importer.import_file(DAY, "c.xlsx", workbook([cara]))
    store = kiosk_store(svc, today)
    assert live(svc) == third.version_id
    assert store.lookup(CARA) is not None and store.lookup(ALICE) is not None
    assert store.lookup(BOB) is None  # the rolled-back addition does not return


# ===================================================================== the folder watcher
class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def drop(data_dir: Path, folder: str | None, name: str, data: bytes) -> Path:
    target = data_dir / "incoming" / folder if folder else data_dir / "incoming"
    target.mkdir(parents=True, exist_ok=True)
    path = target / name
    path.write_bytes(data)
    return path


def settled_scan(importer: FolderImporter, clock: Clock) -> list[Any]:
    importer.scan_once()  # notices the files
    clock.now += 10
    return importer.scan_once()  # processes the ones that settled


def test_dated_folders_are_ignored_unless_enabled(svc: PublishingService, today: Today) -> None:
    drop(svc.paths.data_dir, DAY.isoformat(), "day.xlsx", workbook([A_MATH]))
    clock = Clock()
    off = FolderImporter(svc, settle_seconds=3, monotonic=clock, today=today)
    assert settled_scan(off, clock) == [] and live(svc) is None and svc.list_drafts() == []


def test_folder_watcher_publishes_dated_files_once_and_drafts_root_files(
    svc: PublishingService, today: Today, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    data_dir = svc.paths.data_dir
    drop(data_dir, DAY.isoformat(), "day.xlsx", workbook([A_MATH]))
    drop(data_dir, DAY.isoformat(), "~$day.xlsx", b"lock")
    drop(data_dir, None, "undated.xlsx", workbook([B_PHYS]))
    drop(data_dir, "not-a-date", "x.xlsx", workbook([B_PHYS]))
    clock = Clock()
    watcher = FolderImporter(svc, settle_seconds=3, monotonic=clock, auto_dated=True, today=today)
    outcomes = {e.file: e for e in settled_scan(watcher, clock)}
    assert set(outcomes) == {"day.xlsx", "undated.xlsx"}
    assert outcomes["day.xlsx"].status == "published"
    assert outcomes["day.xlsx"].exam_date == DAY
    assert outcomes["undated.xlsx"].status == "draft_created"  # Admin workflow, not live
    pointer = svc.read_active_pointer()
    assert pointer is not None and pointer.version_id == outcomes["day.xlsx"].version_id
    clock.now += 60
    assert watcher.scan_once() == []  # unchanged files are never imported again
    # No student number anywhere in what the importer logged or recorded.
    ledger = svc.paths.import_ledger.read_text(encoding="utf-8")
    audit = svc.paths.audit.read_text(encoding="utf-8")
    for text in (caplog.text, ledger, audit):
        assert ALICE not in text and BOB not in text


def test_a_file_still_being_copied_is_not_imported(svc: PublishingService, today: Today) -> None:
    path = drop(svc.paths.data_dir, DAY.isoformat(), "big.xlsx", workbook([A_MATH]))
    clock = Clock()
    watcher = FolderImporter(svc, settle_seconds=3, monotonic=clock, auto_dated=True, today=today)
    watcher.scan_once()
    clock.now += 1
    path.write_bytes(workbook([A_MATH, B_PHYS]))  # still growing
    assert watcher.scan_once() == [] and live(svc) is None
    clock.now += 10
    [entry] = watcher.scan_once()
    assert entry.status == "published"


# ===================================================================== end to end
@pytest.fixture
def kiosk(svc: PublishingService) -> Iterator[TestClient]:
    settings = make_settings(
        data_dir=svc.paths.data_dir,
        publish_poll_seconds=1,
        frontend_dist=svc.paths.data_dir.parent / "no-frontend",
    )
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as client:
        yield client


def _lookup(client: TestClient, student: str) -> dict[str, Any]:
    response = client.post("/api/v1/lookup", json={"student_number": student})
    return {"http": response.status_code, **response.json()}


def test_running_kiosk_picks_up_a_copied_workbook_without_restart(
    svc: PublishingService, kiosk: TestClient
) -> None:
    """The real kiosk app (already running, nothing published) + the folder watcher."""
    assert _lookup(kiosk, ALICE)["http"] == 503  # nothing published yet
    real_today = date.today()
    drop(svc.paths.data_dir, real_today.isoformat(), "today.xlsx", workbook([A_MATH]))
    clock = Clock()
    watcher = FolderImporter(svc, settle_seconds=3, monotonic=clock, auto_dated=True)
    [entry] = settled_scan(watcher, clock)
    assert entry.status == "published"
    deadline = time.monotonic() + 10
    result = _lookup(kiosk, ALICE)
    while result["http"] != 200 and time.monotonic() < deadline:
        time.sleep(0.2)
        result = _lookup(kiosk, ALICE)
    assert result["status"] == "found"
    [exam] = result["exams"]
    assert exam["location"]["area"] == "SHA 361" and exam["start_time"] == "09:00"
    # A conflicting workbook afterwards leaves the running kiosk exactly as it was.
    moved = row(ALICE, 9, 12, "MATH", "1020U Calculus II", "SHA 356")
    drop(svc.paths.data_dir, real_today.isoformat(), "fix.xlsx", workbook([moved]))
    clock.now += 10
    [refused] = settled_scan(watcher, clock)
    assert refused.status == "conflict"
    time.sleep(1.5)  # more than one kiosk poll
    assert _lookup(kiosk, ALICE)["exams"][0]["location"]["area"] == "SHA 361"
