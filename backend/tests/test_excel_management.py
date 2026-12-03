"""Secure local Excel management: deterministic cleaning, folder import, comparison guard,
protected download, retention, offline operation. SYNTHETIC workbooks only (999xxxxxx)."""

from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from pydantic import ValidationError

from app.admin.main import create_admin_app
from app.main import create_app
from app.publishing.auth import Actor, Permission
from app.publishing.errors import NotAuthorizedError, StateError
from app.publishing.importer import FOLDER_IMPORT_ACTOR, FolderImporter
from app.publishing.models import DraftState, ImportEntry
from app.publishing.service import PublishingService
from app.schedule.locations import CanonicalTable, canonical_location, normalize_alias
from app.schedule.models import ExamLocation, IssueCode, RejectReason, ScheduleRejectedError
from app.schedule.parser import parse_schedule_bytes
from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    SyntheticRow,
    build_rows,
    write_workbook,
)
from tests.conftest import KIOSK_ORIGIN, make_settings

ADMIN = Actor(kind="test", name="admin", roles=frozenset({"ExamSchedule.Admin"}))
STAFF = Actor(kind="test", name="staff", roles=frozenset({"ExamSchedule.Staff"}))
ORIGIN = "http://127.0.0.1:8100"
API = "/api/v1"
MINIMAL_HEADERS = ["Begin Time", "End Time", "Student Number", "Course", "Code", "Test Room"]


def _row(student: int | None, **changes: object) -> SyntheticRow:
    base = SyntheticRow(
        begin=clock_time(9),
        end=clock_time(12),
        student_number=student,
        last_name="Mockwell",
        first_name="Jordan",
        subject="MATH",
        code_title="1020U Calculus II",
        test_room="SHA 356",
        seat="Seat 7",
        faculty="Instructor B",
        accommodation=ACCOMMODATION_SENTINEL,
    )
    return replace(base, **changes)  # type: ignore[arg-type]


def _raw_workbook(headers: list[str], rows: list[list[object]]) -> bytes:
    """A workbook with arbitrary headers (to test header normalisation)."""
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.append([None])  # blank first row, like the real export
    ws.append(headers)
    for row in rows:
        ws.append(row)
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "data" / "incoming").mkdir(parents=True)
    return tmp_path / "data"


@pytest.fixture
def svc(data_dir: Path) -> PublishingService:
    return PublishingService(data_dir, lock_timeout=2.0)


def _drop(data_dir: Path, name: str, rows: list[SyntheticRow]) -> Path:
    path = data_dir / "incoming" / name
    write_workbook(rows, path)
    return path


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _importer(svc: PublishingService, clock: FakeClock, settle: float = 3.0) -> FolderImporter:
    return FolderImporter(svc, settle_seconds=settle, monotonic=clock)


def _settled_scan(importer: FolderImporter, clock: FakeClock) -> list[ImportEntry]:
    """Notice files, let them settle, process them. Returns every outcome of both scans
    (refusals such as oversized files or links are recorded on first sight)."""
    first = importer.scan_once()
    clock.now += 10
    return first + importer.scan_once()


# ===================================================================== step 2: headers
def test_header_synonyms_map_to_the_same_fields() -> None:
    data = _raw_workbook(
        ["Start Time", "Exam End", "Student ID", "Subject", "Course Code", "Exam Room"],
        [[clock_time(9), clock_time(12), 999700001, "MATH", "1020U Calculus II", "SHA 356"]],
    )
    exam = parse_schedule_bytes(data).index["999700001"].assignments[0]
    assert (exam.course_code, exam.course_title) == ("MATH 1020U", "Calculus II")
    assert exam.start == clock_time(9) and exam.end == clock_time(12)
    assert exam.location == ExamLocation("SHA 356")


