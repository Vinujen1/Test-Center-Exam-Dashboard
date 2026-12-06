"""END-TO-END: a workbook copied into data/incoming/YYYY-MM-DD/ -> a student lookup.

Both applications are the real ones, sharing one data folder exactly as on the Test
Centre computer:
  * the STAFF side's folder importer (FolderImporter, auto_dated=True), and
  * the RUNNING KIOSK (create_app + its background publication poller), queried through
    POST /api/v1/lookup like the Student Dashboard does.
Nothing is published by hand and nothing is restarted unless a test says so. The exam
"today" is injected into both sides so day roll-over can be tested.

SYNTHETIC student numbers only (999xxxxxx).
"""

from __future__ import annotations

import json
import logging
import os
import time
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.publishing.importer import FolderImporter
from app.publishing.models import ImportEntry
from app.publishing.service import PublishingService
from tests.conftest import KIOSK_ORIGIN, make_settings
from tests.test_auto_import import ADMIN, Clock, Today, row, workbook

ANA, BEN, CAL, DEE, EVE = "999200101", "999200102", "999200103", "999200104", "999200105"
DAY = date(2026, 12, 10)
POLL_TIMEOUT = 8.0  # the kiosk polls every second in these tests

A_MATH = row(ANA, 9, 12, "MATH", "1020U Calculus II", "SHA 361")
B_PHYS = row(BEN, 13, 15, "PHYS", "1010U Physics I", "SHA 356")
C_CHEM = row(CAL, 16, 18, "CHEM", "1800U Chemistry", "SHA 361")


class Site:
    """The Test Centre computer: one data folder, the staff importer, the running kiosk."""

    def __init__(self, data_dir: Path, today: Today) -> None:
        self.data_dir = data_dir
        self.today = today
        self.svc = PublishingService(data_dir)
        self.clock = Clock()
        self._kiosk: TestClient | None = None
        self.start_staff()
        self.start_kiosk()

    # ---------------------------------------------------------------- the two apps
    def start_staff(self) -> None:
        self.importer = FolderImporter(
            self.svc, settle_seconds=3, monotonic=self.clock, auto_dated=True, today=self.today
        )

    def start_kiosk(self) -> None:
        settings = make_settings(
            data_dir=self.data_dir,
            publish_poll_seconds=1,
            lookup_max_requests=600,
            frontend_dist=self.data_dir.parent / "no-frontend",
        )
        self._kiosk = TestClient(create_app(settings, today=self.today), base_url=KIOSK_ORIGIN)
        self._kiosk.__enter__()

    def stop_kiosk(self) -> None:
        if self._kiosk is not None:
            self._kiosk.__exit__(None, None, None)
            self._kiosk = None

    def restart_both(self) -> None:
        """Both processes stop and start again (in-memory state is lost; files remain)."""
        self.stop_kiosk()
        self.start_staff()
        self.start_kiosk()

    # ---------------------------------------------------------------- staff actions
    def copy_in(
        self, folder: str, name: str, data: bytes, *, mtime: float | None = None
    ) -> list[ImportEntry]:
        """Copy a workbook into incoming/<folder>/ and let the importer see it settle."""
        target = self.data_dir / "incoming" / folder
        target.mkdir(parents=True, exist_ok=True)
        path = target / name
        path.write_bytes(data)
        if mtime is not None:  # File Explorer keeps the source file's timestamp
            os.utime(path, (mtime, mtime))
        self.importer.scan_once()
        self.clock.now += 10
        return list(self.importer.scan_once())

    def scan(self) -> list[ImportEntry]:
        self.clock.now += 10
        return list(self.importer.scan_once())

    # ---------------------------------------------------------------- student actions
    def lookup(self, student: str) -> dict[str, Any]:
        assert self._kiosk is not None
        response = self._kiosk.post("/api/v1/lookup", json={"student_number": student})
        return {"http": response.status_code, **response.json()}

    def eventually(self, student: str, check: Callable[[dict[str, Any]], bool]) -> dict[str, Any]:
        """Lookups as a student would repeat them, until the RUNNING kiosk (its own
        background poller, not the test) shows the expected answer."""
        deadline = time.monotonic() + POLL_TIMEOUT
        result = self.lookup(student)
        while not check(result) and time.monotonic() < deadline:
            time.sleep(0.2)
            result = self.lookup(student)
        return result

    def found(self, student: str) -> dict[str, Any]:
        result = self.eventually(student, lambda r: r.get("status") == "found")
        assert result["http"] == 200 and result["status"] == "found", result
        return result

    def settled(self) -> None:
        """Make the kiosk catch up with the files now (for NEGATIVE checks only)."""
        assert self._kiosk is not None
        self._kiosk.app.state.publication_watcher.sync_once()  # type: ignore[attr-defined]

    def not_served(self, student: str) -> dict[str, Any]:
        self.settled()
        result = self.lookup(student)
        assert result["http"] == 503 or result.get("status") == "not_found", result
        return result


