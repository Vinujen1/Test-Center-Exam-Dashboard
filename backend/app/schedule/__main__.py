"""Validate a schedule workbook and print a staff-readable report.

    python -m app.schedule path/to/schedule.xlsx [--exam-date YYYY-MM-DD]

Output contains counts, issue codes, row numbers and column names, never a cell
value, so it is safe to paste into a ticket. Exit code 0 = accepted, 1 = rejected.
This is the text-mode forerunner of the staff portal's validation report (Phase 6/7A).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

from app.schedule.models import IssueCategory, ParsedSchedule, ScheduleRejectedError
from app.schedule.parser import parse_schedule_bytes, read_schedule_bytes
from app.schedule.store import summarize

MAX_ISSUES_SHOWN = 50

SECTION_TITLES = {
    IssueCategory.UNMATCHABLE: "Unmatchable rows (EXCLUDED: no valid student number)",
    IssueCategory.INCOMPLETE: "Incomplete records (kept; kiosk shows 'Not provided')",
    IssueCategory.REVIEW: "Needs staff review (duplicates / conflicts; kept)",
}


def _print_section(parsed: ParsedSchedule, category: IssueCategory) -> None:
    issues = parsed.issues_in(category)
    if not issues:
        return
    print(f"  {SECTION_TITLES[category]}: {len(issues)}")
    for issue in issues[:MAX_ISSUES_SHOWN]:
        column = f" [{issue.column}]" if issue.column else ""
        print(f"    row {issue.row:>5}  {issue.code.value}{column}")
    if len(issues) > MAX_ISSUES_SHOWN:
        print(f"    ... {len(issues) - MAX_ISSUES_SHOWN} more")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate an exam schedule workbook.")
    parser.add_argument("path", type=Path)
    parser.add_argument(
        "--exam-date", type=date.fromisoformat, default=None, help="optional, for the report only"
    )
    args = parser.parse_args(argv)
    path: Path = args.path

    try:
        parsed = parse_schedule_bytes(read_schedule_bytes(path))
    except ScheduleRejectedError as exc:
        print(f"REJECTED  {path.name}\n  reason: {exc.reason.value}\n  detail: {exc.detail}")
        return 1

    summary = summarize(parsed)
    print(f"ACCEPTED  {path.name}")
    if args.exam_date:
        print(f"  exam date (staff):     {args.exam_date.isoformat()}")
    print(f"  sheet:                 {summary.sheet_name}")
    print(f"  data rows:             {summary.data_rows}")
    print(f"  unmatchable rows:      {summary.unmatched_rows}")
    print(f"  incomplete rows:       {summary.incomplete_rows}")
    print(f"  students:              {summary.students}")
    print(f"  exam entries:          {summary.assignments}")
    print(f"  students to see staff: {summary.students_needing_staff}")
    for category in IssueCategory:
        _print_section(parsed, category)
    return 0


if __name__ == "__main__":
    sys.exit(main())
