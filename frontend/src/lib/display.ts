/**
 * Turn API values (which may be null) into what a student reads.
 * Pure functions: easy to test, no React.
 */

import { NOT_PROVIDED, SEE_STAFF } from "./copy";
import type { Exam, ExamLocation } from "./api";

/** "14:05" -> "2:05 PM". The API sends 24-hour "HH:MM" local exam-day times. */
export function formatTime(value: string | null): string {
  if (value === null) return NOT_PROVIDED;
  const [hours, minutes] = value.split(":").map(Number);
  const suffix = hours < 12 ? "AM" : "PM";
  const hour12 = hours % 12 === 0 ? 12 : hours % 12;
  return `${hour12}:${String(minutes).padStart(2, "0")} ${suffix}`;
}

export function formatExamTime(exam: Exam): string {
  if (exam.start_time === null && exam.end_time === null) return NOT_PROVIDED;
  return `${formatTime(exam.start_time)} – ${formatTime(exam.end_time)}`;
}

/** Area plus explicit room reference, e.g. "SAS – Room 345". Never a seat. */
export function formatLocation(location: ExamLocation | null): string {
  if (location === null) return SEE_STAFF;
  return location.room ? `${location.area} – ${location.room}` : location.area;
}

export function orNotProvided(value: string | null): string {
  return value ?? NOT_PROVIDED;
}

/** Short label for choosing between several exams, e.g. "MATH 1020U · 9:00 AM". */
export function examChoiceLabel(exam: Exam): string {
  const course = exam.course_code ?? "Course not provided";
  return exam.start_time ? `${course} · ${formatTime(exam.start_time)}` : course;
}
