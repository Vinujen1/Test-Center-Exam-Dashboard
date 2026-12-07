"""END-TO-END against the REAL kiosk process: `python -m app --no-reload`, as Task
Scheduler starts it, with an isolated data folder and a free local port.

    copy a workbook into <tmp>/data/uploads/
        -> the running kiosk imports, publishes and verifies it by itself
        -> POST /api/v1/lookup (exactly what the Student Dashboard calls) finds the student
        -> a second workbook, no restart
        -> the process is killed (TerminateProcess on Windows) and started again: the
           schedule survives, nothing is imported twice

The process reads backend/.env like the real kiosk, so every setting that matters is
overridden here (development, loopback, no LAN/HTTPS, our temp folders).
SYNTHETIC student numbers only (999xxxxxx).
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.config import BACKEND_DIR, PROJECT_ROOT
from tests.test_auto_import import row, workbook

ANA, BEN = "999400101", "999400102"
A_MATH = row(ANA, 9, 12, "MATH", "1020U Calculus II", "SHA 361")
B_PHYS = row(BEN, 13, 15, "PHYS", "1010U Physics I", "SHA 356")
FRONTEND_BUILD = PROJECT_ROOT / "frontend" / "out"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class Kiosk:
    def __init__(self, tmp: Path) -> None:
        self.data = tmp / "data"
        self.logs = tmp / "logs"
        self.port = _free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.process: subprocess.Popen[bytes] | None = None
        self.env = os.environ | {
            "KIOSK_ENV": "development",
            "KIOSK_HOST": "127.0.0.1",
            "KIOSK_PORT": str(self.port),
            "KIOSK_LAN_ENABLED": "false",
            "KIOSK_HTTPS_ENABLED": "false",
            "KIOSK_ADMIN_AUTH": "none",
            "KIOSK_AUTO_IMPORT_DATED_FOLDERS": "false",
            "KIOSK_UPLOADS_AUTO_IMPORT": "true",
            "KIOSK_DATA_DIR": str(self.data),
            "KIOSK_LOG_DIR": str(self.logs),
            "KIOSK_FRONTEND_DIST": str(
                FRONTEND_BUILD if (FRONTEND_BUILD / "index.html").is_file() else tmp / "none"
            ),
            "KIOSK_IMPORT_POLL_SECONDS": "0.5",
            "KIOSK_IMPORT_SETTLE_SECONDS": "1",
            "KIOSK_PUBLISH_POLL_SECONDS": "1",
            "KIOSK_LOOKUP_MAX_REQUESTS": "600",
        }

    def start(self) -> None:
        self.process = subprocess.Popen(  # noqa: S603 - our own interpreter and module
            [sys.executable, "-m", "app", "--no-reload"],
            cwd=BACKEND_DIR,
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            assert self.process.poll() is None, "the kiosk exited during start-up"
            try:
                if self.get("/api/health")[0] == 200:
                    return
            except OSError:
                pass
            time.sleep(0.2)
        raise AssertionError("the kiosk did not start")

    def kill(self) -> None:
        """Windows: TerminateProcess, i.e. an abrupt stop, nothing cleaned up."""
        if self.process is not None:
            self.process.kill()
            self.process.wait(timeout=15)
            self.process = None

    def get(self, path: str) -> tuple[int, bytes]:
        with urllib.request.urlopen(self.base + path, timeout=5) as response:  # noqa: S310
            return response.status, response.read()

    def lookup(self, student: str) -> dict[str, Any]:
        request = urllib.request.Request(  # noqa: S310 - local test server
            self.base + "/api/v1/lookup",
            data=json.dumps({"student_number": student}).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:  # noqa: S310
                return {"http": response.status, **json.loads(response.read())}
        except urllib.error.HTTPError as exc:
            return {"http": exc.code, **json.loads(exc.read() or b"{}")}

    def found(self, student: str, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        result = self.lookup(student)
        while result.get("status") != "found" and time.monotonic() < deadline:
            time.sleep(0.25)
            result = self.lookup(student)
        assert result["http"] == 200 and result["status"] == "found", result
        return result

    def ledger(self) -> dict[str, Any]:
        path = self.data / "publish" / "uploads-ledger.json"
        return json.loads(path.read_text(encoding="utf-8"))["entries"]  # type: ignore[no-any-return]

    def wait_settled(self, count: int, timeout: float = 15.0) -> list[dict[str, Any]]:
        """The ledger has `count` files, all verified by the kiosk."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                entries = list(self.ledger().values())
            except (OSError, ValueError):
                entries = []
            if len(entries) == count and all(e["kiosk_verified"] for e in entries):
                return entries
            assert time.monotonic() < deadline, entries
            time.sleep(0.2)

    def versions(self) -> int:
        folder = self.data / "publish" / "versions"
        return len([p for p in folder.iterdir() if p.name.startswith("v-")])


@pytest.fixture
def kiosk(tmp_path: Path) -> Iterator[Kiosk]:
    server = Kiosk(tmp_path)
    server.start()
    try:
        yield server
    finally:
        server.kill()


def test_workbook_dropped_into_uploads_is_found_by_the_running_kiosk(kiosk: Kiosk) -> None:
    uploads = kiosk.data / "uploads"
    assert uploads.is_dir()  # created by the kiosk at start-up
    assert kiosk.lookup(ANA)["http"] == 503  # nothing published yet

    # 1. A workbook, copied the way File Explorer does it (written in pieces).
    data = workbook([A_MATH])
    with (uploads / "morning-exams.xlsx").open("wb") as target:
        target.write(data[:500])
        target.flush()
        time.sleep(0.6)
        target.write(data[500:])
    found = kiosk.found(ANA)
    [exam] = found["exams"]
    assert exam["course_code"] == "MATH 1020U"
    assert (exam["start_time"], exam["end_time"]) == ("09:00", "12:00")
    assert exam["location"]["area"] == "SHA 361"
    [entry] = kiosk.wait_settled(1)
    assert entry["status"] == "published" and entry["kiosk_loaded"] is True

    # 2. Another workbook, no restart: both students are served.
    (uploads / "afternoon-exams.xlsx").write_bytes(workbook([B_PHYS]))
    assert kiosk.found(BEN)["exams"][0]["location"]["area"] == "SHA 356"
    assert kiosk.found(ANA)["status"] == "found"
    kiosk.wait_settled(2)
    assert kiosk.versions() == 2
    status = (uploads / "IMPORT-STATUS.txt").read_text(encoding="utf-8")
    assert status.count("OK - imported for") == 2

    # 3. The Student Dashboard page itself is served by the same process (if built).
    if (FRONTEND_BUILD / "index.html").is_file():
        code, html = kiosk.get("/")
        assert code == 200 and b"<html" in html.lower()

    # 4. Killed and started again: the schedule survives; nothing is imported twice.
    kiosk.kill()
    kiosk.start()
    assert kiosk.found(ANA)["status"] == "found"
    assert kiosk.found(BEN)["status"] == "found"
    time.sleep(3)  # several scans of the unchanged folder
    assert kiosk.versions() == 2

    # 5. Status for staff: kiosk-status.json reports the importer as running.
    deadline = time.monotonic() + 20
    while True:
        try:
            st = json.loads((kiosk.logs / "kiosk-status.json").read_text(encoding="utf-8"))
            if st.get("uploads_importer_running") is True:
                break
        except (OSError, ValueError):
            pass
        assert time.monotonic() < deadline, "kiosk-status.json never reported the importer"
        time.sleep(0.5)
