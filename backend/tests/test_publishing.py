"""Phase 6: publishing engine, watcher, CLI and kiosk integration. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.publishing import service as service_module
from app.publishing.__main__ import main as cli
from app.publishing.auth import Actor
from app.publishing.errors import (
    IntegrityError,
    InvalidIdError,
    InvalidReasonError,
    MetadataError,
    NotAuthorizedError,
    NotFoundError,
    PublicationBusyError,
    SourceRejectedError,
    StateError,
)
from app.publishing.lock import PublicationLock
from app.publishing.models import DraftState, VersionRecord
from app.publishing.service import PublishingService
from app.publishing.watcher import PublicationWatcher, SyncResult
from app.schedule import parser as parser_module
from app.schedule.locations import MapStatus, classify
from app.schedule.models import ExamLocation
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    SyntheticRow,
    build_rows,
    write_workbook,
)
from tests.conftest import KIOSK_ORIGIN, make_settings

ADMIN = Actor(kind="test", name="admin", roles=frozenset({"ExamSchedule.Admin"}))
STAFF = Actor(kind="test", name="staff", roles=frozenset({"ExamSchedule.Staff"}))
NOBODY = Actor(kind="test", name="nobody")
URL = "/api/v1/lookup"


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


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "data" / "incoming").mkdir(parents=True)
    return tmp_path / "data"


@pytest.fixture
def svc(data_dir: Path) -> PublishingService:
    return PublishingService(data_dir, lock_timeout=2.0)


def _incoming(data_dir: Path, name: str, rows: list[SyntheticRow]) -> Path:
    path = data_dir / "incoming" / name
    write_workbook(rows, path)
    return path


def _day(data_dir: Path, name: str, seed: int) -> Path:
    return _incoming(data_dir, name, build_rows(25, seed=seed, edge_cases=False))


def _numbers(rows: list[SyntheticRow]) -> set[str]:
    return {str(r.student_number) for r in rows if r.student_number is not None}


def _versions(svc: PublishingService) -> list[VersionRecord]:
    return [v for v in svc.list_versions() if not isinstance(v, str)]


def _active_id(svc: PublishingService) -> str | None:
    pointer = svc.read_active_pointer()
    return pointer.version_id if pointer else None


def _all_metadata_text(data_dir: Path) -> str:
    publish = data_dir / "publish"
    return "\n".join(
        p.read_text(encoding="utf-8") for p in publish.rglob("*") if p.suffix in {".json", ".jsonl"}
    )


# ===================================================================== stage + validate
def test_stage_creates_validated_draft_and_never_publishes(
    svc: PublishingService, data_dir: Path
) -> None:
    source = _day(data_dir, "day1.xlsx", seed=1)
    before = hashlib.sha256(source.read_bytes()).hexdigest()
    draft = svc.stage("day1.xlsx", STAFF)

    assert draft.state is DraftState.VALIDATED
    assert draft.summary is not None and draft.summary.records > 0
    assert draft.summary.unique_students > 0
    assert svc.read_active_pointer() is None  # validation NEVER publishes
    assert hashlib.sha256(source.read_bytes()).hexdigest() == before  # source untouched
    assert source.exists()  # copied, not moved


def test_report_counts_incomplete_unmatchable_and_conflicts(
    svc: PublishingService, data_dir: Path
) -> None:
    rows = [
        _row(999300001),
        _row(999300002, test_room=None, begin=None),  # incomplete, kept
        _row(None),  # unmatchable
        _row(999300003),
        _row(999300003, test_room="Test Center", seat="Room 2"),  # conflict
        _row(999300004),
        _row(999300004),  # exact duplicate
        *[_row(999300100 + i) for i in range(20)],
    ]
    _incoming(data_dir, "mixed.xlsx", rows)
    draft = svc.stage("mixed.xlsx", STAFF)
    assert draft.state is DraftState.VALIDATED and draft.summary is not None
    assert draft.summary.unmatchable_rows == 1
    assert draft.summary.incomplete_rows == 1
    assert draft.summary.unique_students == 24  # every valid ID kept
    codes = draft.summary.issue_counts
    assert codes["conflicting_records"] == 1 and codes["duplicate_row"] == 1
    assert {i.category for i in draft.issues} == {"unmatchable", "incomplete", "review"}


def test_report_flags_unknown_rooms(svc: PublishingService, data_dir: Path) -> None:
    rows = [
        _row(999300001, test_room="SHA 356"),
        _row(999300002, test_room="SAS", seat="Room 345"),
        _row(999300003, test_room="U Class", seat="Room 12"),
        _row(999300004, test_room=None),
        _row(999300005, test_room="Test Center", seat="Room 2"),
    ]
    _incoming(data_dir, "rooms.xlsx", rows)
    statuses = {loc.label: loc.status for loc in svc.stage("rooms.xlsx", STAFF).locations}
    assert statuses == {
        "SHA 356": "mapped",
        # "SAS" = the SAS Hallway area (2026-11-24): shown on the map as the hallway,
        # never as a guessed "Room 345".
        "SAS Hallway - Room 345": "mapped",  # "SAS" cleaned to the official name
        "U Class - Room 12": "unknown",
        "(missing)": "missing",
        "Test Centre - Room 2": "mapped",
    }


def test_classify_reports_pending_aliases_as_unverified() -> None:
    # The shared alias file has no pending alias today; the rule is still enforced.
    aliases = {"SHA 356": True, "SAS ROOM 345": False}
    assert classify(ExamLocation("SAS", "Room 345"), aliases) is MapStatus.UNVERIFIED
    # A pending specific match never falls back to a verified area alias.
    assert classify(ExamLocation("SAS", "Room 345"), {**aliases, "SAS": True}) is (
        MapStatus.UNVERIFIED
    )
    assert classify(ExamLocation("sha  356"), aliases) is MapStatus.MAPPED
    assert classify(ExamLocation("U Class"), aliases) is MapStatus.UNKNOWN
    assert classify(None, aliases) is MapStatus.MISSING
    assert classify(ExamLocation("SHA 356"), None) is MapStatus.UNCHECKED


def test_file_with_no_valid_student_ids_is_rejected_and_unpublishable(
    svc: PublishingService, data_dir: Path
) -> None:
    _incoming(data_dir, "noids.xlsx", [_row(None), _row(None)])
    draft = svc.stage("noids.xlsx", STAFF)
    assert draft.state is DraftState.REJECTED
    assert draft.rejection is not None and draft.rejection.reason == "no_matchable_rows"
    with pytest.raises(StateError):
        svc.publish(draft.draft_id, ADMIN)
    assert svc.read_active_pointer() is None


def test_corrupt_workbook_is_rejected(svc: PublishingService, data_dir: Path) -> None:
    (data_dir / "incoming" / "bad.xlsx").write_bytes(b"not a zip file at all" * 20)
    draft = svc.stage("bad.xlsx", STAFF)
    assert draft.state is DraftState.REJECTED and draft.rejection is not None
    assert draft.rejection.reason == "not_xlsx"


def test_macro_workbook_is_rejected(svc: PublishingService, data_dir: Path) -> None:
    path = _day(data_dir, "macro.xlsx", seed=2)
    with zipfile.ZipFile(path, "a") as archive:
        archive.writestr("xl/vbaProject.bin", b"x")
    draft = svc.stage("macro.xlsx", STAFF)
    assert draft.rejection is not None and draft.rejection.reason == "macros_present"


def test_oversized_file_is_refused_before_any_draft_exists(
    svc: PublishingService, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _day(data_dir, "big.xlsx", seed=3)
    monkeypatch.setattr(parser_module, "MAX_FILE_BYTES", 100)
    with pytest.raises(SourceRejectedError, match="file_too_large"):
        svc.stage("big.xlsx", STAFF)
    assert svc.list_drafts() == []


# ===================================================================== path security
@pytest.mark.parametrize(
    "source",
    ["../outside.xlsx", "..\\outside.xlsx", "sub/../../outside.xlsx", "missing.xlsx"],
)
def test_sources_outside_incoming_are_refused(
    svc: PublishingService, data_dir: Path, source: str
) -> None:
    # A real workbook right next to the data folder: reachable only by "..".
    write_workbook(build_rows(5, seed=4, edge_cases=False), data_dir / "outside.xlsx")
    with pytest.raises(SourceRejectedError):
        svc.stage(source, STAFF)


def test_absolute_path_outside_incoming_is_refused(svc: PublishingService, tmp_path: Path) -> None:
    outside = tmp_path / "elsewhere.xlsx"
    write_workbook(build_rows(5, seed=5, edge_cases=False), outside)
    with pytest.raises(SourceRejectedError, match="incoming"):
        svc.stage(outside, STAFF)


def test_symlink_escaping_incoming_is_refused(svc: PublishingService, data_dir: Path) -> None:
    target = data_dir.parent / "secret.xlsx"
    write_workbook(build_rows(5, seed=6, edge_cases=False), target)
    link = data_dir / "incoming" / "innocent.xlsx"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("creating symlinks needs extra privileges on this Windows account")
    with pytest.raises(SourceRejectedError, match="incoming"):
        svc.stage("innocent.xlsx", STAFF)


@pytest.mark.parametrize("name", ["notes.csv", "~$day1.xlsx"])
def test_non_workbooks_and_excel_lock_files_are_refused(
    svc: PublishingService, data_dir: Path, name: str
) -> None:
    (data_dir / "incoming" / name).write_bytes(b"x")
    with pytest.raises(SourceRejectedError):
        svc.stage(name, STAFF)


@pytest.mark.parametrize("bad_id", ["../../etc", "v-..\\x", "d-20261210T000000Z-zzzzzzzz", ""])
def test_ids_are_validated_before_touching_the_filesystem(
    svc: PublishingService, bad_id: str
) -> None:
    with pytest.raises(InvalidIdError):
        svc.get_draft(bad_id)
    with pytest.raises(InvalidIdError):
        svc.publish(bad_id, ADMIN)
    with pytest.raises(InvalidIdError):
        svc.rollback(bad_id, ADMIN)


def test_unsafe_original_filename_is_sanitised(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day (1) & notes;.xlsx", seed=7)
    draft = svc.stage("day (1) & notes;.xlsx", STAFF)
    assert draft.original_filename == "day (1) _ notes_.xlsx"


# ===================================================================== authorisation
def test_staff_can_validate_but_not_publish_or_rollback(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=8)
    draft = svc.stage("day1.xlsx", STAFF)
    with pytest.raises(NotAuthorizedError):
        svc.publish(draft.draft_id, STAFF)
    version = svc.publish(draft.draft_id, ADMIN)
    with pytest.raises(NotAuthorizedError):
        svc.rollback(version.version_id, STAFF)


def test_actor_without_roles_can_do_nothing(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day1.xlsx", seed=9)
    with pytest.raises(NotAuthorizedError):
        svc.stage("day1.xlsx", NOBODY)


# ===================================================================== publish + versions
def test_publish_creates_immutable_version_and_active_pointer(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=10)
    draft = svc.stage("day1.xlsx", STAFF)
    version = svc.publish(draft.draft_id, ADMIN, reason="Exam day 1")

    pointer = svc.read_active_pointer()
    assert pointer is not None and pointer.version_id == version.version_id
    assert pointer.sha256 == version.sha256 == draft.sha256
    assert pointer.action == "publish" and pointer.previous_version_id is None
    stored = svc.paths.version_dir(version.version_id) / "schedule.xlsx"
    assert hashlib.sha256(stored.read_bytes()).hexdigest() == version.sha256
    assert version.reason == "Exam day 1"
    assert version.summary == draft.summary
    assert svc.get_draft(draft.draft_id).state is DraftState.PUBLISHED
    with pytest.raises(StateError):  # a draft publishes at most once
        svc.publish(draft.draft_id, ADMIN)


def test_incomplete_records_are_published_and_served(
    svc: PublishingService, data_dir: Path
) -> None:
    rows = [
        _row(999300001, test_room=None, begin=None, end=None, subject=None, code_title=None),
        *[_row(999300100 + i) for i in range(5)],
    ]
    _incoming(data_dir, "partial.xlsx", rows)
    svc.publish(svc.stage("partial.xlsx", STAFF).draft_id, ADMIN)
    store = ScheduleStore()
    assert PublicationWatcher(svc, store, interval=0).sync_once() is SyncResult.LOADED
    record = store.lookup("999300001")
    assert record is not None and record.assignments[0].location is None


def test_reason_must_not_contain_a_student_number(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day1.xlsx", seed=11)
    draft = svc.stage("day1.xlsx", STAFF)
    with pytest.raises(InvalidReasonError):
        svc.publish(draft.draft_id, ADMIN, reason="fix for 999300001")
    with pytest.raises(InvalidReasonError):
        svc.publish(draft.draft_id, ADMIN, reason="x" * 201)
    assert svc.read_active_pointer() is None


def test_tampered_draft_cannot_be_published(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day1.xlsx", seed=12)
    draft = svc.stage("day1.xlsx", STAFF)
    swapped = _day(data_dir, "other.xlsx", seed=13).read_bytes()
    (svc.paths.draft_dir(draft.draft_id) / "schedule.xlsx").write_bytes(swapped)
    with pytest.raises(IntegrityError):
        svc.publish(draft.draft_id, ADMIN)
    assert svc.read_active_pointer() is None


# ===================================================================== failure + atomicity
def test_failed_commit_keeps_previous_active_schedule(
    svc: PublishingService, data_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _day(data_dir, "day1.xlsx", seed=14)
    first = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    _day(data_dir, "day2.xlsx", seed=15)
    second_draft = svc.stage("day2.xlsx", STAFF)

    def crash(*_: object) -> None:
        raise OSError("simulated power loss during the commit")

    monkeypatch.setattr(service_module, "atomic_write_model", crash)
    with pytest.raises(OSError, match="power loss"):
        svc.publish(second_draft.draft_id, ADMIN)
    monkeypatch.undo()

    assert _active_id(svc) == first.version_id  # unchanged
    assert not svc.paths.lock.exists()  # lock released
    assert svc.verify() == []  # the orphan version is complete; nothing is corrupt


def test_interrupted_publish_leftovers_are_detected_and_recovered(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=16)
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    leftover = svc.paths.versions / ".staging-v-20261210T000000Z-deadbeef"
    leftover.mkdir()
    (leftover / "schedule.xlsx").write_bytes(b"half written")

    assert any("interrupted" in problem for problem in svc.verify())
    assert svc.recover(ADMIN) == [leftover.name]
    assert svc.verify() == []
    assert svc.read_active_pointer() is not None  # active schedule untouched


def test_readers_never_see_a_partial_active_file(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day1.xlsx", seed=17)
    _day(data_dir, "day2.xlsx", seed=18)
    drafts = [svc.stage(n, STAFF).draft_id for n in ("day1.xlsx", "day2.xlsx")]
    svc.publish(drafts[0], ADMIN)
    bad_reads: list[Exception] = []
    stop = threading.Event()

    def reader() -> None:
        while not stop.is_set():
            try:
                if svc.read_active_pointer() is None:
                    raise AssertionError("pointer vanished")
            except Exception as exc:  # noqa: BLE001
                bad_reads.append(exc)

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        svc.publish(drafts[1], ADMIN)
        for _ in range(5):
            other = next(v for v in _versions(svc) if v.version_id != _active_id(svc))
            svc.rollback(other.version_id, ADMIN)
    finally:
        stop.set()
        thread.join()
    assert bad_reads == []


# ===================================================================== concurrency
def test_concurrent_publishes_are_serialised(svc: PublishingService, data_dir: Path) -> None:
    for i in range(4):
        _day(data_dir, f"day{i}.xlsx", seed=20 + i)
    drafts = [svc.stage(f"day{i}.xlsx", STAFF).draft_id for i in range(4)]
    errors: list[Exception] = []

    def publish(draft_id: str) -> None:
        try:
            svc.publish(draft_id, ADMIN)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=publish, args=(d,)) for d in drafts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    versions = _versions(svc)
    assert len(versions) == 4
    assert _active_id(svc) in {v.version_id for v in versions}
    audit = [json.loads(line) for line in svc.paths.audit.read_text().splitlines()]
    published = [e for e in audit if e["event"] == "published"]
    assert len(published) == 4
    # Each publication names the one before it: one unbroken chain, no lost update.
    previous = [e["previous_version_id"] for e in published]
    assert previous[0] is None and previous[1:] == [e["version_id"] for e in published[:-1]]


def test_publish_fails_cleanly_if_another_process_holds_the_lock(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=30)
    draft = svc.stage("day1.xlsx", STAFF)
    svc.paths.lock.write_text("{}")  # another process is publishing right now
    quick = PublishingService(data_dir, lock_timeout=0.2)
    with pytest.raises(PublicationBusyError):
        quick.publish(draft.draft_id, ADMIN)
    assert svc.read_active_pointer() is None


def test_abandoned_lock_is_taken_over(tmp_path: Path) -> None:
    lock_file = tmp_path / ".publish.lock"
    lock_file.write_text("{}")
    old = time.time() - 3600
    os.utime(lock_file, (old, old))
    with PublicationLock(lock_file, timeout=0.5, stale_after=60):
        assert lock_file.exists()
    assert not lock_file.exists()


# ===================================================================== rollback
def test_rollback_reactivates_without_rewriting_history(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=40)
    _day(data_dir, "day2.xlsx", seed=41)
    v1 = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN, "day 1")
    v2 = svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN, "day 2")
    snapshot = {p: p.read_bytes() for p in svc.paths.versions.rglob("*") if p.is_file()}

    pointer = svc.rollback(v1.version_id, ADMIN, reason="day 2 file was wrong")
    assert pointer.version_id == v1.version_id
    assert pointer.action == "rollback" and pointer.previous_version_id == v2.version_id
    assert {p: p.read_bytes() for p in svc.paths.versions.rglob("*") if p.is_file()} == snapshot
    with pytest.raises(StateError, match="already active"):
        svc.rollback(v1.version_id, ADMIN)
    with pytest.raises(NotFoundError):
        svc.rollback("v-20200101T000000Z-00000000", ADMIN)


def test_rollback_to_tampered_version_is_refused(svc: PublishingService, data_dir: Path) -> None:
    _day(data_dir, "day1.xlsx", seed=42)
    _day(data_dir, "day2.xlsx", seed=43)
    v1 = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    v2 = svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN)
    stored = svc.paths.version_dir(v1.version_id) / "schedule.xlsx"
    stored.write_bytes(stored.read_bytes() + b"tampered")
    with pytest.raises(IntegrityError):
        svc.rollback(v1.version_id, ADMIN)
    assert _active_id(svc) == v2.version_id
    assert any(v1.version_id in p for p in svc.verify())


# ===================================================================== metadata damage
def test_damaged_active_pointer_is_detected_and_repaired_by_publishing(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=50)
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    svc.paths.active.write_text("{ not json")
    with pytest.raises(MetadataError):
        svc.read_active_pointer()
    assert any("active.json is damaged" in p for p in svc.verify())
    _day(data_dir, "day2.xlsx", seed=51)
    fresh = svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN)
    assert _active_id(svc) == fresh.version_id


def test_metadata_with_unexpected_fields_is_rejected(
    svc: PublishingService, data_dir: Path
) -> None:
    _day(data_dir, "day1.xlsx", seed=52)
    version = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    meta = svc.paths.version_dir(version.version_id) / "version.json"
    content = json.loads(meta.read_text())
    content["extra"] = "hand-edited"
    meta.write_text(json.dumps(content))
    with pytest.raises(MetadataError):
        svc.get_version(version.version_id)
    assert version.version_id in svc.list_versions()  # listed as damaged, no crash


def test_kiosk_keeps_running_with_damaged_active_pointer(
    svc: PublishingService, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _day(data_dir, "day1.xlsx", seed=53)
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    svc.paths.active.write_text("garbage")
    with _kiosk(data_dir) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post(URL, json={"student_number": "999300001"}).status_code == 503
    assert "active.json is unreadable" in caplog.text


# ===================================================================== privacy
def test_no_student_data_in_metadata_audit_or_logs(
    svc: PublishingService, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rows = build_rows(40, seed=60, edge_cases=True)
    _incoming(data_dir, "day1.xlsx", rows)
    _day(data_dir, "day2.xlsx", seed=61)
    v1 = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN, "day one")
    svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN)
    svc.rollback(v1.version_id, ADMIN)

    text = _all_metadata_text(data_dir) + caplog.text
    for number in _numbers(rows):
        assert number not in text
    for secret in (ACCOMMODATION_SENTINEL, "Mockwell", "Instructor", "Seat "):
        assert secret not in text


# ===================================================================== kiosk integration
def _kiosk(data_dir: Path) -> TestClient:
    settings = make_settings(frontend_dist=data_dir / "none", data_dir=data_dir)
    return TestClient(create_app(settings), base_url=KIOSK_ORIGIN)


def test_kiosk_loads_active_publication_at_startup(svc: PublishingService, data_dir: Path) -> None:
    rows = build_rows(20, seed=70, edge_cases=False)
    _incoming(data_dir, "day1.xlsx", rows)
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    number = sorted(_numbers(rows))[0]
    with _kiosk(data_dir) as client:  # a "restart": brand-new process state
        body = client.post(URL, json={"student_number": number}).json()
    assert body["status"] == "found"


def test_kiosk_with_nothing_published_returns_503(data_dir: Path) -> None:
    with _kiosk(data_dir) as client:
        assert client.post(URL, json={"student_number": "999300001"}).status_code == 503
    assert not (data_dir / "publish").exists()  # the kiosk never writes to the data folder


def test_running_kiosk_switches_on_publish_and_rollback(
    svc: PublishingService, data_dir: Path
) -> None:
    day1 = build_rows(20, seed=71, edge_cases=False)
    day2 = build_rows(20, seed=72, edge_cases=False)
    _incoming(data_dir, "day1.xlsx", day1)
    _incoming(data_dir, "day2.xlsx", day2)
    n1 = sorted(_numbers(day1) - _numbers(day2))[0]
    n2 = sorted(_numbers(day2) - _numbers(day1))[0]
    v1 = svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)

    app = create_app(make_settings(frontend_dist=data_dir / "none", data_dir=data_dir))
    watcher: PublicationWatcher = app.state.publication_watcher
    with TestClient(app, base_url=KIOSK_ORIGIN) as client:

        def status(number: str) -> str:
            return str(client.post(URL, json={"student_number": number}).json()["status"])

        assert (status(n1), status(n2)) == ("found", "not_found")

        svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN)
        assert watcher.sync_once() is SyncResult.LOADED  # what the 5 s poller does
        assert (status(n1), status(n2)) == ("not_found", "found")

        svc.rollback(v1.version_id, ADMIN)
        assert watcher.sync_once() is SyncResult.LOADED
        assert (status(n1), status(n2)) == ("found", "not_found")
        assert watcher.sync_once() is SyncResult.UNCHANGED


def test_background_poller_picks_up_a_publication(svc: PublishingService, data_dir: Path) -> None:
    rows = build_rows(10, seed=75, edge_cases=False)
    _incoming(data_dir, "day1.xlsx", rows)
    settings = make_settings(
        frontend_dist=data_dir / "none", data_dir=data_dir, publish_poll_seconds=1
    )
    number = sorted(_numbers(rows))[0]
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as client:
        assert client.post(URL, json={"student_number": number}).status_code == 503
        svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if client.post(URL, json={"student_number": number}).status_code == 200:
                break
            time.sleep(0.2)
        assert client.post(URL, json={"student_number": number}).json()["status"] == "found"


def test_watcher_keeps_serving_when_the_new_version_is_tampered(
    svc: PublishingService, data_dir: Path
) -> None:
    rows = build_rows(20, seed=73, edge_cases=False)
    _incoming(data_dir, "day1.xlsx", rows)
    _day(data_dir, "day2.xlsx", seed=74)
    svc.publish(svc.stage("day1.xlsx", STAFF).draft_id, ADMIN)
    store = ScheduleStore()
    watcher = PublicationWatcher(svc, store, interval=0)
    assert watcher.sync_once() is SyncResult.LOADED

    v2 = svc.publish(svc.stage("day2.xlsx", STAFF).draft_id, ADMIN)
    stored = svc.paths.version_dir(v2.version_id) / "schedule.xlsx"
    stored.write_bytes(stored.read_bytes()[:-10])  # damaged after publication
    assert watcher.sync_once() is SyncResult.FAILED
    assert store.lookup(sorted(_numbers(rows))[0]) is not None  # day 1 still served
    assert watcher.sync_once() is SyncResult.UNCHANGED  # no retry storm


def test_kiosk_api_exposes_no_publishing_endpoints(data_dir: Path) -> None:
    with _kiosk(data_dir) as client:
        for path in ("/api/v1/publish", "/api/v1/rollback", "/api/publish", "/api/v1/versions"):
            assert client.post(path, json={}).status_code == 404
            assert client.get(path).status_code == 404


# ===================================================================== CLI
def _first(prefix: str, text: str) -> str:
    return next(word for word in text.split() if word.startswith(prefix)).rstrip(".")


def test_cli_full_workflow(
    data_dir: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = build_rows(30, seed=80, edge_cases=True)
    _incoming(data_dir, "day1.xlsx", rows)
    _day(data_dir, "day2.xlsx", seed=81)
    base = ["--data-dir", str(data_dir)]

    assert cli([*base, "incoming"]) == 0
    assert cli([*base, "stage", "day1.xlsx"]) == 0
    staged = capsys.readouterr().out
    draft_id = _first("d-", staged)
    assert "VALIDATED" in staged and "unique student IDs" in staged

    monkeypatch.setattr("builtins.input", lambda _: "no")
    assert cli([*base, "publish", draft_id]) == 1  # declined at the prompt
    assert "Nothing was published" in capsys.readouterr().out

    assert cli([*base, "publish", draft_id, "--reason", "Exam day 1", "--yes"]) == 0
    v1 = _first("v-", capsys.readouterr().out.split("PUBLISHED")[1])
    assert cli([*base, "stage", "day2.xlsx"]) == 0
    d2 = _first("d-", capsys.readouterr().out)
    assert cli([*base, "publish", d2, "--yes"]) == 0
    assert cli([*base, "rollback", v1, "--yes", "--reason", "back to day 1"]) == 0
    assert cli([*base, "status"]) == 0
    assert cli([*base, "versions"]) == 0
    assert cli([*base, "verify"]) == 0
    transcript = capsys.readouterr().out
    assert f"ACTIVE  {v1}" in transcript

    assert cli([*base, "stage", "../../etc.xlsx"]) == 1
    assert "FAILED" in capsys.readouterr().err
    full_text = staged + transcript
    assert not any(number in full_text for number in _numbers(rows))


# ===================================================================== history ordering
def _publish_days(service: PublishingService, data_dir: Path, count: int) -> list[str]:
    ids = []
    for day in range(count):
        _day(data_dir, f"day{day}.xlsx", seed=500 + day)
        draft = service.stage(f"day{day}.xlsx", STAFF)
        ids.append(service.publish(draft.draft_id, ADMIN).version_id)
    return ids


def test_history_is_newest_first_even_when_versions_share_a_timestamp(data_dir: Path) -> None:
    # Regression: ids have one-second resolution + a random suffix, so publishes in the
    # same second used to be listed in random order (flaky admin workflow test).
    frozen = datetime(2026, 12, 10, 14, 30, tzinfo=UTC)
    service = PublishingService(data_dir, lock_timeout=2.0, clock=lambda: frozen)
    published = _publish_days(service, data_dir, 5)

    for _ in range(3):  # stable across repeated reads
        assert [v.version_id for v in _versions(service)] == published[::-1]
    times = [v.published_at for v in reversed(_versions(service))]
    assert times == sorted(times) and len(set(times)) == len(times)  # strictly increasing
    assert service.read_active_pointer().version_id == published[-1]  # type: ignore[union-attr]


def test_history_order_survives_a_clock_that_steps_backwards(data_dir: Path) -> None:
    # Every clock reading is one minute EARLIER than the previous one (e.g. NTP correction).
    start = datetime(2026, 12, 10, 14, 30, tzinfo=UTC)
    readings = iter(start - timedelta(minutes=i) for i in range(100))
    service = PublishingService(data_dir, lock_timeout=2.0, clock=lambda: next(readings))
    published = _publish_days(service, data_dir, 3)
    assert [v.version_id for v in _versions(service)] == published[::-1]