def test_header_case_spacing_and_punctuation_do_not_matter() -> None:
    data = _raw_workbook(
        ["begin  TIME", "End Time:", "Student No.", "COURSE", "code", "Test-Room"],
        [[clock_time(9), clock_time(12), 999700002, "MATH", "1020U Calculus II", "SHA 356"]],
    )
    assert "999700002" in parse_schedule_bytes(data).index


def test_two_columns_for_the_same_field_are_ambiguous_and_rejected() -> None:
    data = _raw_workbook(
        ["Begin Time", "End Time", "Student Number", "Student ID", "Course", "Code", "Test Room"],
        [[clock_time(9), clock_time(12), 999700003, 999700004, "MATH", "1020U X", "SHA 356"]],
    )
    with pytest.raises(ScheduleRejectedError) as caught:
        parse_schedule_bytes(data)
    assert caught.value.reason is RejectReason.DUPLICATE_HEADER


def test_ambiguous_room_header_is_not_guessed() -> None:
    # "Room" alone could be the test room or the seat/room column: never assumed.
    data = _raw_workbook(
        ["Begin Time", "End Time", "Student Number", "Course", "Code", "Room"],
        [[clock_time(9), clock_time(12), 999700005, "MATH", "1020U X", "SHA 356"]],
    )
    with pytest.raises(ScheduleRejectedError) as caught:
        parse_schedule_bytes(data)
    assert caught.value.reason is RejectReason.HEADER_NOT_FOUND


# ===================================================================== step 3: student ids
def test_student_numbers_keep_leading_zeros_and_are_never_padded() -> None:
    data = _raw_workbook(
        MINIMAL_HEADERS,
        [
            [clock_time(9), clock_time(12), "012345678", "MATH", "1020U X", "SHA 356"],
            [clock_time(9), clock_time(12), 12345678, "MATH", "1020U X", "SHA 356"],  # 8 digits
            [clock_time(9), clock_time(12), " 999700006 ", "MATH", "1020U X", "SHA 356"],
        ],
    )
    parsed = parse_schedule_bytes(data)
    assert "012345678" in parsed.index  # text keeps its leading zero
    assert "999700006" in parsed.index  # surrounding spaces trimmed
    assert len(parsed.index) == 2  # the 8-digit number is never padded into a match
    assert any(i.code is IssueCode.INVALID_STUDENT_NUMBER for i in parsed.issues)


# ===================================================================== step 4: rooms
@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("test center", "Test Centre"),
        ("TEST CENTRE", "Test Centre"),
        ("Test   Center", "Test Centre"),
        ("SHA 344", "Test Centre"),
        ("sas", "SAS Hallway"),
        ("SAS hallway", "SAS Hallway"),
        ("SHA356", "SHA 356"),
        ("sha  356", "SHA 356"),
        ("U Class", "U Class"),  # unknown: kept exactly, never guessed
        ("ZZZ 999", "ZZZ 999"),
    ],
)
def test_room_names_are_cleaned_deterministically(written: str, expected: str) -> None:
    data = _raw_workbook(
        MINIMAL_HEADERS, [[clock_time(9), clock_time(12), 999700010, "MATH", "1020U X", written]]
    )
    exam = parse_schedule_bytes(data).index["999700010"].assignments[0]
    assert exam.location is not None and exam.location.area == expected


def test_room_reference_is_kept_and_unverified_aliases_are_not_applied() -> None:
    table = CanonicalTable(
        aliases={"SAS": ("SAS HALLWAY", True), "U CLASS": ("SHA 356", False)},
        names={"SAS HALLWAY": "SAS Hallway", "SHA 356": "SHA 356"},
    )
    assert canonical_location(ExamLocation("sas", "Room 345"), table) == ExamLocation(
        "SAS Hallway", "Room 345"
    )
    # An UNVERIFIED alias never renames anything.
    assert canonical_location(ExamLocation("U Class"), table) == ExamLocation("U Class")
    assert canonical_location(ExamLocation("SAS"), None) == ExamLocation("SAS")  # no table
    assert normalize_alias("sha356") == "SHA 356"


