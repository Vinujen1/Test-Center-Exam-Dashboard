"""Operations and end-to-end workflows (stabilisation phase). Synthetic data only.

Every test uses temporary folders; the project's data/ and logs/ are never touched.

    A  portal upload -> Admin publish -> kiosk serves it
    B  file in today's dated folder -> automatic publish -> kiosk serves it
    C  conflicting workbook rejected; the active schedule is unchanged
    D  importer restart (even with its ledger lost) duplicates nothing
    E  kiosk restart loads the active publication
    F  publish while the kiosk runs; both "iPads" see the same schedule
    G  rollback through the staff API; the kiosk follows
    H  exam date changes: future schedule goes live on its day, expires after it
    I  staff portal unreachable via the LAN address  (see also test_lan_mode.py)
    J  missing build / data folder, port conflict, invalid config -> clear diagnostics
"""

from __future__ import annotations

import json
import logging
import os
import socket
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock_time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

import app.__main__ as kiosk_entry
import app.runtime as runtime
from app.admin.main import create_admin_app
from app.config import BACKEND_DIR, Settings
from app.main import create_app
from app.publishing import importer as importer_module
from app.publishing.autoimport import DatedImporter
from app.publishing.importer import FolderImporter, _ImportLock
from app.publishing.service import PublishingService
from app.publishing.watcher import PublicationWatcher, SyncResult
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import ACCOMMODATION_SENTINEL, SyntheticRow, write_workbook
from tests.conftest import KIOSK_ORIGIN, make_settings
from tests.test_admin import ORIGIN, Staff

LOOKUP = "/api/v1/lookup"
LAN_IP = "10.150.34.72"
ALPHA, BRAVO, CHARLIE = "999300001", "999300002", "999300003"  # reserved synthetic range


