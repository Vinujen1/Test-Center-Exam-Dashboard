"""Staff CLI for schedule publishing (local prototype; Phase 7 adds the web portal).

    python -m app.publishing incoming                 list files waiting in data/incoming
    python -m app.publishing stage <file.xlsx>        copy into a draft + validate + report
    python -m app.publishing drafts                   list drafts
    python -m app.publishing report <draft-id>        show a draft's validation report
    python -m app.publishing publish <draft-id> [--reason TEXT] [--yes]
    python -m app.publishing status                   which version is live
    python -m app.publishing versions                 publication history
    python -m app.publishing rollback <version-id> [--reason TEXT] [--yes]
    python -m app.publishing verify                   check every stored fingerprint
    python -m app.publishing recover                  clean up after an interrupted operation

Authority: whoever can WRITE to data/publish (Windows permissions) can publish. This
is a local-operator tool, not a login system. Output never shows student numbers or
spreadsheet cell values (only counts, codes, row numbers and room labels).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path

from app.config import get_settings
from app.publishing.auth import Actor, local_operator
from app.publishing.errors import PublishingError
from app.publishing.models import DraftRecord, DraftState, VersionRecord
from app.publishing.service import PublishingService

MAX_ISSUES_SHOWN = 30
CATEGORY_TITLES = {
    "unmatchable": "Unmatchable rows (EXCLUDED: no valid student number)",
    "incomplete": "Incomplete records (kept; kiosk shows 'Not provided')",
    "review": "Needs staff review (duplicates / conflicts; kept)",
}
STATUS_TITLES = {
    "mapped": "on map",
    "unverified": "NOT SHOWN: alias awaiting verification",
    "unknown": "NOT SHOWN: unknown to the map",
    "missing": "NOT SHOWN: no room in sheet",
    "unchecked": "not checked",
}


def _print_report(draft: DraftRecord) -> None:
    print(f"Draft {draft.draft_id}  [{draft.state.value.upper()}]")
    print(f"  file:      {draft.original_filename}  ({draft.size_bytes:,} bytes)")
    print(f"  sha256:    {draft.sha256}")
    if draft.rejection:
        print(f"  REJECTED:  {draft.rejection.reason}: {draft.rejection.detail}")
        return
    s = draft.summary
    if s is None:
        return
    print(f"  sheet:                    {s.sheet_name}")
    print(f"  data rows:                {s.data_rows}")
    print(f"  exam records kept:        {s.records}")
    print(f"  unique student IDs:       {s.unique_students}")
    print(f"  unmatchable rows:         {s.unmatchable_rows}")
    print(f"  incomplete rows:          {s.incomplete_rows}")
    print(f"  students to see staff:    {s.students_needing_staff}")
    if draft.locations:
        print("  rooms / areas:")
        for loc in draft.locations:
            print(
                f"    {loc.exams:>5} x {loc.label:<30} {STATUS_TITLES.get(loc.status, loc.status)}"
            )
    for category, title in CATEGORY_TITLES.items():
        issues = [i for i in draft.issues if i.category == category]
        if not issues:
            continue
        print(f"  {title}: {len(issues)}")
        for issue in issues[:MAX_ISSUES_SHOWN]:
            column = f" [{issue.column}]" if issue.column else ""
            print(f"    row {issue.row:>5}  {issue.code}{column}")
        if len(issues) > MAX_ISSUES_SHOWN:
            print(f"    ... {len(issues) - MAX_ISSUES_SHOWN} more")
    if draft.issues_truncated:
        print("  (issue list truncated; counts above are complete)")
    if draft.state is DraftState.VALIDATED:
        print(f'\n  Next: python -m app.publishing publish {draft.draft_id} --reason "..."')


def _print_version(v: VersionRecord, active_id: str | None) -> None:
    marker = "ACTIVE" if v.version_id == active_id else "      "
    print(
        f"{marker} {v.version_id}  {v.published_at:%Y-%m-%d %H:%M}Z  "
        f"{v.original_filename}  records={v.summary.records} "
        f"students={v.summary.unique_students}  by {v.published_by.name}"
        + (f'  "{v.reason}"' if v.reason else "")
    )


def _confirm(prompt: str, assume_yes: bool) -> bool:
    if assume_yes:
        return True
    answer = input(f"{prompt} Type YES to continue: ")
    return answer.strip() == "YES"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.publishing", description=__doc__.split("\n")[0]
    )
    parser.add_argument(
        "--data-dir", type=Path, default=None, help="default: KIOSK_DATA_DIR or ./data"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("incoming")
    sub.add_parser("stage").add_argument("file")
    sub.add_parser("drafts")
    sub.add_parser("report").add_argument("draft_id")
    for name, arg in (("publish", "draft_id"), ("rollback", "version_id")):
        p = sub.add_parser(name)
        p.add_argument(arg)
        p.add_argument("--reason", default="")
        p.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    for name in ("status", "versions", "verify", "recover"):
        sub.add_parser(name)
    args = parser.parse_args(argv)

    service = PublishingService(args.data_dir or get_settings().data_dir)
    actor = local_operator()
    try:
        return _run(args, service, actor)
    except PublishingError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


def _run(args: argparse.Namespace, service: PublishingService, actor: Actor) -> int:  # noqa: C901
    paths = service.paths
    match args.command:
        case "incoming":
            files = sorted(paths.incoming.glob("*.xlsx")) if paths.incoming.is_dir() else []
            print(f"Incoming folder: {paths.incoming}")
            for f in files:
                print(f"  {f.name}  ({f.stat().st_size:,} bytes)")
            if not files:
                print("  (empty) - copy a .xlsx schedule here, then: stage <file>")
        case "stage":
            draft = service.stage(args.file, actor)
            _print_report(draft)
            return 0 if draft.state is DraftState.VALIDATED else 1
        case "drafts":
            for entry in service.list_drafts():
                if isinstance(entry, str):
                    print(f"  {entry}  [DAMAGED METADATA]")
                    continue
                n = entry.summary.records if entry.summary else "-"
                print(f"  {entry.draft_id}  {entry.state.value:<9}  ", end="")
                print(f"{entry.original_filename}  records={n}")
        case "report":
            _print_report(service.get_draft(args.draft_id))
        case "publish":
            draft = service.get_draft(args.draft_id)
            _print_report(draft)
            if not _confirm("\nPublish this schedule to the kiosk?", args.yes):
                print("Cancelled. Nothing was published.")
                return 1
            version = service.publish(args.draft_id, actor, args.reason)
            print(f"\nPUBLISHED {version.version_id}. The kiosk switches within a few seconds.")
        case "status":
            pointer = service.read_active_pointer()
            if pointer is None:
                print("Nothing has been published yet.")
                return 0
            version = service.get_version(pointer.version_id)
            print(
                f"ACTIVE  {pointer.version_id}  ({pointer.action} by {pointer.activated_by.name}"
                f" at {pointer.activated_at:%Y-%m-%d %H:%M}Z)"
            )
            print(f"  file: {version.original_filename}   sha256: {version.sha256}")
            summary = version.summary
            print(f"  records: {summary.records}   unique students: {summary.unique_students}")
            if pointer.previous_version_id:
                print(f"  previous: {pointer.previous_version_id}")
        case "versions":
            pointer = service.read_active_pointer()
            active_id = pointer.version_id if pointer else None
            for record in service.list_versions():
                if isinstance(record, str):
                    print(f"       {record}  [DAMAGED METADATA]")
                else:
                    _print_version(record, active_id)
        case "rollback":
            version = service.get_version(args.version_id)
            _print_version(version, None)
            if not _confirm("\nMake this version the active schedule again?", args.yes):
                print("Cancelled. Nothing changed.")
                return 1
            service.rollback(args.version_id, actor, args.reason)
            print(f"\nACTIVE is now {args.version_id}. The kiosk switches within a few seconds.")
        case "verify":
            problems = service.verify()
            for problem in problems:
                print(f"  PROBLEM: {problem}")
            print("All stored schedules match their fingerprints." if not problems else "")
            return 1 if problems else 0
        case "recover":
            removed = service.recover(actor)
            print(f"Removed {len(removed)} leftover item(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