# ===================================================================== step 5: quality
def test_multiple_exams_are_not_duplicates_but_identical_rows_are(tmp_path: Path) -> None:
    path = tmp_path / "w.xlsx"
    rows = [
        _row(999700020),
        _row(999700020, begin=clock_time(14), end=clock_time(17), code_title="2050U Arch"),
        _row(999700021),
        _row(999700021),  # exact duplicate
    ]
    write_workbook(rows, path)
    parsed = parse_schedule_bytes(path.read_bytes())
    assert len(parsed.index["999700020"].assignments) == 2  # two legitimate exams
    assert not parsed.index["999700020"].needs_staff
    assert len(parsed.index["999700021"].assignments) == 1  # merged
    assert any(i.code is IssueCode.DUPLICATE_ROW for i in parsed.issues)


def test_incomplete_records_are_kept_and_unknown_rooms_are_warnings(
    svc: PublishingService, data_dir: Path
) -> None:
    rows = [_row(999700030, test_room=None), _row(999700031, test_room="U Class")]
    _drop(data_dir, "day.xlsx", rows)
    draft = svc.stage("day.xlsx", STAFF)
    assert draft.state is DraftState.VALIDATED
    assert draft.summary is not None and draft.summary.unique_students == 2  # nobody lost
    statuses = {loc.label: loc.status for loc in draft.locations}
    assert statuses == {"(missing)": "missing", "U Class": "unknown"}


# ===================================================================== comparison guard
def test_comparison_and_significant_drop_need_acknowledgement(
    svc: PublishingService, data_dir: Path
) -> None:
    _drop(data_dir, "full.xlsx", build_rows(30, seed=11, edge_cases=False))
    svc.publish(svc.stage("full.xlsx", STAFF).draft_id, ADMIN)

    _drop(data_dir, "half.xlsx", build_rows(5, seed=11, edge_cases=False))
    small = svc.stage("half.xlsx", STAFF)
    assert small.summary is not None and small.summary.comparison is not None
    comparison = small.summary.comparison
    assert comparison.significant_drop
    assert comparison.records_delta < 0 and comparison.active_students > 0
    assert comparison.students_kept + comparison.students_removed == comparison.active_students

    active_before = svc.read_active_pointer()
    with pytest.raises(StateError, match="acknowledgement required"):
        svc.publish(small.draft_id, ADMIN)
    assert svc.read_active_pointer() == active_before  # nothing changed
    svc.publish(small.draft_id, ADMIN, acknowledge_drop=True)  # explicit: allowed


def test_a_normal_next_day_schedule_is_not_flagged(svc: PublishingService, data_dir: Path) -> None:
    _drop(data_dir, "day1.xlsx", build_rows(25, seed=1, edge_cases=False))
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    _drop(data_dir, "day2.xlsx", build_rows(25, seed=2, edge_cases=False))
    day2 = svc.stage("day2.xlsx", STAFF)
    assert day2.summary is not None and day2.summary.comparison is not None
    assert not day2.summary.comparison.significant_drop  # different students, normal size
    svc.publish(day2.draft_id, ADMIN)


# ===================================================================== folder import
def test_folder_import_creates_a_draft_and_never_publishes(
    svc: PublishingService, data_dir: Path
) -> None:
    clock = FakeClock()
    importer = _importer(svc, clock)
    _drop(data_dir, "monday.xlsx", build_rows(20, seed=3, edge_cases=False))

    assert importer.scan_once() == []  # first sight: wait for the copy to settle
    clock.now += 1
    assert importer.scan_once() == []  # still inside the settle time
    clock.now += 5
    [outcome] = importer.scan_once()
    assert outcome.status == "draft_created" and outcome.detail == "validated"
    draft = svc.get_draft(outcome.draft_id or "")
    assert draft.source == "folder" and draft.created_by.name == "incoming-folder"
    assert svc.read_active_pointer() is None  # NOTHING was published
    assert importer.scan_once() == []  # unchanged file: never processed twice
    assert not FOLDER_IMPORT_ACTOR.can(Permission.PUBLISH)


