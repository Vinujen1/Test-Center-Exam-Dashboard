"""Exam-schedule processing: Excel workbook -> validated, immutable in-memory index.

Public entry points:
    ScheduleStore            load a workbook (atomic swap) and look up a student number
    parse_schedule_file      parse without activating (validation / tests)
    normalize_student_number the single canonical student-number rule
"""

from app.schedule.models import (
    ActiveSchedule,
    ExamAssignment,
    ExamLocation,
    NoActiveScheduleError,
    ScheduleRejectedError,
    StudentRecord,
)
from app.schedule.normalize import normalize_student_number
from app.schedule.parser import parse_schedule_file
from app.schedule.store import ScheduleStore

__all__ = [
    "ActiveSchedule",
    "ExamAssignment",
    "ExamLocation",
    "NoActiveScheduleError",
    "ScheduleRejectedError",
    "ScheduleStore",
    "StudentRecord",
    "normalize_student_number",
    "parse_schedule_file",
]