@pytest.fixture
def today() -> Today:
    return Today(DAY)


@pytest.fixture
def site(tmp_path: Path, today: Today) -> Iterator[Site]:
    s = Site(tmp_path / "data", today)
    try:
        yield s
    finally:
        s.stop_kiosk()


def exam(result: dict[str, Any]) -> tuple[str | None, str | None, str | None, str | None]:
    """(course, start, end, room) exactly as the Student Dashboard receives them."""
    [only] = result["exams"]
    course = f"{only['course_code']} {only['course_title']}"
    return course, only["start_time"], only["end_time"], only["location"]["area"]


def history(site: Site) -> list[dict[str, Any]]:
    path = site.svc.paths.import_history
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


# ===================================================================== the core workflow
def test_workbook_in_todays_folder_is_found_with_course_time_and_room(site: Site) -> None:
    assert site.lookup(ANA)["http"] == 503  # running, nothing published yet
    [entry] = site.copy_in(DAY.isoformat(), "morning.xlsx", workbook([A_MATH]))
    assert entry.status == "published"
    result = site.found(ANA)
    assert exam(result) == ("MATH 1020U Calculus II", "09:00", "12:00", "SHA 361")


def test_more_workbooks_and_repeats_on_the_same_day_keep_every_student(site: Site) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "morning.xlsx", workbook([A_MATH]))
    site.found(ANA)
    [late] = site.copy_in(folder, "late.xlsx", workbook([B_PHYS]))
    assert late.status == "published"
    assert exam(site.found(BEN))[3] == "SHA 356"
    assert exam(site.found(ANA))[3] == "SHA 361"  # the earlier workbook's student is kept
    # The same records copied again under another name: recognised, nothing changes.
    before = site.svc.read_active_pointer()
    [copy] = site.copy_in(folder, "morning (copy).xlsx", workbook([A_MATH]))
    assert (copy.status, copy.detail) == ("no_new_records", "duplicates:1")
    assert site.svc.read_active_pointer() == before
    assert site.scan() == []  # an unchanged file is never imported twice
    site.found(ANA)
    site.found(BEN)


def test_corrected_file_that_adds_a_student_is_applied(site: Site) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "day.xlsx", workbook([A_MATH]), mtime=1_800_000_000)
    [entry] = site.copy_in(folder, "day.xlsx", workbook([A_MATH, C_CHEM]), mtime=1_800_000_100)
    assert (entry.status, entry.detail) == ("published", "added:1,duplicates:1")
    site.found(CAL)
    site.found(ANA)


def test_corrected_file_that_changes_a_record_is_rejected_and_kiosk_unchanged(
    site: Site,
) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "day.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_800_000_000)
    site.found(BEN)
    moved = row(ANA, 9, 12, "MATH", "1020U Calculus II", "SHA 356")
    [entry] = site.copy_in(folder, "day.xlsx", workbook([moved, B_PHYS]), mtime=1_800_000_100)
    assert (entry.status, entry.detail) == ("conflict", "changed_record:1")
    site.settled()
    assert exam(site.found(ANA))[3] == "SHA 361"  # never silently overwritten