def test_folder_import_ignores_lock_hidden_and_non_excel_files(
    svc: PublishingService, data_dir: Path
) -> None:
    incoming = data_dir / "incoming"
    (incoming / "~$monday.xlsx").write_bytes(b"lock")
    (incoming / ".hidden.xlsx").write_bytes(b"x")
    (incoming / "notes.txt").write_text("not a workbook")
    (incoming / "old.xls").write_bytes(b"x")
    clock = FakeClock()
    assert _settled_scan(_importer(svc, clock), clock) == []
    assert svc.list_drafts() == []


def test_a_file_still_being_copied_waits_until_it_settles(
    svc: PublishingService, data_dir: Path
) -> None:
    clock = FakeClock()
    importer = _importer(svc, clock)
    path = _drop(data_dir, "growing.xlsx", build_rows(5, seed=4, edge_cases=False))
    importer.scan_once()
    clock.now += 10
    # The copy is still running: the file grows before the next scan.
    write_workbook(build_rows(25, seed=4, edge_cases=False), path)
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000))
    assert importer.scan_once() == []  # changed -> settle timer restarts
    clock.now += 10
    [outcome] = importer.scan_once()
    assert outcome.status == "draft_created"


def test_identical_bytes_under_another_name_are_a_duplicate(
    svc: PublishingService, data_dir: Path
) -> None:
    first = _drop(data_dir, "a.xlsx", build_rows(10, seed=5, edge_cases=False))
    clock = FakeClock()
    importer = _importer(svc, clock)
    [created] = _settled_scan(importer, clock)
    (data_dir / "incoming" / "copy of a.xlsx").write_bytes(first.read_bytes())
    [dup] = _settled_scan(importer, clock)
    assert dup.status == "duplicate" and dup.draft_id == created.draft_id
    assert len(svc.list_drafts()) == 1


def test_corrupt_and_oversized_files_never_crash_the_watcher(
    svc: PublishingService, data_dir: Path
) -> None:
    incoming = data_dir / "incoming"
    (incoming / "corrupt.xlsx").write_bytes(b"this is not a zip file")
    with open(incoming / "huge.xlsx", "wb") as handle:
        handle.truncate(11 * 1024 * 1024)  # over the 10 MB limit (sparse, instant)
    clock = FakeClock()
    importer = _importer(svc, clock)
    outcomes = {o.file: o for o in _settled_scan(importer, clock)}
    assert outcomes["huge.xlsx"].status == "refused"
    assert outcomes["huge.xlsx"].detail == "file_too_large"
    corrupt = outcomes["corrupt.xlsx"]
    assert corrupt.status == "draft_created" and corrupt.detail == "rejected"  # unpublishable
    assert svc.get_draft(corrupt.draft_id or "").state is DraftState.REJECTED
    assert _settled_scan(importer, clock) == []  # recorded once, not on every scan


