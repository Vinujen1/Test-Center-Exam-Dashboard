"""POST /api/v1/lookup: the student exam lookup.

Request flow (see docs/architecture.md for the diagram):

  1. SecurityHeaders / TrustedHost middleware   (outermost; every response)
  2. JSON body parsed                           (not JSON -> 422)
  3. enforce_lookup_rate_limit dependency       (over the limit -> 429)
  4. LookupRequest validated by Pydantic        (not nine digits -> 422)
  5. get_schedule_store dependency
  6. lookup_student():  store.lookup()          (no schedule -> 503)
  7. LookupResponse serialised                  (only the allow-listed fields)

Privacy by construction: the response models below have no field for a name,
seat, accommodation, faculty or comment, and the schedule models they are built
from have none either. FastAPI also validates the OUTGOING data against
``response_model``, so an accidental extra field could not slip into the JSON.
"""

from __future__ import annotations

import logging
from datetime import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from app.api.dependencies import enforce_lookup_rate_limit, get_schedule_store
from app.schedule.models import (
    NOT_FOUND_TEXT,
    SEE_STAFF_TEXT,
    ExamAssignment,
    NoActiveScheduleError,
    StudentRecord,
)
from app.schedule.normalize import normalize_student_number
from app.schedule.store import ScheduleStore

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1", tags=["lookup"])

UNAVAILABLE_TEXT = "Exam information is not available right now. Please see Test Centre staff."


# ------------------------------------------------------------------ request
class LookupRequest(BaseModel):
    """The ONLY input the kiosk accepts."""

    # extra="forbid": unknown keys are an error, not silently ignored.
    model_config = ConfigDict(extra="forbid", frozen=True)

    # StrictStr: the JSON value must be a string. A JSON number like 999100001 is
    # rejected, so numbers can never lose leading digits or become floats.
    # max_length bounds the work done on hostile input before validation.
    student_number: Annotated[StrictStr, Field(max_length=32)]

    @field_validator("student_number")
    @classmethod
    def _must_be_nine_digits(cls, value: str) -> str:
        # The SAME rule the parser applied to the spreadsheet, so both sides of the
        # dictionary lookup are canonicalised identically (" 999100001 " -> "999100001").
        canonical = normalize_student_number(value)
        if canonical is None:
            raise ValueError("must be exactly nine digits")
        return canonical


# ------------------------------------------------------------------ response
class LocationOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    area: str  # Test Room as written, e.g. "SAS"
    room: str | None  # only an explicit room reference, e.g. "Room 345"; never a seat


class ExamOut(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    course_code: str | None
    course_title: str | None
    start_time: str | None  # "HH:MM", 24-hour, local time of the exam day
    end_time: str | None
    location: LocationOut | None  # null -> kiosk shows "Please see Test Centre staff..."


class LookupResponse(BaseModel):
    """Same shape for found and not-found, so the UI has one code path."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["found", "not_found"]
    student_number: str  # echo of the validated input, never taken from the sheet
    exams: list[ExamOut]  # ordered by start time; empty when not found
    needs_staff: bool  # true -> show `message` prominently and refer to staff
    message: str | None


def _format_time(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value is not None else None


def _to_exam_out(assignment: ExamAssignment) -> ExamOut:
    location = assignment.location
    return ExamOut(
        course_code=assignment.course_code,
        course_title=assignment.course_title,
        start_time=_format_time(assignment.start),
        end_time=_format_time(assignment.end),
        location=LocationOut(area=location.area, room=location.room) if location else None,
    )


def build_response(student_number: str, record: StudentRecord | None) -> LookupResponse:
    if record is None:
        return LookupResponse(
            status="not_found",
            student_number=student_number,
            exams=[],
            needs_staff=True,
            message=NOT_FOUND_TEXT,
        )
    # Staff help is needed when the sheet contradicts itself (conflict, overlap,
    # end before start) or when any exam has no room to direct the student to.
    needs_staff = record.needs_staff or any(a.location is None for a in record.assignments)
    return LookupResponse(
        status="found",
        student_number=student_number,
        exams=[_to_exam_out(a) for a in record.assignments],
        needs_staff=needs_staff,
        message=SEE_STAFF_TEXT if needs_staff else None,
    )


# ------------------------------------------------------------------ route
@router.post(
    "/lookup",
    response_model=LookupResponse,
    responses={
        422: {"description": "Not a nine-digit student number"},
        429: {"description": "Too many lookups; see Retry-After"},
        503: {"description": "No schedule is loaded"},
    },
    # Runs before the body is validated, so invalid requests count toward the limit too.
    dependencies=[Depends(enforce_lookup_rate_limit)],
)
async def lookup_student(
    body: LookupRequest,
    store: Annotated[ScheduleStore, Depends(get_schedule_store)],
) -> LookupResponse:
    # `async def` is fine here: the lookup is an in-memory dict read that never blocks.
    try:
        record = store.lookup(body.student_number)
    except NoActiveScheduleError as exc:
        logger.error("Lookup refused: no active schedule is loaded")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail=UNAVAILABLE_TEXT) from exc

    response = build_response(body.student_number, record)
    # PRIVACY: outcome and counts only. The student number is never logged.
    logger.info(
        "Lookup completed: status=%s exams=%d needs_staff=%s",
        response.status,
        len(response.exams),
        response.needs_staff,
    )
    return response
