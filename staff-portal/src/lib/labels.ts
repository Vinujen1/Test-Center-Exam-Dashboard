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

export const SOURCE_LABELS: Record<string, string> = {
  folder: "Incoming folder",
  auto: "Automatic (dated folder)",
  portal: "Portal upload",
  cli: "Command line",
};

export const IMPORT_STATUS: Record<string, { label: string; tone: "ok" | "warn" | "bad" | "info" }> =
  {
    draft_created: { label: "Draft created", tone: "ok" },
    duplicate: { label: "Already imported", tone: "info" },
    refused: { label: "Refused", tone: "bad" },
    error: { label: "Import failed", tone: "bad" },
    // Automatic import from data/incoming/YYYY-MM-DD/ (when enabled):
    published: { label: "Live now", tone: "ok" },
    scheduled: { label: "Scheduled", tone: "info" },
    no_new_records: { label: "Nothing new", tone: "info" },
    conflict: { label: "Rejected: conflict", tone: "bad" },
    past_date: { label: "Rejected: date has passed", tone: "bad" },
    rejected: { label: "Rejected: file cannot be used", tone: "bad" },
    // The uploads folder (data/uploads: imported for today by the Student Dashboard):
    detected: { label: "Found: copy finishing", tone: "info" },
    waiting: { label: "Waiting: file in use", tone: "warn" },
    processing: { label: "Importing", tone: "info" },
    retrying: { label: "Retrying automatically", tone: "warn" },
    published_unconfirmed: { label: "Published: kiosk not confirmed yet", tone: "warn" },
    failed: { label: "Failed: needs attention", tone: "bad" },
  };

export const IMPORT_DETAIL: Record<string, string> = {
  recovered: "Finished after an interruption (for example a restart)",
  file_in_use: "Still being copied, or open in another program",
  file_in_use_long: "Open in another program for over 2 minutes: close it in Excel",
  not_imported_before_day_ended: "Added on an earlier day and not imported that day",
  validated: "Checked: ready for review",
  rejected: "Checked: this file cannot be used",
  file_too_large: "File is larger than 10 MB",
  not_a_regular_file: "Not a normal file (shortcut or link)",
  not_xlsx: "Not an .xlsx workbook",
  empty: "File is empty",
  header_not_found: "The expected column headings were not found",
  corrupt_workbook: "The workbook could not be read",
  no_matchable_rows: "No row has a valid student number",
};

const COUNT_WORDS: Record<string, [string, string]> = {
  added: ["record added", "records added"],
  duplicates: ["already in the schedule", "already in the schedule"],
  changed_record: ["record changes an existing exam", "records change an existing exam"],
  overlapping_exam: ["record overlaps another exam", "records overlap another exam"],
  conflicting_records: ["conflicting record in the file", "conflicting records in the file"],
  overlapping_exams: ["overlapping exam in the file", "overlapping exams in the file"],
  removed_record: ["record left out of a corrected file", "records left out of a corrected file"],
};

/**
 * Staff-readable text for an import's detail: a known code ("not_xlsx"), or counts from an
 * automatic import ("added:3,duplicates:1" -> "3 records added, 1 already in the schedule").
 * Never contains student data: the server only ever sends codes and counts.
 */
export function describeImportDetail(status: string, detail: string): string {
  if (status === "past_date") return "Only today's or future dates are imported";
  if (IMPORT_DETAIL[detail]) return IMPORT_DETAIL[detail];
  const body = detail.startsWith("in_file:") ? detail.slice("in_file:".length) : detail;
  const parts = body.split(",").map((part) => part.split(":"));
  if (!body || parts.some((p) => p.length !== 2 || !/^\d+$/.test(p[1]))) return detail;
  const text = parts
    .map(([code, n]) => {
      const words = COUNT_WORDS[code];
      const count = Number(n);
      return words ? `${count} ${count === 1 ? words[0] : words[1]}` : `${code}: ${count}`;
    })
    .join(", ");
  return status === "conflict" ? `${text}. Nothing was changed.` : text;
}

/** "2026-12-10" -> "Dec 10, 2026" (a calendar date: no time zone shift). */
export function formatExamDate(isoDate: string): string {
  const [y, m, d] = isoDate.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-CA", { dateStyle: "medium" });
}

export function formatDateTime(iso: string): string {
  return new Date(iso).toLocaleString("en-CA", {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function shortId(id: string): string {
  return id.slice(-8);
}
