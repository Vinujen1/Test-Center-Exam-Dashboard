"""Phase 7A staff API: authentication, authorisation, uploads, publishing. Synthetic only."""

from __future__ import annotations

import json
import logging
import threading
import zipfile
from collections.abc import Callable, Iterator
from dataclasses import replace
from datetime import time as clock_time
from functools import partial
from io import BytesIO
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.admin import main as admin_main
from app.admin.auth import SESSION_COOKIE, DevSessionProvider
from app.admin.main import create_admin_app
from app.admin.sessions import SessionStore
from app.main import create_app
from app.publishing.service import PublishingService
from app.schedule import parser as parser_module
from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    SyntheticRow,
    build_rows,
    write_workbook,
)
from tests.conftest import KIOSK_ORIGIN, make_settings

ORIGIN = "http://127.0.0.1:8100"
API = "/api/v1"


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


def _xlsx(rows: list[SyntheticRow], tmp_path: Path, name: str = "w.xlsx") -> bytes:
    path = tmp_path / name
    write_workbook(rows, path)
    return path.read_bytes()


def _numbers(rows: list[SyntheticRow]) -> set[str]:
    return {str(r.student_number) for r in rows if r.student_number}


def _clean(tmp_path: Path, seed: int = 1) -> tuple[bytes, list[SyntheticRow]]:
    rows = build_rows(25, seed=seed, edge_cases=False)
    return _xlsx(rows, tmp_path, f"clean{seed}.xlsx"), rows


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


def _settings(data_dir: Path, **extra: Any) -> Any:
    base: dict[str, Any] = {
        "env": "development",
        "admin_auth": "development",
        "data_dir": data_dir,
        "staff_portal_dist": data_dir / "none",
    }
    return make_settings(**(base | extra))


def _client(app: Any) -> TestClient:
    return TestClient(app, base_url=ORIGIN, headers={"Origin": ORIGIN})


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    with _client(create_admin_app(_settings(data_dir))) as c:
        yield c


class Staff:
    """A signed-in test client that sends its CSRF token on every state change."""

    def __init__(self, client: TestClient, identity: str) -> None:
        self.client = client
        response = client.post(f"{API}/auth/dev-login", json={"identity": identity})
        assert response.status_code == 200, response.text
        self.csrf: str = response.json()["csrf_token"]

    def get(self, path: str) -> httpx.Response:
        return self.client.get(f"{API}{path}")

    def post(
        self, path: str, *, headers: dict[str, str] | None = None, **kwargs: Any
    ) -> httpx.Response:
        merged = {"X-CSRF-Token": self.csrf, **(headers or {})}
        return self.client.post(f"{API}{path}", headers=merged, **kwargs)

    def upload(self, data: bytes, filename: str = "day1.xlsx") -> httpx.Response:
        return self.post("/drafts", content=data, headers={"X-Upload-Filename": filename})

    def publish(self, draft_id: str, **body: Any) -> httpx.Response:
        return self.post(f"/drafts/{draft_id}/publish", json={"confirm": True, **body})


# ===================================================================== fail closed
def test_development_sign_in_is_refused_outside_development() -> None:
    with pytest.raises(ValidationError, match="KIOSK_ENV=development"):
        make_settings(env="production", admin_auth="development")


def test_default_configuration_refuses_every_staff_request(data_dir: Path) -> None:
    settings = make_settings(staff_portal_dist=data_dir / "none", data_dir=data_dir)
    with _client(create_admin_app(settings)) as c:
        assert c.post(f"{API}/auth/dev-login", json={"identity": "dev-admin"}).status_code == 404
        for path in ("/dashboard", "/drafts", "/versions", "/rooms", "/auth/session"):
            response = c.get(f"{API}{path}")
            assert response.status_code == 503
            assert "not configured" in response.json()["detail"]


@pytest.mark.parametrize("path", ["/dashboard", "/drafts", "/versions", "/active", "/rooms"])
def test_unauthenticated_requests_get_401(client: TestClient, path: str) -> None:
    assert client.get(f"{API}{path}").status_code == 401


