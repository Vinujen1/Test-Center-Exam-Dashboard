/** Plain-language wording for staff (no technical codes on screen). */

export const ISSUE_LABELS: Record<string, string> = {
  missing_student_number: "Student number is missing",
  invalid_student_number: "Student number is not nine digits",
  missing_start_time: "Start time is missing",
  invalid_start_time: "Start time could not be read",
  missing_end_time: "End time is missing",
  invalid_end_time: "End time could not be read",
  end_not_after_start: "End time is before the start time",
  missing_course: "Course is missing",
  missing_course_title: "Course title is missing",
  missing_test_room: "Room is missing",
  duplicate_row: "Exact duplicate of another row",
  conflicting_records: "Same course listed twice with different details",
  overlapping_exams: "Two exams at overlapping times",
};

export const CATEGORY_LABELS: Record<string, { title: string; help: string }> = {
  unmatchable: {
    title: "Rows that cannot be matched to a student",
    help: "These rows have no valid student number and will not be shown on the kiosk.",
  },
  incomplete: {
    title: "Incomplete records (kept)",
    help: "Students can still find these exams; missing details show as “Not provided”.",
  },
  review: {
    title: "Please review",
    help: "Duplicates or conflicting entries. Affected students are asked to see staff.",
  },
};

export const LOCATION_STATUS: Record<string, { label: string; tone: "ok" | "warn" | "bad" }> = {
  mapped: { label: "Shown on map", tone: "ok" },
  unverified: { label: "Awaiting verification", tone: "warn" },
  unknown: { label: "Not on the map", tone: "bad" },
  missing: { label: "No room in file", tone: "bad" },
  unchecked: { label: "Not checked", tone: "warn" },
};

export const DRAFT_STATE: Record<string, { label: string; tone: "ok" | "warn" | "bad" | "info" }> =
  {
    validated: { label: "Ready to publish", tone: "ok" },
    rejected: { label: "Cannot be used", tone: "bad" },
    published: { label: "Published", tone: "info" },
    imported: { label: "Checking…", tone: "warn" },
  };

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-CA", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function shortId(id: string): string {
  return id.slice(-8);
}