def test_corrected_file_that_drops_a_record_is_not_reported_as_applied(site: Site) -> None:
    """A replacement that leaves a student out cannot be applied automatically (records are
    never removed by this workflow). It must be REJECTED as a whole, not shown 'Live now'
    with the removal silently ignored."""
    folder = DAY.isoformat()
    site.copy_in(folder, "day.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_800_000_000)
    site.found(BEN)
    before = site.svc.read_active_pointer()
    [entry] = site.copy_in(folder, "day.xlsx", workbook([A_MATH, C_CHEM]), mtime=1_800_000_100)
    assert (entry.status, entry.detail) == ("conflict", "removed_record:1")
    assert site.svc.read_active_pointer() == before  # nothing went live, not even CAL
    site.found(BEN)
    site.not_served(CAL)


def test_import_history_keeps_every_outcome_of_a_replaced_file(site: Site) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "day.xlsx", workbook([A_MATH]), mtime=1_800_000_000)
    site.copy_in(folder, "day.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_800_000_100)
    outcomes = [(h["key"], h["status"], h["detail"]) for h in history(site)]
    assert outcomes == [
        (f"{folder}/day.xlsx", "published", "added:1,duplicates:0"),
        (f"{folder}/day.xlsx", "published", "added:1,duplicates:1"),
    ]
    # The publication history keeps both versions as well (rollback targets).
    assert len([v for v in site.svc.list_versions() if not isinstance(v, str)]) == 2


# ===================================================================== dates
def test_future_workbook_is_stored_then_served_on_its_day(site: Site, today: Today) -> None:
    site.copy_in(DAY.isoformat(), "today.xlsx", workbook([A_MATH]))
    tomorrow = DAY + timedelta(days=1)
    [entry] = site.copy_in(tomorrow.isoformat(), "next.xlsx", workbook([B_PHYS]))
    assert entry.status == "scheduled"
    site.not_served(BEN)  # not today
    site.found(ANA)  # today's schedule is untouched
    today.value = tomorrow  # midnight
    site.scan()  # the staff app's regular scan makes the stored day live
    pointer = site.svc.read_active_pointer()
    assert pointer is not None and pointer.exam_date == tomorrow
    site.found(BEN)
    site.not_served(ANA)  # days are kept apart


def test_stored_day_is_served_even_if_the_staff_app_is_not_running(
    site: Site, today: Today
) -> None:
    """The kiosk must not depend on the staff app being up at midnight."""
    site.copy_in(DAY.isoformat(), "today.xlsx", workbook([A_MATH]))
    tomorrow = DAY + timedelta(days=1)
    site.copy_in(tomorrow.isoformat(), "next.xlsx", workbook([B_PHYS]))
    today.value = tomorrow  # midnight; NO importer scan from here on
    result = site.found(BEN)
    assert exam(result) == ("PHYS 1010U Physics I", "13:00", "15:00", "SHA 356")
    site.not_served(ANA)


def test_first_ever_workbook_for_a_future_day_goes_live_on_that_day(
    site: Site, today: Today
) -> None:
    tomorrow = DAY + timedelta(days=1)
    [entry] = site.copy_in(tomorrow.isoformat(), "next.xlsx", workbook([B_PHYS]))
    assert entry.status == "scheduled" and site.svc.read_active_pointer() is None
    site.not_served(BEN)
    today.value = tomorrow
    site.found(BEN)


def test_past_day_workbook_never_replaces_todays_schedule(site: Site) -> None:
    site.copy_in(DAY.isoformat(), "today.xlsx", workbook([A_MATH]))
    before = site.svc.read_active_pointer()
    yesterday = DAY - timedelta(days=1)
    [entry] = site.copy_in(yesterday.isoformat(), "old.xlsx", workbook([B_PHYS]))
    assert entry.status == "past_date"
    assert site.svc.read_active_pointer() == before
    assert site.svc.read_dated_head(yesterday) is None  # not even stored
    site.not_served(BEN)
    site.found(ANA)


def test_day_rollover_with_nothing_stored_withdraws_yesterday(site: Site, today: Today) -> None:
    site.copy_in(DAY.isoformat(), "today.xlsx", workbook([A_MATH]))
    site.found(ANA)
    today.value = DAY + timedelta(days=1)
    site.scan()
    assert site.not_served(ANA)["http"] == 503  # "not available, see staff"
    # ...and a workbook copied in that morning goes live without a restart.
    [entry] = site.copy_in(today.value.isoformat(), "new-day.xlsx", workbook([C_CHEM]))
    assert entry.status == "published"
    site.found(CAL)


# ===================================================================== restarts
def test_restarting_both_apps_keeps_the_schedule_and_keeps_importing(site: Site) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "morning.xlsx", workbook([A_MATH]))
    site.copy_in(folder, "late.xlsx", workbook([B_PHYS]))
    site.found(BEN)
    site.restart_both()
    site.found(ANA)
    site.found(BEN)
    assert site.scan() == []  # already-handled files are not imported again after a restart
    [entry] = site.copy_in(folder, "after-restart.xlsx", workbook([C_CHEM]))
    assert entry.status == "published"
    site.found(CAL)
    site.found(ANA)