def test_symbolic_links_are_refused(svc: PublishingService, data_dir: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.xlsx"
    write_workbook(build_rows(3, seed=6, edge_cases=False), outside)
    try:
        os.symlink(outside, data_dir / "incoming" / "link.xlsx")
    except (OSError, NotImplementedError):
        pytest.skip("creating symbolic links needs extra privileges on this Windows account")
    clock = FakeClock()
    [outcome] = _settled_scan(_importer(svc, clock), clock)
    assert outcome.status == "refused" and outcome.detail == "not_a_regular_file"
    assert svc.list_drafts() == []


def test_an_unexpected_error_is_recorded_and_watching_continues(
    svc: PublishingService, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _drop(data_dir, "boom.xlsx", build_rows(3, seed=7, edge_cases=False))

    def explode(*_: Any, **__: Any) -> Any:
        raise RuntimeError("disk on fire")

    monkeypatch.setattr(svc, "stage_upload", explode)
    clock = FakeClock()
    [outcome] = _settled_scan(_importer(svc, clock), clock)
    assert outcome.status == "error" and outcome.detail == "RuntimeError"


def test_only_one_importer_scans_at_a_time(svc: PublishingService, data_dir: Path) -> None:
    svc.paths.ensure()
    svc.paths.import_lock.write_text("{}")  # another importer is working
    _drop(data_dir, "x.xlsx", build_rows(3, seed=8, edge_cases=False))
    clock = FakeClock()
    assert _settled_scan(_importer(svc, clock), clock) == []
    svc.paths.import_lock.unlink()
    assert len(_settled_scan(_importer(svc, clock), clock)) == 1


def test_import_ledger_survives_restart(svc: PublishingService, data_dir: Path) -> None:
    _drop(data_dir, "x.xlsx", build_rows(3, seed=9, edge_cases=False))
    clock = FakeClock()
    assert len(_settled_scan(_importer(svc, clock), clock)) == 1
    # A brand-new process (service + importer) must not re-import the same file.
    restarted = PublishingService(data_dir)
    fresh_clock = FakeClock()
    assert _settled_scan(_importer(restarted, fresh_clock), fresh_clock) == []
    assert [i["status"] for i in restarted.import_status()] == ["draft_created"]


def test_folder_import_and_portal_upload_at_the_same_time(
    svc: PublishingService, data_dir: Path
) -> None:
    _drop(data_dir, "folder.xlsx", build_rows(10, seed=21, edge_cases=False))
    upload_path = data_dir.parent / "portal.xlsx"
    write_workbook(build_rows(10, seed=22, edge_cases=False), upload_path)
    clock = FakeClock()
    importer = _importer(svc, clock)
    importer.scan_once()
    clock.now += 10
    data = upload_path.read_bytes()
    threads = [
        threading.Thread(target=importer.scan_once),
        threading.Thread(target=lambda: svc.stage_upload(data, "portal.xlsx", STAFF)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    drafts = [d for d in svc.list_drafts() if not isinstance(d, str)]
    assert sorted(d.source or "" for d in drafts) == ["folder", "portal"]
    assert len({d.draft_id for d in drafts}) == 2


# ===================================================================== retention
def test_prune_removes_only_old_unpublished_drafts(data_dir: Path) -> None:
    current = {"t": datetime(2026, 1, 1, tzinfo=UTC)}
    svc = PublishingService(data_dir, clock=lambda: current["t"])
    _drop(data_dir, "old.xlsx", build_rows(5, seed=31, edge_cases=False))
    old = svc.stage("old.xlsx", STAFF)
    _drop(data_dir, "kept.xlsx", build_rows(5, seed=32, edge_cases=False))
    published = svc.stage("kept.xlsx", STAFF)
    svc.publish(published.draft_id, ADMIN)
    current["t"] += timedelta(days=100)

    assert svc.prune_drafts(ADMIN, 90, dry_run=True) == [old.draft_id]
    assert svc.get_draft(old.draft_id)  # dry run deleted nothing
    with pytest.raises(NotAuthorizedError):
        svc.prune_drafts(STAFF, 90, dry_run=False)
    assert svc.prune_drafts(ADMIN, 90, dry_run=False) == [old.draft_id]
    ids = {d.draft_id for d in svc.list_drafts() if not isinstance(d, str)}
    assert ids == {published.draft_id}  # the published draft and its version are kept
    assert svc.verify() == []


# ===================================================================== configuration
def test_data_folder_may_never_be_inside_a_served_folder(tmp_path: Path) -> None:
    served = tmp_path / "frontend-out"
    with pytest.raises(ValidationError, match="must not overlap a folder served"):
        make_settings(frontend_dist=served, data_dir=served / "data")
    with pytest.raises(ValidationError, match="must not overlap a folder served"):
        make_settings(staff_portal_dist=served, data_dir=served)
    assert make_settings(frontend_dist=served, data_dir=tmp_path / "TestCentreData")


# ===================================================================== staff API
@pytest.fixture
def admin_client(data_dir: Path) -> Iterator[TestClient]:
    settings = make_settings(
        env="development",
        admin_auth="development",
        data_dir=data_dir,
        staff_portal_dist=data_dir.parent / "no-portal",
    )
    with TestClient(create_admin_app(settings), base_url=ORIGIN, headers={"Origin": ORIGIN}) as c:
        yield c


def _sign_in(client: TestClient, identity: str) -> str:
    response = client.post(f"{API}/auth/dev-login", json={"identity": identity})
    assert response.status_code == 200
    return str(response.json()["csrf_token"])


def test_download_active_workbook_is_protected_and_exact(
    admin_client: TestClient, data_dir: Path
) -> None:
    assert admin_client.get(f"{API}/active/workbook").status_code == 401  # not signed in
    csrf = _sign_in(admin_client, "dev-admin")
    assert admin_client.get(f"{API}/active/workbook").status_code == 404  # nothing published

    path = data_dir.parent / "live.xlsx"
    write_workbook(build_rows(8, seed=41, edge_cases=False), path)
    headers = {"X-CSRF-Token": csrf, "X-Upload-Filename": "live schedule.xlsx"}
    draft = admin_client.post(f"{API}/drafts", content=path.read_bytes(), headers=headers).json()
    assert draft["source"] == "portal"
    published = admin_client.post(
        f"{API}/drafts/{draft['draft_id']}/publish",
        json={"confirm": True},
        headers={"X-CSRF-Token": csrf},
    )
    assert published.status_code == 200

    _sign_in(admin_client, "dev-staff")  # Staff may download too
    response = admin_client.get(f"{API}/active/workbook")
    assert response.status_code == 200
    assert response.content == path.read_bytes()  # exactly the approved bytes
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"] == 'attachment; filename="live_schedule.xlsx"'
    assert response.headers["content-type"].startswith("application/vnd.openxmlformats")


def test_staff_api_publish_needs_acknowledgement_for_a_big_drop(
    admin_client: TestClient, data_dir: Path
) -> None:
    headers = {"X-CSRF-Token": _sign_in(admin_client, "dev-admin")}

    def upload(rows: list[SyntheticRow], name: str) -> dict[str, Any]:
        path = data_dir.parent / name
        write_workbook(rows, path)
        response = admin_client.post(
            f"{API}/drafts",
            content=path.read_bytes(),
            headers=headers | {"X-Upload-Filename": name},
        )
        return dict(response.json())

    def publish(draft_id: str, **body: Any) -> Any:
        return admin_client.post(
            f"{API}/drafts/{draft_id}/publish", json={"confirm": True, **body}, headers=headers
        )

    full = upload(build_rows(30, seed=51, edge_cases=False), "full.xlsx")
    assert publish(full["draft_id"]).status_code == 200
    small = upload(build_rows(4, seed=51, edge_cases=False), "small.xlsx")
    assert small["summary"]["comparison"]["significant_drop"] is True
    listing = {d["draft_id"]: d for d in admin_client.get(f"{API}/drafts").json()}
    assert listing[small["draft_id"]]["significant_drop"] is True

    held = publish(small["draft_id"])
    assert held.status_code == 409 and "tick the confirmation box" in held.json()["detail"]
    assert publish(small["draft_id"], acknowledge_drop=True).status_code == 200


def test_imports_endpoint_lists_folder_outcomes(admin_client: TestClient, data_dir: Path) -> None:
    svc = PublishingService(data_dir)
    _drop(data_dir, "dropped.xlsx", build_rows(5, seed=61, edge_cases=False))
    clock = FakeClock()
    _settled_scan(_importer(svc, clock), clock)
    _sign_in(admin_client, "dev-staff")
    [item] = admin_client.get(f"{API}/imports").json()
    assert item["file"] == "dropped.xlsx" and item["status"] == "draft_created"
    assert set(item) == {  # no hash, no path
        "file",
        "size",
        "status",
        "detail",
        "draft_id",
        "at",
        "exam_date",
        "version_id",
    }
    assert item["exam_date"] is None  # a root-folder file: its date is never guessed
    assert admin_client.get(f"{API}/drafts").json()[0]["source"] == "folder"


def test_student_kiosk_cannot_reach_staff_or_workbook_routes(data_dir: Path) -> None:
    kiosk = create_app(make_settings(frontend_dist=data_dir.parent / "none", data_dir=data_dir))
    with TestClient(kiosk, base_url=KIOSK_ORIGIN) as k:
        for path in ("/api/v1/active/workbook", "/api/v1/imports", "/api/v1/drafts"):
            assert k.get(path).status_code == 404


# ===================================================================== offline + privacy
def test_whole_workflow_runs_offline_with_no_network_calls(
    svc: PublishingService, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    attempts: list[object] = []

    def no_network(*args: object, **kwargs: object) -> None:
        attempts.append(args)
        raise OSError("network disabled for this test")

    monkeypatch.setattr(socket.socket, "connect", no_network)
    monkeypatch.setattr(socket, "create_connection", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", no_network)

    clock = FakeClock()
    _drop(data_dir, "day1.xlsx", build_rows(15, seed=71, edge_cases=False))
    [imported] = _settled_scan(_importer(svc, clock), clock)
    v1 = svc.publish(imported.draft_id or "", ADMIN)
    _drop(data_dir, "day2.xlsx", build_rows(15, seed=72, edge_cases=False))
    [second] = _settled_scan(_importer(svc, clock), clock)
    svc.publish(second.draft_id or "", ADMIN)
    svc.rollback(v1.version_id, ADMIN)
    pointer = svc.read_active_pointer()
    assert pointer is not None and pointer.version_id == v1.version_id
    assert svc.verify() == []
    assert attempts == []  # not a single network connection was attempted


def test_no_student_numbers_in_ledger_audit_or_logs(
    svc: PublishingService, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    rows = build_rows(20, seed=81, edge_cases=True)
    numbers = {str(r.student_number) for r in rows if r.student_number}
    _drop(data_dir, "day.xlsx", rows)
    clock = FakeClock()
    with caplog.at_level("DEBUG"):
        [outcome] = _settled_scan(_importer(svc, clock), clock)
        svc.publish(outcome.draft_id or "", ADMIN)
    stored = (
        svc.paths.import_ledger.read_text()
        + svc.paths.audit.read_text()
        + caplog.text
        + "".join(p.read_text() for p in svc.paths.drafts.rglob("draft.json"))
    )
    assert numbers and not any(n in stored for n in numbers)
    assert ACCOMMODATION_SENTINEL not in stored


# ===================================================================== watcher inside the staff app
def _watching_app(data_dir: Path, **extra: Any) -> TestClient:
    options: dict[str, Any] = {
        "env": "development",
        "admin_auth": "development",
        "data_dir": data_dir,
        "staff_portal_dist": data_dir.parent / "no-portal",
        "staff_folder_import": True,
        "import_poll_seconds": 0.5,
        "import_settle_seconds": 0,
    }
    settings = make_settings(**(options | extra))
    (data_dir / "incoming").mkdir(parents=True, exist_ok=True)
    return TestClient(create_admin_app(settings), base_url=ORIGIN, headers={"Origin": ORIGIN})


def _wait_for_imports(client: TestClient, count: int, timeout: float = 15) -> list[dict[str, Any]]:
    """Poll the staff API (as the portal would) until `count` folder outcomes exist."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        items: list[dict[str, Any]] = client.get(f"{API}/imports").json()
        if len(items) >= count:
            return items
        time.sleep(0.1)
    raise AssertionError(f"expected {count} import(s) within {timeout} s")


def test_staff_app_imports_a_copied_workbook_automatically_and_never_publishes(
    data_dir: Path,
) -> None:
    with _watching_app(data_dir) as client:
        _sign_in(client, "dev-staff")
        (data_dir / "incoming" / "~$day1.xlsx").write_bytes(b"Excel lock file")  # ignored
        _drop(data_dir, "day1.xlsx", build_rows(6, seed=71, edge_cases=False))
        [item] = _wait_for_imports(client, 1)
        assert item["file"] == "day1.xlsx"
        assert item["status"] == "draft_created" and item["detail"] == "validated"
        [draft] = client.get(f"{API}/drafts").json()
        assert draft["source"] == "folder" and draft["state"] == "validated"
        assert client.get(f"{API}/active").json() is None  # nothing went live
        assert PublishingService(data_dir).read_active_pointer() is None
    assert len(_settled_imports(data_dir)) == 1  # the lock file was never recorded


def _settled_imports(data_dir: Path) -> list[str]:
    return [str(e["file"]) for e in PublishingService(data_dir).import_status()]


def test_staff_app_reports_an_invalid_workbook_and_keeps_serving(data_dir: Path) -> None:
    with _watching_app(data_dir) as client:
        _sign_in(client, "dev-admin")
        (data_dir / "incoming" / "broken.xlsx").write_bytes(b"this is not a workbook" * 10)
        [item] = _wait_for_imports(client, 1)
        assert item["file"] == "broken.xlsx"
        assert item["status"] in {"refused", "draft_created"}
        if item["status"] == "draft_created":
            assert item["detail"] == "rejected"
        assert client.get(f"{API}/dashboard").status_code == 200  # still serving
        _drop(data_dir, "good.xlsx", build_rows(4, seed=72, edge_cases=False))
        assert {i["file"] for i in _wait_for_imports(client, 2)} == {"broken.xlsx", "good.xlsx"}


def test_staff_app_imports_a_modified_file_once_and_an_unchanged_file_never(
    data_dir: Path,
) -> None:
    with _watching_app(data_dir) as client:
        _sign_in(client, "dev-staff")
        path = _drop(data_dir, "day.xlsx", build_rows(5, seed=73, edge_cases=False))
        _wait_for_imports(client, 1)
        time.sleep(1.5)  # three more scans of the unchanged file
        assert len(client.get(f"{API}/drafts").json()) == 1
        write_workbook(build_rows(7, seed=74, edge_cases=False), path)  # staff save a new copy
        os.utime(path, ns=(time.time_ns(), time.time_ns() + 1_000_000_000))
        deadline = time.monotonic() + 15
        while len(client.get(f"{API}/drafts").json()) < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
        drafts = client.get(f"{API}/drafts").json()
        assert len(drafts) == 2  # the new version of the file, imported once
        assert len({d["records"] for d in drafts}) == 2  # with its own (different) content
        assert client.get(f"{API}/active").json() is None


def test_folder_watcher_is_optional_and_stops_with_the_app(data_dir: Path) -> None:
    with _watching_app(data_dir, staff_folder_import=False) as client:
        assert client.app.state.folder_importer is None  # type: ignore[attr-defined]
    with _watching_app(data_dir) as client:
        assert client.app.state.folder_importer is not None  # type: ignore[attr-defined]
        assert any(t.name == "incoming-folder-import" for t in threading.enumerate())
    assert not any(
        t.name == "incoming-folder-import" and t.is_alive() for t in threading.enumerate()
    )


def test_kiosk_app_never_watches_the_incoming_folder(data_dir: Path) -> None:
    settings = make_settings(data_dir=data_dir, staff_folder_import=True)
    (data_dir / "incoming").mkdir(parents=True, exist_ok=True)
    _drop(data_dir, "day1.xlsx", build_rows(4, seed=75, edge_cases=False))
    with TestClient(create_app(settings), headers={"Origin": KIOSK_ORIGIN}):
        time.sleep(1)
    assert PublishingService(data_dir).list_drafts() == []
