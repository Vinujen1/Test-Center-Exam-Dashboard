"""POST /api/v1/lookup end-to-end through the real app (synthetic data only)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from dataclasses import replace
from datetime import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.dependencies import RATE_LIMITED_TEXT
from app.api.lookup import UNAVAILABLE_TEXT
from app.main import INVALID_INPUT_TEXT, create_app
from app.schedule.models import NOT_FOUND_TEXT, SEE_STAFF_TEXT
from app.schedule.store import ScheduleStore
from devtools.synthetic_schedule import (
    ACCOMMODATION_SENTINEL,
    FACULTY,
    SyntheticRow,
    write_workbook,
)
from tests.conftest import KIOSK_ORIGIN, make_settings

URL = "/api/v1/lookup"

SINGLE = "999200001"  # one complete exam
MULTI = "999200002"  # two exams, listed out of order in the sheet
NO_ROOM = "999200003"  # Test Room blank
CONFLICT = "999200004"  # same course twice, different rooms
END_BEFORE = "999200005"  # end time before start time
PARTIAL = "999200006"  # only the student number is filled in
UNKNOWN = "999299999"  # valid format, not in the schedule
FILLERS = [str(999_200_100 + i) for i in range(10)]

RESPONSE_KEYS = {"status", "student_number", "exams", "needs_staff", "message"}
EXAM_KEYS = {"course_code", "course_title", "start_time", "end_time", "location"}


def _row(student: str, **changes: object) -> SyntheticRow:
    base = SyntheticRow(
        begin=time(9, 0),
        end=time(12, 0),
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


def _schedule_rows() -> list[SyntheticRow]:
    return [
        _row(SINGLE),
        _row(
            MULTI,
            begin=time(14),
            end=time(17),
            subject="SOFE",
            code_title="3980U Software Quality",
            test_room="SAS",
            seat="Room 345",
        ),  # fmt: skip
        _row(MULTI),
        _row(NO_ROOM, test_room=None, seat="Seat 3"),
        _row(CONFLICT),
        _row(CONFLICT, test_room="Test Center", seat="Room 2"),
        _row(END_BEFORE, begin=time(12), end=time(9)),
        _row(
            PARTIAL, begin=None, end=None, subject=None, code_title=None, test_room=None, seat=None
        ),  # fmt: skip
        *[_row(f) for f in FILLERS],
    ]


@pytest.fixture
def schedule_file(tmp_path: Path) -> Path:
    path = tmp_path / "synthetic-day.xlsx"
    write_workbook(_schedule_rows(), path)
    return path


@pytest.fixture
def store(schedule_file: Path) -> ScheduleStore:
    store = ScheduleStore()
    store.load(schedule_file)
    return store


def _client(tmp_path: Path, store: ScheduleStore, **settings: object) -> TestClient:
    limits: dict[str, object] = {"lookup_max_requests": 600}
    limits.update(settings)
    app = create_app(
        make_settings(env="production", frontend_dist=tmp_path / "none", **limits),
        schedule_store=store,
    )
    return TestClient(app, base_url=KIOSK_ORIGIN)


@pytest.fixture
def api(tmp_path: Path, store: ScheduleStore) -> Iterator[TestClient]:
    with _client(tmp_path, store) as client:
        yield client


def _lookup(client: TestClient, number: object) -> dict[str, object]:
    response = client.post(URL, json={"student_number": number})
    assert response.status_code == 200, response.text
    body: dict[str, object] = response.json()
    return body


# ------------------------------------------------------------------ found
def test_single_exam(api: TestClient) -> None:
    assert _lookup(api, SINGLE) == {
        "status": "found",
        "student_number": SINGLE,
        "exams": [
            {
                "course_code": "MATH 1020U",
                "course_title": "Calculus II",
                "start_time": "09:00",
                "end_time": "12:00",
                "location": {"area": "SHA 356", "room": None},  # "Seat 7" never appears
            }
        ],
        "needs_staff": False,
        "message": None,
    }


def test_multiple_exams_sorted_by_start(api: TestClient) -> None:
    body = _lookup(api, MULTI)
    exams = body["exams"]
    assert isinstance(exams, list)
    assert [e["start_time"] for e in exams] == ["09:00", "14:00"]
    # "SAS" is cleaned to the official area name; the room reference is kept.
    assert exams[1]["location"] == {"area": "SAS Hallway", "room": "Room 345"}
    assert body["needs_staff"] is False


def test_input_is_normalised_with_the_shared_rule(api: TestClient) -> None:
    assert _lookup(api, f"  {SINGLE} ")["student_number"] == SINGLE


# ------------------------------------------------------------------ missing / conflicting
def test_missing_room_returns_null_location_and_staff_message(api: TestClient) -> None:
    body = _lookup(api, NO_ROOM)
    exams = body["exams"]
    assert isinstance(exams, list)
    assert exams[0]["location"] is None
    assert exams[0]["course_code"] == "MATH 1020U"  # rest preserved
    assert body["needs_staff"] is True and body["message"] == SEE_STAFF_TEXT


def test_conflicting_records_are_both_returned_and_flagged(api: TestClient) -> None:
    body = _lookup(api, CONFLICT)
    exams = body["exams"]
    assert isinstance(exams, list) and len(exams) == 2
    assert body["needs_staff"] is True and body["message"] == SEE_STAFF_TEXT


def test_end_before_start_keeps_start_nulls_end(api: TestClient) -> None:
    body = _lookup(api, END_BEFORE)
    exams = body["exams"]
    assert isinstance(exams, list)
    assert (exams[0]["start_time"], exams[0]["end_time"]) == ("12:00", None)
    assert body["needs_staff"] is True


def test_record_with_only_a_number_returns_all_nulls(api: TestClient) -> None:
    body = _lookup(api, PARTIAL)
    assert body["status"] == "found"
    assert body["exams"] == [dict.fromkeys(EXAM_KEYS)]
    assert body["needs_staff"] is True


# ------------------------------------------------------------------ not found
def test_unknown_number_gets_consistent_not_found(api: TestClient) -> None:
    assert _lookup(api, UNKNOWN) == {
        "status": "not_found",
        "student_number": UNKNOWN,
        "exams": [],
        "needs_staff": True,
        "message": NOT_FOUND_TEXT,
    }


def test_found_and_not_found_share_one_shape(api: TestClient) -> None:
    assert set(_lookup(api, SINGLE)) == set(_lookup(api, UNKNOWN)) == RESPONSE_KEYS


# ------------------------------------------------------------------ invalid input (422)
@pytest.mark.parametrize(
    "payload",
    [
        {"student_number": "12345"},
        {"student_number": "9992000011"},
        {"student_number": "abc123456"},
        {"student_number": "999-200-001"},
        {"student_number": ""},
        {"student_number": "９" * 9},  # full-width digits
        {"student_number": 999200001},  # JSON number, not a string
        {"student_number": None},
        {"student_number": "9" * 5000},
        {},
        {"student_number": SINGLE, "name": "extra field"},
        [SINGLE],
    ],
)
def test_invalid_input_is_422_with_generic_message(api: TestClient, payload: object) -> None:
    response = api.post(URL, json=payload)
    assert response.status_code == 422
    assert response.json() == {"detail": INVALID_INPUT_TEXT}
    assert "999200001" not in response.text and "12345" not in response.text  # no echo


def test_non_json_body_is_rejected(api: TestClient) -> None:
    # A cross-site HTML form could send text/plain; it must not be treated as JSON.
    response = api.post(
        URL, content=f'{{"student_number": "{SINGLE}"}}', headers={"content-type": "text/plain"}
    )
    assert response.status_code == 422


def test_get_is_not_allowed(api: TestClient) -> None:
    assert api.get(URL).status_code == 405
    assert api.get(f"{URL}?student_number={SINGLE}").status_code == 405


# ------------------------------------------------------------------ privacy
def test_response_never_contains_sensitive_or_other_students_data(api: TestClient) -> None:
    for number in (SINGLE, MULTI, NO_ROOM, CONFLICT, END_BEFORE, PARTIAL, UNKNOWN):
        text = api.post(URL, json={"student_number": number}).text
        for secret in (ACCOMMODATION_SENTINEL, *FACULTY, "Mockwell", "Jordan", "Seat", "WS "):
            assert secret not in text, f"{secret!r} leaked for {number}"
        others = {SINGLE, MULTI, NO_ROOM, CONFLICT, END_BEFORE, PARTIAL, *FILLERS} - {number}
        assert not any(other in text for other in others)


def test_student_numbers_never_logged(api: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    for number in (SINGLE, UNKNOWN, "12345"):
        api.post(URL, json={"student_number": number})
    assert "Lookup completed" in caplog.text
    assert SINGLE not in caplog.text and UNKNOWN not in caplog.text


# ------------------------------------------------------------------ headers
@pytest.mark.parametrize("payload", [{"student_number": SINGLE}, {"student_number": "x"}])
def test_security_headers_on_lookup_responses(api: TestClient, payload: object) -> None:
    response = api.post(URL, json=payload)
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]


def test_foreign_host_header_is_rejected(api: TestClient) -> None:
    response = api.post(URL, json={"student_number": SINGLE}, headers={"host": "evil.example"})
    assert response.status_code == 400


# ------------------------------------------------------------------ 503 no schedule
def test_no_schedule_loaded_is_503(tmp_path: Path) -> None:
    with _client(tmp_path, ScheduleStore()) as client:
        response = client.post(URL, json={"student_number": SINGLE})
    assert response.status_code == 503
    assert response.json() == {"detail": UNAVAILABLE_TEXT}
    assert response.headers["cache-control"] == "no-store"


def test_schedule_loaded_at_startup_from_settings(tmp_path: Path, schedule_file: Path) -> None:
    settings = make_settings(
        env="development", frontend_dist=tmp_path / "none", schedule_path=schedule_file
    )
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as client:
        assert _lookup(client, SINGLE)["status"] == "found"


def test_rejected_startup_schedule_still_starts_and_returns_503(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    bad = tmp_path / "bad.xlsx"
    bad.write_bytes(b"not a workbook")
    settings = make_settings(env="development", frontend_dist=tmp_path / "none", schedule_path=bad)
    with TestClient(create_app(settings), base_url=KIOSK_ORIGIN) as client:
        assert client.get("/api/health").status_code == 200
        assert client.post(URL, json={"student_number": SINGLE}).status_code == 503
    assert "Startup schedule rejected (not_xlsx)" in caplog.text


# ------------------------------------------------------------------ 429 rate limiting
def _defaults_client(tmp_path: Path, store: ScheduleStore) -> TestClient:
    """The real production defaults: 30 lookups per rolling 60 s, nothing else."""
    app = create_app(make_settings(frontend_dist=tmp_path / "none"), schedule_store=store)
    return TestClient(app, base_url=KIOSK_ORIGIN)


def test_thirty_mixed_lookups_allowed_then_31st_is_429(
    tmp_path: Path, store: ScheduleStore
) -> None:
    with _defaults_client(tmp_path, store) as client:
        # found, invalid and not-found requests all count toward the same 30
        pattern = [SINGLE, "bad", UNKNOWN, SINGLE, MULTI]
        for i in range(30):
            number = pattern[i % len(pattern)]
            assert client.post(URL, json={"student_number": number}).status_code in (200, 422)
        response = client.post(URL, json={"student_number": SINGLE})
    assert response.status_code == 429
    assert response.json() == {"detail": RATE_LIMITED_TEXT}
    assert 1 <= int(response.headers["retry-after"]) <= 60
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_invalid_requests_also_count_toward_the_limit(tmp_path: Path, store: ScheduleStore) -> None:
    with _client(tmp_path, store, lookup_max_requests=3) as client:
        for _ in range(3):
            assert client.post(URL, json={"student_number": "bad"}).status_code == 422
        assert client.post(URL, json={"student_number": SINGLE}).status_code == 429


def test_wrong_numbers_never_lock_a_student_out(tmp_path: Path, store: ScheduleStore) -> None:
    """Many consecutive misses, then the correct number works immediately."""
    with _defaults_client(tmp_path, store) as client:
        for i in range(20):
            assert _lookup(client, f"9992999{i:02d}")["status"] == "not_found"
        assert _lookup(client, SINGLE)["status"] == "found"


def test_limit_message_and_logs_contain_no_student_numbers(
    tmp_path: Path, store: ScheduleStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    numbers = [f"9992999{i:02d}" for i in range(3)]
    with _client(tmp_path, store, lookup_max_requests=3) as client:
        for number in numbers:
            client.post(URL, json={"student_number": number})
        response = client.post(URL, json={"student_number": SINGLE})
    assert response.status_code == 429
    assert "Lookup rate limit reached; retry after" in caplog.text
    for value in (*numbers, SINGLE):
        assert value not in caplog.text
        assert value not in response.text
