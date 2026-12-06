"""WINDOWS: a file held open by another process must not break the dated workflow.

Reproduces the incident of 2026-12-05 23:50:49 ("Dated import failed: PermissionError"):
the combined schedule was validated, its version folder was fully written under
versions/.staging-v-..., and then renaming that folder into place failed because another
process (antivirus / the Search indexer) still had the new schedule.xlsx open. Windows
refuses to rename a folder while any file inside it is open (WinError 5).

The locks here are REAL operating-system handles (no mocked exceptions), released by a
timer the way a scanner releases a file a moment later. Everything is checked through the
real staff importer and the RUNNING kiosk's lookup API, without restarting either.

SYNTHETIC student numbers only (999xxxxxx).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO

import pytest

from app.publishing import fsutil, importer, service
from app.publishing.paths import SCHEDULE_FILE
from tests.test_auto_import import Today, workbook
from tests.test_dated_workflow_e2e import A_MATH, ANA, B_PHYS, BEN, DAY, Site, exam

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file-sharing semantics")

HOLD_SECONDS = 0.4  # how long the "scanner" keeps the new file open
WriteFn = Callable[[Path, bytes], None]


class Scanner:
    """Opens the first schedule.xlsx written into a .staging-<kind>- folder (as antivirus
    does with a freshly written file) and closes it after `hold` seconds, or on release()."""

    def __init__(self, kind: str, hold: float | None) -> None:
        self._kind = kind
        self._hold = hold
        self._handles: list[IO[bytes]] = []
        self._timers: list[threading.Timer] = []
        self.opened = 0

    def wrap(self, write_new_file: WriteFn) -> WriteFn:
        def write_and_scan(path: Path, data: bytes) -> None:
            write_new_file(path, data)
            staging = path.parent.name.startswith(f".staging-{self._kind}-")
            if staging and path.name == SCHEDULE_FILE and self.opened == 0:
                handle = path.open("rb")  # a real OS handle on a file inside the folder
                self._handles.append(handle)
                self.opened += 1
                if self._hold is not None:
                    timer = threading.Timer(self._hold, handle.close)
                    self._timers.append(timer)
                    timer.start()

        return write_and_scan

    def release(self) -> None:
        for timer in self._timers:
            timer.cancel()
        for handle in self._handles:
            handle.close()


@pytest.fixture
def site(tmp_path: Path) -> Iterator[Site]:
    s = Site(tmp_path / "data", Today(DAY))
    try:
        yield s
    finally:
        s.stop_kiosk()


def _scan_with(monkeypatch: pytest.MonkeyPatch, scanner: Scanner) -> None:
    monkeypatch.setattr(service, "write_new_file", scanner.wrap(fsutil.write_new_file))


def _staging_leftovers(site: Site) -> list[str]:
    return [p.name for p in site.svc.paths.versions.iterdir() if p.name.startswith(".staging-")]


def _audit_events(site: Site) -> list[str]:
    lines = site.svc.paths.audit.read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["event"] for line in lines]


def _no_student_numbers(caplog: pytest.LogCaptureFixture) -> None:
    assert not any(n in r.getMessage() for r in caplog.records for n in (ANA, BEN))


# ------------------------------------------------------------------ the incident, fixed
def test_version_folder_briefly_open_is_published_and_found_without_restart(
    site: Site, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = DAY.isoformat()
    [first] = site.copy_in(folder, "morning.xlsx", workbook([A_MATH]))
    assert first.status == "published"
    site.found(ANA)
    before = site.svc.read_active_pointer()
    assert before is not None

    scanner = Scanner("v", hold=HOLD_SECONDS)
    _scan_with(monkeypatch, scanner)
    caplog.set_level(logging.INFO)
    [late] = site.copy_in(folder, "late.xlsx", workbook([B_PHYS]))

    assert scanner.opened == 1  # the version folder really was locked during publish
    assert (late.status, late.detail) == ("published", "added:1,duplicates:0")
    # The RUNNING kiosk serves the new student, and still serves the earlier one.
    assert exam(site.found(BEN))[3] == "SHA 356"
    assert exam(site.found(ANA))[3] == "SHA 361"
    # Atomic, audited once, rollback history intact (the previous version is kept).
    pointer = site.svc.read_active_pointer()
    assert pointer is not None
    assert pointer.version_id == late.version_id
    assert pointer.previous_version_id == before.version_id
    assert site.svc.get_version(before.version_id).sha256 == before.sha256
    assert _audit_events(site).count("published") == 2
    assert _staging_leftovers(site) == []
    # Diagnostics: WHICH operation on WHICH kind of path was retried; no student data.
    retried = [r.getMessage() for r in caplog.records if "retr" in r.getMessage()]
    assert any("rename_dir" in m and "versions/staging" in m for m in retried), retried
    _no_student_numbers(caplog)


def test_locked_beyond_the_retry_budget_fails_safely_then_the_next_scan_publishes(
    site: Site, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    folder = DAY.isoformat()
    site.copy_in(folder, "morning.xlsx", workbook([A_MATH]))
    before = site.svc.read_active_pointer()

    monkeypatch.setattr(fsutil, "_RETRY_ATTEMPTS", 3)  # keep the test fast
    scanner = Scanner("v", hold=None)  # held until released below
    _scan_with(monkeypatch, scanner)
    caplog.set_level(logging.INFO)
    try:
        [failed] = site.copy_in(folder, "late.xlsx", workbook([B_PHYS]))
    finally:
        scanner.release()

    # Bounded: it gave up, recorded an error, and NOTHING went live.
    assert (failed.status, failed.detail) == ("error", "PermissionError")
    assert site.svc.read_active_pointer() == before
    site.not_served(BEN)
    assert exam(site.found(ANA))[3] == "SHA 361"
    errors = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any(
        m.startswith("Dated import failed: PermissionError")
        and "rename_dir" in m
        and "versions/staging" in m
        for m in errors
    ), errors
    _no_student_numbers(caplog)

    # The handle is gone: the importer's own retry of an "error" publishes the same file.
    monkeypatch.setattr(importer, "ERROR_RETRY_SECONDS", 0.0)
    assert site.scan() == []  # the retried file must settle again first
    [retried] = site.scan()
    assert (retried.status, retried.detail) == ("published", "added:1,duplicates:0")
    assert exam(site.found(BEN))[3] == "SHA 356"
    assert exam(site.found(ANA))[3] == "SHA 361"
    assert _audit_events(site).count("published") == 2
    # Idempotent: scanning again changes nothing.
    pointer = site.svc.read_active_pointer()
    assert site.scan() == []
    assert site.svc.read_active_pointer() == pointer


def test_incoming_workbook_locked_by_its_writer_waits_then_publishes(site: Site) -> None:
    """A workbook still locked by the program writing it (byte-range lock, as a copy in
    progress holds it) is NOT an error: the importer waits, then imports it."""
    import msvcrt

    target = site.data_dir / "incoming" / DAY.isoformat()
    target.mkdir(parents=True)
    path = target / "morning.xlsx"
    data = workbook([A_MATH])
    path.write_bytes(data)
    with path.open("r+b") as writer:
        msvcrt.locking(writer.fileno(), msvcrt.LK_NBLCK, len(data))
        site.importer.scan_once()
        assert site.scan() == []  # locked: nothing recorded, not an error
        writer.seek(0)
        msvcrt.locking(writer.fileno(), msvcrt.LK_UNLCK, len(data))
    [entry] = site.scan()
    assert entry.status == "published"
    assert exam(site.found(ANA))[3] == "SHA 361"


def test_audit_log_briefly_locked_is_appended_after_retry(tmp_path: Path) -> None:
    import msvcrt

    log = tmp_path / "audit.jsonl"
    log.write_text('{"event": "earlier"}\n', encoding="utf-8")
    holder = log.open("r+b")
    msvcrt.locking(holder.fileno(), msvcrt.LK_NBLCK, 1 << 20)

    def unlock() -> None:
        holder.seek(0)
        msvcrt.locking(holder.fileno(), msvcrt.LK_UNLCK, 1 << 20)
        holder.close()

    timer = threading.Timer(HOLD_SECONDS, unlock)
    timer.start()
    try:
        fsutil.append_json_line(log, {"event": "later"})
    finally:
        timer.join()
    events = [json.loads(x)["event"] for x in log.read_text(encoding="utf-8").splitlines()]
    assert events == ["earlier", "later"]


class ExclusiveHandle:
    """CreateFileW with share mode 0: nobody else may open, write or delete the file
    (as a backup agent or log viewer can do) until close()."""

    def __init__(self, path: Path) -> None:
        import ctypes
        from ctypes import wintypes

        self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k.CreateFileW.restype = wintypes.HANDLE
        self._k.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]  # fmt: skip
        self._k.CloseHandle.argtypes = [wintypes.HANDLE]
        generic_read, open_existing, no_sharing = 0x80000000, 3, 0
        self._handle = self._k.CreateFileW(
            str(path), generic_read, no_sharing, None, open_existing, 0, None
        )
        assert self._handle not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._k.CloseHandle(self._handle)


def test_audit_log_held_exclusively_is_appended_after_retry(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    log = tmp_path / "publish" / "audit.jsonl"
    log.parent.mkdir()
    log.write_text('{"event": "earlier"}\n', encoding="utf-8")
    holder = ExclusiveHandle(log)
    timer = threading.Timer(HOLD_SECONDS, holder.close)
    caplog.set_level(logging.INFO)
    timer.start()
    try:
        fsutil.append_json_line(log, {"event": "later"})
    finally:
        timer.join()
        holder.close()
    events = [json.loads(x)["event"] for x in log.read_text(encoding="utf-8").splitlines()]
    assert events == ["earlier", "later"]
    assert any("append on audit-log succeeded after" in r.getMessage() for r in caplog.records)


def test_lock_that_cannot_be_removed_never_fails_a_committed_publish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from app.publishing.lock import PublicationLock

    monkeypatch.setattr(fsutil, "_RETRY_ATTEMPTS", 3)
    lock_file = tmp_path / ".publish.lock"
    holder: ExclusiveHandle | None = None
    with PublicationLock(lock_file, timeout=0.5, stale_after=60):
        holder = ExclusiveHandle(lock_file)  # e.g. a backup agent grabs it mid-publish
    # No exception escaped; the leftover is reported and later taken over as stale.
    assert holder is not None
    holder.close()
    assert lock_file.exists()
    assert any("could not be removed" in r.getMessage() for r in caplog.records)
    with PublicationLock(lock_file, timeout=0.5, stale_after=0):  # stale: taken over
        pass
    assert not lock_file.exists()


# ------------------------------------------------------------------ diagnostics
def test_describe_failure_names_operation_and_category_only(tmp_path: Path) -> None:
    folder = tmp_path / "publish" / "versions" / ".staging-v-20261206T045049Z-9f8bdbed"
    exc = PermissionError(13, "Access is denied", str(folder))
    fsutil.annotate_failure(exc, "rename_dir", folder, attempts=60)
    text = fsutil.describe_failure(exc)
    assert text.startswith("PermissionError") and "rename_dir" in text
    assert "versions/staging" in text and "60 attempt" in text
    assert str(tmp_path) not in text and "9f8bdbed" not in text
    try:  # wrapped errors (e.g. MetadataError from read_model) still report the cause
        raise RuntimeError("wrapper") from exc
    except RuntimeError as wrapped:
        assert "rename_dir" in fsutil.describe_failure(wrapped)
    assert fsutil.describe_failure(ValueError("x")) == "ValueError"


@pytest.mark.parametrize(
    ("parts", "category"),
    [
        (("publish", "versions", ".staging-v-x", "schedule.xlsx"), "versions/staging"),
        (("publish", "versions", ".staging-v-x"), "versions/staging"),
        (("publish", "drafts", ".staging-d-x"), "drafts/staging"),
        (("publish", "versions", "v-x", "version.json"), "versions"),
        (("publish", "drafts", "d-x", "draft.json"), "drafts"),
        (("publish", "active.json"), "active-pointer"),
        (("publish", ".active.json.ab12cd34.tmp"), "active-pointer"),
        (("publish", "dated", "2026-12-05.json"), "dated-head"),
        (("publish", "dated", ".2026-12-05.json.ab12cd34.tmp"), "dated-head"),
        (("publish", "received", "abc.xlsx"), "received"),
        (("publish", "audit.jsonl"), "audit-log"),
        (("publish", "import-ledger.json"), "import-ledger"),
        (("publish", ".import-ledger.json.ab12cd34.tmp"), "import-ledger"),
        (("publish", "import-history.jsonl"), "import-history"),
        (("publish", ".publish.lock"), "publication-lock"),
        (("publish", ".import.lock"), "import-lock"),
        (("incoming", "2026-12-05", "Jane Doe 999123456.xlsx"), "incoming"),
        (("elsewhere", "x.bin"), "other"),
    ],
)
def test_path_category(tmp_path: Path, parts: tuple[str, ...], category: str) -> None:
    assert fsutil.path_category(tmp_path.joinpath(*parts)) == category