def _row(student: str, **changes: object) -> SyntheticRow:
    base = SyntheticRow(
        begin=clock_time(9),
        end=clock_time(12),
        student_number=int(student),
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


def _xlsx(path: Path, *students: str, **changes: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    write_workbook([_row(s, **changes) for s in students], path)
    return path


def _settings(data_dir: Path, tmp_path: Path, **extra: Any) -> Settings:
    base: dict[str, Any] = {
        "env": "development",
        "admin_auth": "development",
        "data_dir": data_dir,
        "frontend_dist": tmp_path / "no-frontend",
        "staff_portal_dist": tmp_path / "no-portal",
        "log_dir": tmp_path / "logs",
    }
    return make_settings(**(base | extra))


def _found(kiosk: TestClient, student: str) -> bool:
    response = kiosk.post(LOOKUP, json={"student_number": student})
    assert response.status_code == 200, response.status_code
    return bool(response.json()["status"] == "found")


def _status(code: int, kiosk: TestClient, student: str) -> None:
    assert kiosk.post(LOOKUP, json={"student_number": student}).status_code == code


def _sync(app: Any) -> SyncResult:
    result: SyncResult = app.state.publication_watcher.sync_once()
    return result


def _folder_importer(svc: PublishingService, *, today: date | None = None) -> FolderImporter:
    clock = iter(range(0, 10_000, 10))  # every scan is 10 "seconds" after the last
    return FolderImporter(
        svc,
        settle_seconds=1,
        auto_dated=True,
        monotonic=lambda: float(next(clock)),
        today=(lambda: today) if today else date.today,
    )


def _scan_until_settled(importer: FolderImporter) -> list[Any]:
    """First scan notices the file, second (after settling) processes it."""
    return importer.scan_once() + importer.scan_once()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def svc(data_dir: Path) -> PublishingService:
    return PublishingService(data_dir)


@pytest.fixture
def kiosk(data_dir: Path, tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(_settings(data_dir, tmp_path, env="production", admin_auth="none"))
    with TestClient(app, base_url=KIOSK_ORIGIN) as client:
        yield client


# ====================================================================== workflows A-H


def test_a_portal_upload_needs_admin_then_kiosk_serves_it(
    data_dir: Path, tmp_path: Path, kiosk: TestClient
) -> None:
    _status(503, kiosk, ALPHA)  # nothing published yet: safe "not available"
    data = _xlsx(tmp_path / "upload.xlsx", ALPHA, BRAVO).read_bytes()
    with TestClient(
        create_admin_app(_settings(data_dir, tmp_path)), base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as portal:
        staff = Staff(portal, "dev-staff")
        draft = staff.upload(data, "day.xlsx").json()
        assert draft["state"] == "validated"
        assert staff.publish(draft["draft_id"]).status_code == 403  # Staff cannot publish
        _sync(kiosk.app)
        _status(503, kiosk, ALPHA)  # an unpublished draft is never served

        admin = Staff(portal, "dev-admin")
        assert admin.publish(draft["draft_id"], reason="Synthetic test").status_code == 200
    assert _sync(kiosk.app) is SyncResult.LOADED  # no restart
    assert _found(kiosk, ALPHA) and _found(kiosk, BRAVO)


def test_b_c_d_dated_folder_publishes_conflicts_change_nothing_and_restart_is_safe(
    data_dir: Path, tmp_path: Path, svc: PublishingService, kiosk: TestClient
) -> None:
    today = date.today()
    day = data_dir / "incoming" / today.isoformat()

    # B: today's folder -> live automatically, kiosk loads it while running.
    _xlsx(day / "morning.xlsx", ALPHA)
    outcomes = [e.status for e in _scan_until_settled(_folder_importer(svc))]
    assert outcomes == ["published"]
    assert _sync(kiosk.app) is SyncResult.LOADED
    assert _found(kiosk, ALPHA)
    active_before = (data_dir / "publish" / "active.json").read_bytes()
    versions_before = len(svc.list_versions())

    # C: same course for the same student, different room -> whole file rejected.
    _xlsx(day / "conflict.xlsx", ALPHA, BRAVO, test_room="SHA 361")
    importer = _folder_importer(svc)
    entries = _scan_until_settled(importer)
    assert [(e.file, e.status) for e in entries] == [("conflict.xlsx", "conflict")]
    assert "changed_record" in entries[0].detail  # a reason staff can act on
    assert (data_dir / "publish" / "active.json").read_bytes() == active_before
    assert len(svc.list_versions()) == versions_before
    _sync(kiosk.app)
    assert _found(kiosk, ALPHA) and not _found(kiosk, BRAVO)

    # A second, compatible file for the same day is COMBINED, not a replacement.
    _xlsx(day / "afternoon.xlsx", CHARLIE, begin=clock_time(14), end=clock_time(17))
    assert [e.status for e in _scan_until_settled(importer)] == ["published"]
    _sync(kiosk.app)
    assert _found(kiosk, ALPHA) and _found(kiosk, CHARLIE)
    versions_after_b = len(svc.list_versions())

    # D: a restarted importer skips handled files; even with the ledger LOST,
    # re-reading them publishes nothing new (records already in the day's schedule).
    assert _scan_until_settled(_folder_importer(svc)) == []
    (data_dir / "publish" / "import-ledger.json").unlink()
    replayed = _scan_until_settled(_folder_importer(svc))
    assert {e.status for e in replayed} <= {"no_new_records", "conflict"}
    assert len(svc.list_versions()) == versions_after_b


def test_e_kiosk_restart_loads_the_active_publication(
    data_dir: Path, tmp_path: Path, svc: PublishingService
) -> None:
    _xlsx(data_dir / "incoming" / date.today().isoformat() / "day.xlsx", ALPHA)
    _scan_until_settled(_folder_importer(svc))
    settings = _settings(data_dir, tmp_path, env="production", admin_auth="none")
    for _ in range(2):  # start, stop, start again: nothing is lost
        with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as kiosk:
            assert _found(kiosk, ALPHA)


def test_f_publish_while_running_and_both_ipads_see_the_same_schedule(
    data_dir: Path, tmp_path: Path, svc: PublishingService
) -> None:
    settings = _settings(
        data_dir, tmp_path, env="production", admin_auth="none", lan_enabled=True, lan_host=LAN_IP
    )
    app = create_app(settings)
    with (
        TestClient(app, base_url=f"http://{LAN_IP}:8000") as ipad1,
        TestClient(app, base_url=f"http://{LAN_IP}:8000") as ipad2,
    ):
        _status(503, ipad1, ALPHA)
        _xlsx(data_dir / "incoming" / date.today().isoformat() / "day.xlsx", ALPHA)
        _scan_until_settled(_folder_importer(svc))
        _sync(app)  # what the 5-second background poll does
        first = ipad1.post(LOOKUP, json={"student_number": ALPHA}).json()
        second = ipad2.post(LOOKUP, json={"student_number": ALPHA}).json()
    assert first == second and first["status"] == "found"


def test_g_rollback_through_the_staff_api_reaches_the_kiosk(
    data_dir: Path, tmp_path: Path, kiosk: TestClient
) -> None:
    with TestClient(
        create_admin_app(_settings(data_dir, tmp_path)), base_url=ORIGIN, headers={"Origin": ORIGIN}
    ) as portal:
        admin = Staff(portal, "dev-admin")
        versions = []
        for name, student in (("first.xlsx", ALPHA), ("second.xlsx", BRAVO)):
            draft = admin.upload(_xlsx(tmp_path / name, student).read_bytes(), name).json()
            versions.append(admin.publish(draft["draft_id"]).json()["version_id"])
        _sync(kiosk.app)
        assert _found(kiosk, BRAVO) and not _found(kiosk, ALPHA)

        response = admin.post(
            f"/versions/{versions[0]}/rollback", json={"confirm": True, "reason": "Wrong file"}
        )
        assert response.status_code == 200, response.text
    _sync(kiosk.app)
    assert _found(kiosk, ALPHA) and not _found(kiosk, BRAVO)
    # Nothing was deleted: the rolled-back-from version is still recoverable.
    assert {
        v.version_id
        for v in PublishingService(data_dir).list_versions()  # type: ignore[union-attr]
    } >= set(versions)


def test_h_future_schedule_goes_live_on_its_day_and_expires_after_it(
    svc: PublishingService,
) -> None:
    class Today:
        value = date(2026, 12, 9)

        def __call__(self) -> date:
            return self.value

    today = Today()
    exam_day = date(2026, 12, 10)
    importer = DatedImporter(svc, today=today)
    store = ScheduleStore()
    watcher = PublicationWatcher(svc, store, interval=5, today=today)
    path = svc.paths.incoming / "x.xlsx"
    _xlsx(path, ALPHA)

    assert importer.import_file(exam_day, "x.xlsx", path.read_bytes()).outcome == "scheduled"
    assert watcher.sync_once() is SyncResult.NONE  # stored, not live the day before
    assert store.active is None

    today.value = exam_day  # midnight: the staff app's next scan rolls the day over
    assert importer.roll_over() is not None
    assert watcher.sync_once() is SyncResult.LOADED
    assert store.lookup(ALPHA) is not None

    today.value = exam_day + timedelta(days=1)  # the exam day is over
    assert watcher.sync_once() is SyncResult.EXPIRED
    assert store.active is None  # withdrawn, even without the staff app
    # A file dropped for a day that has passed is refused.
    assert importer.import_file(exam_day, "x.xlsx", path.read_bytes()).outcome == "past_date"


def test_i_kiosk_on_the_lan_address_has_no_staff_routes(data_dir: Path, tmp_path: Path) -> None:
    settings = _settings(
        data_dir, tmp_path, env="production", admin_auth="none", lan_enabled=True, lan_host=LAN_IP
    )
    with TestClient(create_app(settings), base_url=f"http://{LAN_IP}:8000") as ipad:
        for path in ("/api/v1/drafts", "/api/v1/versions", "/api/v1/auth/session"):
            assert ipad.get(path).status_code == 404


# ====================================================================== importer hardening


def test_a_temporary_import_error_is_retried_later(
    svc: PublishingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [datetime(2026, 12, 3, 9, tzinfo=UTC)]
    ticks = iter(range(0, 10_000, 10))
    importer = FolderImporter(
        svc, settle_seconds=1, monotonic=lambda: float(next(ticks)), clock=lambda: now[0]
    )
    _xlsx(svc.paths.incoming / "day.xlsx", ALPHA)
    real_stage = svc.stage_upload

    def broken(*args: Any, **kwargs: Any) -> Any:
        raise OSError("disk busy")

    monkeypatch.setattr(svc, "stage_upload", broken)
    assert [e.status for e in _scan_until_settled(importer)] == ["error"]
    monkeypatch.setattr(svc, "stage_upload", real_stage)  # the problem goes away
    assert _scan_until_settled(importer) == []  # not hammered immediately
    now[0] += timedelta(seconds=importer_module.ERROR_RETRY_SECONDS + 1)
    assert [e.status for e in _scan_until_settled(importer)] == ["draft_created"]


def test_an_unreadable_dated_folder_does_not_stop_other_imports(
    svc: PublishingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    today = date.today()
    _xlsx(svc.paths.incoming / "root.xlsx", ALPHA)
    bad = svc.paths.incoming / (today + timedelta(days=1)).isoformat()
    bad.mkdir(parents=True)
    real_scandir = os.scandir

    def scandir(path: Any = ".") -> Any:
        if Path(path) == bad:
            raise PermissionError("access denied")
        return real_scandir(path)

    monkeypatch.setattr(importer_module.os, "scandir", scandir)
    assert [e.status for e in _scan_until_settled(_folder_importer(svc))] == ["draft_created"]


def test_an_abandoned_import_lock_is_taken_over_but_a_live_one_is_not(tmp_path: Path) -> None:
    path = tmp_path / "import.lock"
    path.write_text("{}", encoding="utf-8")
    assert _ImportLock(path).acquire() is False  # fresh: someone is scanning
    old = time.time() - importer_module.LOCK_STALE_SECONDS - 5
    os.utime(path, (old, old))
    lock = _ImportLock(path)
    assert lock.acquire() is True  # left by a crashed process: taken over
    os.utime(path, (old, old))
    lock.refresh()  # a long scan keeps its lock fresh
    assert time.time() - path.stat().st_mtime < 5
    lock.release()


def test_a_dated_refusal_keeps_its_exam_date(svc: PublishingService) -> None:
    day = date.today().isoformat()
    folder = svc.paths.incoming / day
    folder.mkdir(parents=True)
    (folder / "broken.xlsx").write_bytes(b"not a workbook")
    entries = _scan_until_settled(_folder_importer(svc))
    assert [(e.status, str(e.exam_date)) for e in entries] == [("rejected", day)]


def test_watcher_retries_after_a_transient_file_error(
    svc: PublishingService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _xlsx(svc.paths.incoming / date.today().isoformat() / "d.xlsx", ALPHA)
    _scan_until_settled(_folder_importer(svc))
    store = ScheduleStore()
    watcher = PublicationWatcher(svc, store, interval=5)
    real = svc.version_file

    def locked(version_id: str) -> Any:
        raise PermissionError("held by antivirus")

    monkeypatch.setattr(svc, "version_file", locked)
    assert watcher.sync_once() is SyncResult.FAILED  # no crash, nothing served wrongly
    monkeypatch.setattr(svc, "version_file", real)
    assert watcher.sync_once() is SyncResult.LOADED  # retried, not blacklisted
    assert watcher.last_result is SyncResult.LOADED and watcher.last_checked_at is not None


# ====================================================================== J: diagnostics


def test_relative_paths_do_not_depend_on_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # e.g. Task Scheduler starting in C:\Windows\System32
    settings = make_settings(data_dir=Path("../data"), log_dir=Path("../logs"))
    assert settings.data_dir == (BACKEND_DIR / "../data").resolve()
    assert settings.log_dir == (BACKEND_DIR / "../logs").resolve()


@pytest.mark.parametrize(
    "extra",
    [{"env": "production"}, {"env": "development", "lan_enabled": True, "lan_host": LAN_IP}],
)
def test_schedule_override_is_refused_outside_local_development(
    tmp_path: Path, extra: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError, match="KIOSK_SCHEDULE_PATH"):
        make_settings(schedule_path=tmp_path / "x.xlsx", **extra)


def test_invalid_configuration_gives_a_clear_message_without_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def invalid() -> Settings:
        return make_settings(lan_enabled=True, lan_host="8.8.8.8")

    monkeypatch.setattr(kiosk_entry, "get_settings", invalid)
    monkeypatch.setattr(runtime, "PROJECT_ROOT", tmp_path)
    assert kiosk_entry.main([]) == runtime.EXIT_INVALID_CONFIG
    text = (tmp_path / "logs" / "kiosk-startup-error.log").read_text(encoding="utf-8")
    assert "KIOSK_LAN_HOST" in text and "Fix backend/.env" in text
    assert "8.8.8.8" not in text  # values are never echoed
    assert "KIOSK_LAN_HOST" in capsys.readouterr().err


def test_port_conflict_is_reported_and_the_server_is_not_started(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        holder.listen()
        port = holder.getsockname()[1]
        assert runtime.check_bindable("127.0.0.1", port) == runtime.EXIT_PORT_IN_USE
    assert "already in use" in caplog.text


def test_entrypoint_stops_with_the_port_conflict_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[Any] = []
    monkeypatch.setattr(kiosk_entry.uvicorn, "run", lambda *a, **k: started.append(k))
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: make_settings())
    monkeypatch.setattr(kiosk_entry, "check_bindable", lambda *a, **k: runtime.EXIT_PORT_IN_USE)
    assert kiosk_entry.main([]) == runtime.EXIT_PORT_IN_USE
    assert started == []


def test_unassigned_lan_address_waits_then_explains(caplog: pytest.LogCaptureFixture) -> None:
    now = [0.0]
    naps: list[float] = []

    def nap(seconds: float) -> None:
        naps.append(seconds)
        now[0] += seconds

    # 192.0.2.0/24 is reserved for documentation: never assigned to this computer.
    code = runtime.check_bindable(
        "192.0.2.123", 18000, wait_seconds=20, poll_seconds=5, sleep=nap, monotonic=lambda: now[0]
    )
    assert code == runtime.EXIT_ADDRESS_UNAVAILABLE
    assert naps == [5, 5, 5, 5]
    assert "Waiting up to 20 s" in caplog.text
    assert "update KIOSK_LAN_HOST" in caplog.text


def test_unattended_start_never_auto_reloads(monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[dict[str, Any]] = []
    monkeypatch.setattr(kiosk_entry.uvicorn, "run", lambda *a, **k: runs.append(k))
    monkeypatch.setattr(kiosk_entry, "check_bindable", lambda *a, **k: None)
    monkeypatch.setattr(kiosk_entry, "get_settings", lambda: make_settings(env="development"))
    kiosk_entry.main([])
    kiosk_entry.main(["--no-reload"])
    assert [r["reload"] for r in runs] == [True, False]
    assert all(r["log_config"] is None for r in runs)  # uvicorn logs reach our log file


def test_log_files_rotate_with_bounded_retention(tmp_path: Path) -> None:
    settings = make_settings(log_dir=tmp_path / "logs", log_max_bytes=10_000, log_backup_count=2)
    path = runtime.configure_logging(settings, "kiosk")
    try:
        assert path == tmp_path / "logs" / "kiosk.log"
        for i in range(2_000):
            logging.getLogger("test.rotation").info("line %d with some padding text", i)
    finally:
        _remove_runtime_handlers()
    files = sorted(p.name for p in (tmp_path / "logs").iterdir())
    assert files == ["kiosk.log", "kiosk.log.1", "kiosk.log.2"]
    assert all((tmp_path / "logs" / f).stat().st_size <= 11_000 for f in files)


def _remove_runtime_handlers() -> None:
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, runtime._MARK, False):
            root.removeHandler(handler)
            handler.close()


def _read_status(log_dir: Path, service: str) -> dict[str, Any]:
    result: dict[str, Any] = json.loads(
        (log_dir / f"{service}-status.json").read_text(encoding="utf-8")
    )
    return result


def test_status_files_report_build_data_folder_and_schedule(tmp_path: Path, data_dir: Path) -> None:
    settings = _settings(data_dir, tmp_path)  # no frontend build, no data folder yet
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as kiosk:
        assert kiosk.get("/api/health").status_code == 200  # still starts
        _status(503, kiosk, ALPHA)  # missing data: safe "not available"
        running = _read_status(settings.log_dir, "kiosk")
    with TestClient(create_admin_app(settings), base_url=ORIGIN):
        staff = _read_status(settings.log_dir, "staff")
    stopped = _read_status(settings.log_dir, "kiosk")

    assert running["state"] == "running" and stopped["state"] == "stopped"
    assert running["frontend_build_found"] is False
    assert running["schedule_loaded"] is False and running["serving_version"] is None
    assert running["data_dir"] == staff["data_dir"] == str(data_dir.resolve())
    assert staff["portal_build_found"] is False and staff["auth_mode"] == "development"
    assert running["pid"] == os.getpid()


def test_status_files_and_logs_never_contain_student_numbers(
    tmp_path: Path, data_dir: Path, svc: PublishingService
) -> None:
    settings = _settings(data_dir, tmp_path, staff_folder_import=True, import_poll_seconds=0.5)
    path = runtime.configure_logging(settings, "kiosk")
    try:
        _xlsx(data_dir / "incoming" / date.today().isoformat() / "d.xlsx", ALPHA)
        _scan_until_settled(_folder_importer(svc))
        with TestClient(create_admin_app(settings), base_url=ORIGIN):
            pass
        with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as kiosk:
            assert _found(kiosk, ALPHA)
            _found(kiosk, "999399999")
    finally:
        _remove_runtime_handlers()
    assert path is not None
    for file in [path, *settings.log_dir.glob("*-status.json")]:
        text = file.read_text(encoding="utf-8")
        assert ALPHA not in text and "999399999" not in text and "Mockwell" not in text


def test_a_staff_stop_keeps_both_services_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """stop-services.ps1 writes <log_dir>/STOPPED; scheduled restarts must then do nothing."""
    import app.admin.__main__ as admin_entry

    settings = make_settings(log_dir=tmp_path / "logs")
    (tmp_path / "logs").mkdir()
    (tmp_path / "logs" / runtime.STOP_FLAG).write_text("stopped", encoding="utf-8")
    for module in (kiosk_entry, admin_entry):
        started: list[Any] = []
        monkeypatch.setattr(module.uvicorn, "run", lambda *a, s=started, **k: s.append(k))
        monkeypatch.setattr(module, "get_settings", lambda: settings)
        assert module.main([]) == 0
        assert started == []