def test_unknown_identity_cannot_sign_in(client: TestClient) -> None:
    response = client.post(f"{API}/auth/dev-login", json={"identity": "root"})
    assert response.status_code == 400


def test_session_cookie_is_httponly_and_samesite_strict(client: TestClient) -> None:
    response = client.post(f"{API}/auth/dev-login", json={"identity": "dev-staff"})
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie


def test_roles_come_from_the_server_not_the_client(client: TestClient, tmp_path: Path) -> None:
    staff = Staff(client, "dev-staff")
    session = staff.get("/auth/session").json()
    assert session["roles"] == ["ExamSchedule.Staff"]
    assert "publish" not in session["permissions"]
    draft = staff.upload(_clean(tmp_path)[0]).json()
    forged = staff.post(
        f"/drafts/{draft['draft_id']}/publish",
        json={"confirm": True},
        headers={"X-Roles": "ExamSchedule.Admin", "X-User-Role": "admin"},
    )
    assert forged.status_code == 403


# ===================================================================== session lifetime
MINUTE, HOUR = 60, 3600


class _Clock:
    def __init__(self) -> None:
        self.now = 5000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def timed(data_dir: Path) -> Iterator[tuple[TestClient, _Clock, SessionStore]]:
    """A portal whose session clock the test controls (30 min idle, 8 h absolute)."""
    clock = _Clock()
    store = SessionStore(idle_seconds=30 * MINUTE, absolute_seconds=8 * HOUR, clock=clock)
    app = create_admin_app(_settings(data_dir), auth_provider=DevSessionProvider(store))
    with _client(app) as c:
        yield c, clock, store


def _with_cookie(client: TestClient, token: str) -> TestClient:
    """Replay a specific session id, as a stolen or stale cookie would be."""
    client.cookies.clear()
    client.cookies.set(SESSION_COOKIE, token, domain="127.0.0.1", path="/")
    return client