def test_restart_on_a_new_day_serves_the_stored_schedule(site: Site, today: Today) -> None:
    site.copy_in(DAY.isoformat(), "today.xlsx", workbook([A_MATH]))
    tomorrow = DAY + timedelta(days=1)
    site.copy_in(tomorrow.isoformat(), "next.xlsx", workbook([B_PHYS]))
    site.stop_kiosk()
    today.value = tomorrow  # the computer was off overnight
    site.start_kiosk()
    site.found(BEN)


# ===================================================================== Admin publications
def test_students_from_an_admin_publication_today_are_kept(tmp_path: Path, today: Today) -> None:
    """An Admin published a schedule by hand today; a dated workbook arriving later adds to
    what students see instead of replacing it."""
    morning = datetime.combine(DAY, clock_time(8)).astimezone(UTC)
    data_dir = tmp_path / "data"
    admin_svc = PublishingService(data_dir, clock=lambda: morning)
    draft = admin_svc.stage_upload(workbook([A_MATH]), "manual.xlsx", ADMIN)
    admin_svc.publish(draft.draft_id, ADMIN, "manual schedule")
    s = Site(data_dir, today)
    try:
        s.found(ANA)
        [entry] = s.copy_in(DAY.isoformat(), "extra.xlsx", workbook([B_PHYS]))
        assert (entry.status, entry.detail) == ("published", "added:1,duplicates:0")
        s.found(BEN)
        s.found(ANA)  # the Admin's student is still there
        # A workbook that contradicts the Admin's schedule is refused, not merged.
        moved = row(ANA, 10, 13, "MATH", "1020U Calculus II", "SHA 361")
        [refused] = s.copy_in(DAY.isoformat(), "moved.xlsx", workbook([moved]))
        assert (refused.status, refused.detail) == ("conflict", "changed_record:1")
    finally:
        s.stop_kiosk()


# ===================================================================== privacy
def test_no_student_number_in_logs_ledger_history_or_audit(
    site: Site, today: Today, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    folder = DAY.isoformat()
    d_row = row(DEE, 9, 10, "HIST", "1010U History", "SHA 361")
    e_row = row(EVE, 9, 10, "ECON", "1010U Economics", "SHA 361")
    site.copy_in(folder, "day.xlsx", workbook([A_MATH, B_PHYS]), mtime=1_800_000_000)
    site.copy_in(folder, "day.xlsx", workbook([A_MATH, C_CHEM]), mtime=1_800_000_100)
    site.copy_in((DAY + timedelta(days=1)).isoformat(), "n.xlsx", workbook([d_row]))
    site.copy_in((DAY - timedelta(days=1)).isoformat(), "o.xlsx", workbook([e_row]))
    site.found(ANA)
    site.lookup(CAL)
    today.value = DAY + timedelta(days=1)
    site.found(DEE)
    paths = site.svc.paths
    texts = [caplog.text] + [
        p.read_text(encoding="utf-8")
        for p in (paths.import_ledger, paths.import_history, paths.audit)
    ]
    for text in texts:
        for student in (ANA, BEN, CAL, DEE, EVE):
            assert student not in text