def test_valid_dev_login_reports_session_expiry(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    """Controlled clock: exact remaining seconds, whatever the real time does between
    sign-in and reading the expiry (Windows' monotonic clock ticks every ~15.6 ms)."""
    client, _, _ = timed
    response = client.post(f"{API}/auth/dev-login", json={"identity": "dev-staff"})
    assert response.status_code == 200
    body = response.json()
    assert body["identity"] == "dev-staff"
    assert body["idle_timeout_seconds"] == 30 * MINUTE
    assert body["idle_expires_in_seconds"] == 30 * MINUTE
    assert body["expires_in_seconds"] == 8 * HOUR
    assert "max-age=28800" in response.headers["set-cookie"].lower()
    session = client.get(f"{API}/auth/session").json()
    assert session["idle_timeout_seconds"] == 30 * MINUTE
    assert session["expires_in_seconds"] == 8 * HOUR  # clock has not moved


def test_session_settings_reach_the_portal(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The settings still go through the app's own provider choice; only the session
    # store's clock is frozen, so the remaining seconds are exact.
    frozen = partial(SessionStore, clock=_Clock())
    monkeypatch.setattr(admin_main, "SessionStore", frozen)
    settings = _settings(data_dir, staff_idle_minutes=5, staff_max_session_hours=2)
    with _client(create_admin_app(settings)) as c:
        body = c.post(f"{API}/auth/dev-login", json={"identity": "dev-staff"}).json()
    assert body["idle_expires_in_seconds"] == 5 * MINUTE
    assert body["expires_in_seconds"] == 2 * HOUR


def test_session_expires_after_30_minutes_idle(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, store = timed
    Staff(c, "dev-staff")
    clock.now += 30 * MINUTE - 1
    assert c.get(f"{API}/dashboard").status_code == 200  # this request is activity
    clock.now += 30 * MINUTE  # then 30 minutes of silence
    assert c.get(f"{API}/dashboard").status_code == 401
    assert len(store) == 0  # the expired session was removed, not just refused


def test_activity_refreshes_idle_expiry_but_not_absolute_expiry(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, _ = timed
    Staff(c, "dev-staff")
    clock.now += 20 * MINUTE
    session = c.get(f"{API}/auth/session").json()
    assert session["idle_expires_in_seconds"] == 30 * MINUTE  # refreshed
    assert session["expires_in_seconds"] == 8 * HOUR - 20 * MINUTE  # not extended


def test_session_ends_after_8_hours_despite_continuous_activity(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, _ = timed
    staff = Staff(c, "dev-admin")
    for _ in range(47):  # a request every 10 minutes for 7 h 50 min
        clock.now += 10 * MINUTE
        assert staff.get("/dashboard").status_code == 200
    clock.now += 10 * MINUTE  # exactly 8 hours after sign-in
    assert staff.get("/dashboard").status_code == 401
    assert staff.post("/auth/logout").status_code == 401  # state changes refused too


def test_expired_session_cookie_is_rejected_on_every_endpoint(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, _ = timed
    staff = Staff(c, "dev-admin")
    token = c.cookies.get(SESSION_COOKIE)
    assert token
    clock.now += 31 * MINUTE
    _with_cookie(c, token)
    for path in ("/auth/session", "/dashboard", "/drafts", "/active/workbook"):
        assert c.get(f"{API}{path}").status_code == 401
    upload = staff.post("/drafts", content=b"x", headers={"X-Upload-Filename": "a.xlsx"})
    assert upload.status_code == 401
    clock.now -= 31 * MINUTE  # even if the clock went back, the record is gone
    assert c.get(f"{API}/dashboard").status_code == 401


def test_sign_in_rotates_the_session_id(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, _, store = timed
    first = Staff(c, "dev-staff")
    old_token = c.cookies.get(SESSION_COOKIE)
    second = Staff(c, "dev-admin")  # same browser signs in again
    new_token = c.cookies.get(SESSION_COOKIE)
    assert old_token and new_token and new_token != old_token
    assert second.csrf != first.csrf
    assert len(store) == 1  # the earlier session was ended, not left alive
    assert _with_cookie(c, old_token).get(f"{API}/dashboard").status_code == 401
    assert _with_cookie(c, new_token).get(f"{API}/auth/session").json()["identity"] == ("dev-admin")


def test_planted_session_id_is_never_promoted(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, _, _ = timed
    _with_cookie(c, "attacker-chosen-value")
    Staff(c, "dev-staff")
    assert c.cookies.get(SESSION_COOKIE) != "attacker-chosen-value"


def test_logout_ends_the_session(client: TestClient) -> None:
    staff = Staff(client, "dev-admin")
    token = client.cookies.get(SESSION_COOKIE)
    assert token
    assert staff.post("/auth/logout").status_code == 204
    assert client.get(f"{API}/dashboard").status_code == 401
    # Replaying the old cookie after logout does not work either.
    assert _with_cookie(client, token).get(f"{API}/dashboard").status_code == 401


def test_csrf_token_is_still_required_on_a_fresh_session(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, _, _ = timed
    first = Staff(c, "dev-admin")
    Staff(c, "dev-admin")  # rotate: the first session's CSRF token must stop working
    response = c.post(f"{API}/auth/logout", headers={"X-CSRF-Token": first.csrf})
    assert response.status_code == 403


def test_failed_csrf_does_not_extend_the_idle_deadline(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, _ = timed
    Staff(c, "dev-admin")
    clock.now += 20 * MINUTE
    forged = c.post(f"{API}/auth/logout", headers={"X-CSRF-Token": "wrong"})
    assert forged.status_code == 403
    clock.now += 10 * MINUTE  # 30 min after the last ACCEPTED request
    assert c.get(f"{API}/dashboard").status_code == 401


def test_permission_refusal_still_counts_as_activity(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    """A signed-in user whose role refuses an action is still active (CSRF passed)."""
    c, clock, _ = timed
    staff = Staff(c, "dev-staff")
    clock.now += 20 * MINUTE
    assert staff.post("/versions/v-x/rollback", json={"confirm": True}).status_code == 403
    clock.now += 20 * MINUTE
    assert c.get(f"{API}/dashboard").status_code == 200


def test_stay_signed_in_refreshes_idle_but_cannot_pass_the_absolute_limit(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    """The portal's "Stay signed in" button is GET /auth/session."""
    c, clock, _ = timed
    staff = Staff(c, "dev-admin")
    for _ in range(47):
        clock.now += 10 * MINUTE
        assert staff.get("/auth/session").status_code == 200
    clock.now += 9 * MINUTE  # 7 h 59 min after sign-in
    session = staff.get("/auth/session").json()
    assert session["expires_in_seconds"] == MINUTE
    assert session["idle_expires_in_seconds"] == MINUTE  # capped, not 30 min
    clock.now += MINUTE
    assert staff.get("/auth/session").status_code == 401


def _deletes_session_cookie(response: httpx.Response) -> bool:
    cookie = response.headers.get("set-cookie", "").lower()
    return cookie.startswith(f"{SESSION_COOKIE}=") and "max-age=0" in cookie


def test_expired_session_cookie_is_cleared(
    timed: tuple[TestClient, _Clock, SessionStore],
) -> None:
    c, clock, _ = timed
    Staff(c, "dev-staff")
    clock.now += 30 * MINUTE
    response = c.get(f"{API}/dashboard")
    assert response.status_code == 401
    assert response.json()["detail"] == "Your session has ended. Please sign in again."
    assert _deletes_session_cookie(response)
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "path=/" in cookie
    assert c.cookies.get(SESSION_COOKIE) is None  # the client really dropped it


def test_unknown_session_cookie_is_cleared(client: TestClient) -> None:
    response = _with_cookie(client, "forged-or-stale").get(f"{API}/auth/session")
    assert response.status_code == 401
    assert _deletes_session_cookie(response)


def test_request_without_a_cookie_gets_no_cookie_header(client: TestClient) -> None:
    response = client.get(f"{API}/auth/session")
    assert response.status_code == 401
    assert response.json()["detail"] == "Please sign in to continue."
    assert "set-cookie" not in response.headers


def test_logout_clears_the_cookie(client: TestClient) -> None:
    staff = Staff(client, "dev-staff")
    response = staff.post("/auth/logout")
    assert response.status_code == 204
    assert _deletes_session_cookie(response)


# ===================================================================== CSRF / origin
def test_state_change_without_csrf_token_is_refused(client: TestClient, tmp_path: Path) -> None:
    Staff(client, "dev-admin")
    response = client.post(
        f"{API}/drafts", content=_clean(tmp_path)[0], headers={"X-Upload-Filename": "a.xlsx"}
    )
    assert response.status_code == 403
    assert "could not be verified" in response.json()["detail"]


def test_cross_site_origin_is_refused(client: TestClient) -> None:
    staff = Staff(client, "dev-admin")
    response = staff.post("/auth/logout", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403


# ===================================================================== permissions
def test_staff_can_upload_validate_and_view_but_not_publish_or_roll_back(
    client: TestClient, tmp_path: Path, data_dir: Path
) -> None:
    admin = Staff(client, "dev-admin")
    first = admin.upload(_clean(tmp_path, 1)[0]).json()
    v1 = admin.publish(first["draft_id"]).json()

    staff = Staff(client, "dev-staff")  # same browser, now signed in as staff
    draft = staff.upload(_clean(tmp_path, 2)[0]).json()
    assert draft["state"] == "validated"
    assert staff.post(f"/drafts/{draft['draft_id']}/validate").status_code == 200
    for path in ("/dashboard", "/drafts", f"/drafts/{draft['draft_id']}", "/versions", "/rooms"):
        assert staff.get(path).status_code == 200
    assert staff.publish(draft["draft_id"]).status_code == 403
    rollback = staff.post(f"/versions/{v1['version_id']}/rollback", json={"confirm": True})
    assert rollback.status_code == 403

    audit = (data_dir / "publish" / "audit.jsonl").read_text()
    assert audit.count('"access_denied"') == 2


# ===================================================================== upload + reports
def test_upload_report_counts_incomplete_unmatchable_conflicts(
    client: TestClient, tmp_path: Path
) -> None:
    rows = [
        _row(999400001),
        _row(999400002, test_room=None, begin=None),
        _row(None),
        _row(999400003),
        _row(999400003, test_room="Test Center", seat="Room 2"),
        _row(999400004),
        _row(999400004),
        _row(999400005, test_room="U Class"),
        *[_row(999400100 + i) for i in range(20)],
    ]
    response = Staff(client, "dev-staff").upload(_xlsx(rows, tmp_path))
    assert response.status_code == 201
    draft = response.json()
    summary = draft["summary"]
    assert draft["ready_to_publish"] is True
    assert summary["unique_students"] == 25
    assert summary["unmatchable_rows"] == 1 and summary["incomplete_rows"] == 1
    assert summary["issue_counts"]["conflicting_records"] == 1
    assert summary["issue_counts"]["duplicate_row"] == 1
    statuses = {loc["label"]: loc["status"] for loc in draft["locations"]}
    assert statuses["U Class"] == "unknown" and statuses["(missing)"] == "missing"
    text = json.dumps(draft)
    for secret in ("999400001", "Mockwell", "Jordan", ACCOMMODATION_SENTINEL, "Instructor"):
        assert secret not in text


def test_upload_never_publishes(client: TestClient, tmp_path: Path) -> None:
    staff = Staff(client, "dev-admin")
    staff.upload(_clean(tmp_path)[0])
    assert staff.get("/active").json() is None


def _not_a_workbook(_: Path) -> bytes:
    return b"not a workbook" * 50


def _no_ids(tmp_path: Path) -> bytes:
    return _xlsx([_row(None), _row(None)], tmp_path)


@pytest.mark.parametrize(
    ("make", "code"), [(_not_a_workbook, "not_xlsx"), (_no_ids, "no_matchable_rows")]
)
def test_invalid_workbooks_become_rejected_drafts(
    client: TestClient, tmp_path: Path, make: Callable[[Path], bytes], code: str
) -> None:
    staff = Staff(client, "dev-admin")
    draft = staff.upload(make(tmp_path)).json()
    assert draft["state"] == "rejected" and draft["rejection"]["code"] == code
    assert draft["ready_to_publish"] is False
    response = staff.publish(draft["draft_id"])
    assert response.status_code == 409
    assert "passed validation" in response.json()["detail"]


def test_macro_workbook_is_rejected(client: TestClient, tmp_path: Path) -> None:
    buffer = BytesIO(_clean(tmp_path)[0])
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr("xl/vbaProject.bin", b"x")
    draft = Staff(client, "dev-admin").upload(buffer.getvalue()).json()
    assert draft["rejection"]["code"] == "macros_present"


@pytest.mark.parametrize("name", ["notes.csv", "report.xlsm", "noext"])
def test_non_xlsx_upload_names_are_refused(client: TestClient, tmp_path: Path, name: str) -> None:
    response = Staff(client, "dev-admin").upload(_clean(tmp_path)[0], filename=name)
    assert response.status_code == 422
    assert "not a valid Excel workbook" in response.json()["detail"]


def test_empty_upload_is_refused(client: TestClient) -> None:
    assert Staff(client, "dev-admin").upload(b"").status_code == 422


def test_traversal_filename_cannot_choose_a_location(
    client: TestClient, tmp_path: Path, data_dir: Path
) -> None:
    hostile = "..%2F..%2F..%2Fescape.xlsx"
    draft = Staff(client, "dev-admin").upload(_clean(tmp_path)[0], filename=hostile).json()
    assert draft["original_filename"] == "escape.xlsx"
    assert not list(tmp_path.rglob("escape.xlsx"))
    assert not list(data_dir.parent.parent.glob("escape.xlsx"))


def test_oversized_upload_is_refused_before_reading(client: TestClient) -> None:
    big = b"PK" + b"\0" * (parser_module.MAX_FILE_BYTES + 10)
    assert Staff(client, "dev-admin").upload(big).status_code == 413


def test_small_endpoints_have_a_small_body_limit(client: TestClient) -> None:
    staff = Staff(client, "dev-admin")
    assert staff.post("/auth/logout", content=b"x" * 20_000).status_code == 413


# ===================================================================== publish + rollback
def test_publish_requires_explicit_confirmation(client: TestClient, tmp_path: Path) -> None:
    admin = Staff(client, "dev-admin")
    draft = admin.upload(_clean(tmp_path)[0]).json()
    for body in ({}, {"confirm": False}, {"confirm": "yes"}):
        response = admin.post(f"/drafts/{draft['draft_id']}/publish", json=body)
        assert response.status_code == 422
    assert admin.get("/active").json() is None


def test_full_publish_and_rollback_workflow(client: TestClient, tmp_path: Path) -> None:
    admin = Staff(client, "dev-admin")
    d1 = admin.upload(_clean(tmp_path, 1)[0], "day1.xlsx").json()
    response = admin.publish(d1["draft_id"], reason="Day 1")
    assert response.status_code == 200
    v1 = response.json()
    assert v1["is_active"] is True and v1["reason"] == "Day 1"

    again = admin.publish(d1["draft_id"])
    assert again.status_code == 409
    assert "already been published" in again.json()["detail"]

    d2 = admin.upload(_clean(tmp_path, 2)[0], "day2.xlsx").json()
    admin.publish(d2["draft_id"])
    versions = admin.get("/versions").json()
    assert [v["is_active"] for v in versions] == [True, False]

    rollback_url = f"/versions/{v1['version_id']}/rollback"
    bad = admin.post(rollback_url, json={"confirm": True, "reason": "id 999400001"})
    assert bad.status_code == 422
    rolled = admin.post(rollback_url, json={"confirm": True, "reason": "Wrong file"})
    assert rolled.status_code == 200
    active = admin.get("/active").json()
    assert active["version"]["version_id"] == v1["version_id"]
    assert active["action"] == "rollback" and active["reason"] == "Wrong file"

    dashboard = admin.get("/dashboard").json()
    assert dashboard["active"]["version"]["version_id"] == v1["version_id"]
    assert dashboard["counts"]["records"] == v1["summary"]["records"]
    labels = [a["label"] for a in dashboard["recent_activity"]]
    assert labels[0] == "Rolled back to an earlier version"
    assert "Published a schedule" in labels


def test_concurrent_publish_of_the_same_draft_publishes_once(
    client: TestClient, tmp_path: Path
) -> None:
    admin = Staff(client, "dev-admin")
    draft = admin.upload(_clean(tmp_path)[0]).json()
    codes: list[int] = []

    def go() -> None:
        codes.append(admin.publish(draft["draft_id"]).status_code)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 409, 409, 409]
    assert len(admin.get("/versions").json()) == 1


# ===================================================================== errors
@pytest.mark.parametrize("draft_id", ["d-20990101T000000Z-00000000", "not-an-id"])
def test_missing_or_malformed_ids_are_404(client: TestClient, draft_id: str) -> None:
    Staff(client, "dev-admin")
    response = client.get(f"{API}/drafts/{draft_id}")
    assert response.status_code == 404
    assert response.json()["detail"] == "That item could not be found."


def test_damaged_active_record_gives_a_friendly_message(
    client: TestClient, tmp_path: Path, data_dir: Path
) -> None:
    admin = Staff(client, "dev-admin")
    draft = admin.upload(_clean(tmp_path)[0]).json()
    admin.publish(draft["draft_id"])
    (data_dir / "publish" / "active.json").write_text("garbage")
    dashboard = admin.get("/dashboard").json()
    assert dashboard["active"] is None
    assert "contact IT" in dashboard["active_problem"]
    response = admin.get("/active")
    assert response.status_code == 500
    detail = response.json()["detail"]
    assert "Nothing was changed" in detail
    assert "\\" not in detail and "/" not in detail and "Traceback" not in detail


def test_all_staff_responses_are_no_store(client: TestClient) -> None:
    staff = Staff(client, "dev-staff")
    for path in ("/dashboard", "/drafts", "/rooms", "/auth/session"):
        assert staff.get(path).headers["cache-control"] == "no-store"


# ===================================================================== rooms
def test_room_status_is_read_only_and_reports_confirmed_routes(client: TestClient) -> None:
    staff = Staff(client, "dev-staff")
    rooms = staff.get("/rooms").json()
    assert rooms["routes_verified"] == 10  # confirmed by the project owner, 2026-11-24
    assert rooms["routes_pending"] == 0
    assert any(r["place_id"] == "SHA 356" for r in rooms["rooms"])
    # "SAS" / "SAS Hallway" -> the SAS Hallway AREA; no individual SAS room is ever aliased.
    assert rooms["unverified_aliases"] == []
    sas = {
        a["text"] for r in rooms["rooms"] if r["place_id"] == "SAS HALLWAY" for a in r["aliases"]
    }
    assert sas == {"SAS", "SAS HALLWAY"}
    assert not any("ROOM" in a["text"] for r in rooms["rooms"] for a in r["aliases"])
    assert staff.post("/rooms").status_code == 405


# ===================================================================== separation + privacy
def test_kiosk_has_no_staff_routes_and_portal_has_no_lookup(data_dir: Path) -> None:
    kiosk = create_app(make_settings(frontend_dist=data_dir / "none", data_dir=data_dir))
    with TestClient(kiosk, base_url=KIOSK_ORIGIN) as k:
        for path in ("/api/v1/dashboard", "/api/v1/drafts", "/api/v1/auth/dev-login"):
            assert k.post(path, json={}).status_code == 404
    with _client(create_admin_app(_settings(data_dir))) as c:
        assert c.post(f"{API}/lookup", json={"student_number": "999"}).status_code == 404


def test_no_student_data_in_logs_audit_or_responses(
    client: TestClient, tmp_path: Path, data_dir: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    rows = build_rows(30, seed=9, edge_cases=True)
    admin = Staff(client, "dev-admin")
    draft = admin.upload(_xlsx(rows, tmp_path)).json()
    admin.publish(draft["draft_id"])
    paths = ("/dashboard", "/drafts", f"/drafts/{draft['draft_id']}", "/versions", "/active")
    bodies = "\n".join(admin.get(p).text for p in paths)
    audit = (data_dir / "publish" / "audit.jsonl").read_text()
    everything = bodies + caplog.text + audit
    for number in _numbers(rows):
        assert number not in everything
    assert ACCOMMODATION_SENTINEL not in everything and "Mockwell" not in everything


def test_portal_and_kiosk_share_the_development_data_folder(
    client: TestClient, tmp_path: Path, data_dir: Path
) -> None:
    """Development arrangement: what the portal publishes, the local kiosk serves."""
    data, rows = _clean(tmp_path, 5)
    admin = Staff(client, "dev-admin")
    admin.publish(admin.upload(data).json()["draft_id"])
    kiosk = create_app(make_settings(frontend_dist=data_dir / "none", data_dir=data_dir))
    with TestClient(kiosk, base_url=KIOSK_ORIGIN) as k:
        number = sorted(_numbers(rows))[0]
        body = k.post("/api/v1/lookup", json={"student_number": number}).json()
    assert body["status"] == "found"
    assert PublishingService(data_dir).read_active_pointer() is not None
