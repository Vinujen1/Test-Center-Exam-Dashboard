"""Staff API response/request models: the ALLOW-LIST of what the portal may receive.

Internal records (app.publishing.models) are never returned directly. Each response
model is built field by field below, so a field added internally later does not leak
automatically. None of these models has a place for a student number, name, seat,
accommodation, faculty or comment: there is nowhere to put them.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.publishing.models import ActivePointer, DraftRecord, VersionRecord


class _Out(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SessionOut(_Out):
    identity: str
    display_name: str
    roles: list[str]
    permissions: list[str]
    csrf_token: str | None
    auth_mode: str
    # Remaining lifetime in whole seconds (None when the caller has no cookie session).
    # Seconds, not timestamps: the portal never needs its clock to match the server's.
    idle_timeout_seconds: int | None = None
    idle_expires_in_seconds: int | None = None
    expires_in_seconds: int | None = None


class AuthOptionsOut(_Out):
    """Which sign-in the server offers: "none" | "development" | "entra"."""

    mode: str


class LogoutOut(_Out):
    sign_out_url: str | None = None  # Microsoft's sign-out page (Entra only)


class DevLoginIn(_Out):
    identity: str = Field(max_length=32)


class ConfirmIn(_Out):
    """Publishing and rollback require an explicit confirm=true in the request body."""

    confirm: Literal[True]
    reason: str = Field(default="", max_length=200)
    # Publishing only: confirms a draft that is missing many active students was checked.
    acknowledge_drop: bool = False


class ComparisonOut(_Out):
    """Draft vs. active schedule. Counts only."""

    active_version_id: str
    active_students: int
    active_records: int
    students_kept: int
    students_added: int
    students_removed: int
    records_delta: int
    significant_drop: bool


class ImportOut(_Out):
    """One incoming-folder import outcome (no file contents)."""

    file: str
    size: int
    status: str
    detail: str
    draft_id: str | None
    at: datetime
    exam_date: date | None = None  # dated (automatic) imports only
    version_id: str | None = None  # dated imports that produced a version


class SummaryOut(_Out):
    sheet_name: str
    data_rows: int
    records: int
    unique_students: int
    unmatchable_rows: int
    incomplete_rows: int
    students_needing_staff: int
    issue_counts: dict[str, int]
    comparison: ComparisonOut | None = None


class IssueOut(_Out):
    row: int
    code: str
    category: str
    column: str | None


class LocationOut(_Out):
    label: str
    exams: int
    status: str


class RejectionOut(_Out):
    code: str
    message: str


class DraftOut(_Out):
    draft_id: str
    state: str
    source: str | None
    ready_to_publish: bool
    original_filename: str
    size_bytes: int
    created_at: datetime
    created_by: str
    validated_at: datetime | None
    summary: SummaryOut | None
    rejection: RejectionOut | None
    issues: list[IssueOut]
    issues_truncated: bool
    locations: list[LocationOut]
    published_version_id: str | None


class DraftListItem(_Out):
    draft_id: str
    state: str
    source: str | None
    ready_to_publish: bool
    original_filename: str
    created_at: datetime
    records: int | None
    warnings: int  # incomplete rows + unknown/unverified rooms + review issues
    errors: int  # rows excluded (no valid student number)
    significant_drop: bool


class VersionOut(_Out):
    version_id: str
    original_filename: str
    sha256: str
    published_at: datetime
    published_by: str
    reason: str
    is_active: bool
    summary: SummaryOut
    locations: list[LocationOut]


class ActiveOut(_Out):
    version: VersionOut
    activated_at: datetime
    activated_by: str
    action: str
    reason: str
    previous_version_id: str | None


class CountsOut(_Out):
    records: int
    unique_students: int
    incomplete_rows: int
    unmatchable_rows: int
    students_needing_staff: int
    unresolved_locations: int
    unresolved_exams: int


class ActivityOut(_Out):
    at: datetime
    event: str
    label: str
    actor: str
    draft_id: str | None = None
    version_id: str | None = None
    reason: str | None = None


class DashboardOut(_Out):
    active: ActiveOut | None
    active_problem: str | None
    counts: CountsOut | None
    drafts_ready: int
    drafts_rejected: int
    recent_activity: list[ActivityOut]


class RoomAliasOut(_Out):
    text: str
    verified: bool


class RoomOut(_Out):
    place_id: str
    aliases: list[RoomAliasOut]
    route_verified: bool


class RoomsOut(_Out):
    rooms: list[RoomOut]
    unverified_aliases: list[RoomAliasOut]
    active_schedule_locations: list[LocationOut]
    routes_verified: int
    routes_pending: int


# ------------------------------------------------------------------ friendly wording
REJECTION_TEXT: dict[str, str] = {
    "not_xlsx": "This file is not a valid Excel workbook (.xlsx).",
    "file_too_large": "This file is larger than the 10 MB limit.",
    "unsafe_archive": "This file expands to an unsafe size when opened and was refused.",
    "macros_present": "This workbook contains macros. Please save it as a regular .xlsx file.",
    "corrupt_workbook": "This workbook could not be read. Please re-save it in Excel and retry.",
    "header_not_found": "The required columns were not found in the first rows of the sheet.",
    "duplicate_header": "A required column appears more than once.",
    "too_many_rows": "This sheet has more rows than allowed.",
    "no_matchable_rows": "No row has a valid nine-digit student number, so it cannot be used.",
    "empty": "The uploaded file is empty.",
}
UNRESOLVED_STATUSES = frozenset({"unverified", "unknown", "missing"})
ACTIVITY_LABELS: dict[str, str] = {
    "draft_imported": "Uploaded a schedule",
    "draft_validated": "Validation passed",
    "draft_rejected": "Validation failed",
    "published": "Published a schedule",
    "rolled_back": "Rolled back to an earlier version",
    "stage_refused": "An upload was refused",
    "access_denied": "An action was refused (role)",
    "sign_in": "Signed in with Microsoft",
    "sign_out": "Signed out",
    "sign_in_denied": "A Microsoft sign-in was refused",
    "recovered": "Cleaned up an interrupted operation",
}


def rejection_out(code: str, detail: str) -> RejectionOut:
    message = REJECTION_TEXT.get(code, "This workbook could not be used.")
    if code == "header_not_found" and "missing" in detail:
        message = f"{message} ({detail})."  # names columns only, never cell values
    return RejectionOut(code=code, message=message)


def summary_out(summary: Any) -> SummaryOut:
    return SummaryOut(**summary.model_dump())


def draft_out(d: DraftRecord) -> DraftOut:
    return DraftOut(
        draft_id=d.draft_id,
        state=d.state.value,
        source=d.source,
        ready_to_publish=d.state.value == "validated",
        original_filename=d.original_filename,
        size_bytes=d.size_bytes,
        created_at=d.created_at,
        created_by=d.created_by.name,
        validated_at=d.validated_at,
        summary=summary_out(d.summary) if d.summary else None,
        rejection=rejection_out(d.rejection.reason, d.rejection.detail) if d.rejection else None,
        issues=[
            IssueOut(row=i.row, code=i.code, category=i.category, column=i.column) for i in d.issues
        ],
        issues_truncated=d.issues_truncated,
        locations=[LocationOut(label=x.label, exams=x.exams, status=x.status) for x in d.locations],
        published_version_id=d.published_version_id,
    )


def draft_list_item(d: DraftRecord) -> DraftListItem:
    summary = d.summary
    unmapped = sum(loc.exams for loc in d.locations if loc.status in ("unknown", "unverified"))
    return DraftListItem(
        draft_id=d.draft_id,
        state=d.state.value,
        source=d.source,
        ready_to_publish=d.state.value == "validated",
        original_filename=d.original_filename,
        created_at=d.created_at,
        records=summary.records if summary else None,
        warnings=(
            summary.incomplete_rows
            + sum(n for code, n in summary.issue_counts.items() if code in _REVIEW_CODES)
            + unmapped
            if summary
            else 0
        ),
        errors=summary.unmatchable_rows if summary else 0,
        significant_drop=bool(
            summary and summary.comparison and summary.comparison.significant_drop
        ),
    )


_REVIEW_CODES = frozenset(
    {"duplicate_row", "conflicting_records", "overlapping_exams", "end_not_after_start"}
)


def version_out(v: VersionRecord, active_id: str | None) -> VersionOut:
    return VersionOut(
        version_id=v.version_id,
        original_filename=v.original_filename,
        sha256=v.sha256,
        published_at=v.published_at,
        published_by=v.published_by.name,
        reason=v.reason,
        is_active=v.version_id == active_id,
        summary=summary_out(v.summary),
        locations=[LocationOut(label=x.label, exams=x.exams, status=x.status) for x in v.locations],
    )


def active_out(pointer: ActivePointer, version: VersionRecord) -> ActiveOut:
    return ActiveOut(
        version=version_out(version, pointer.version_id),
        activated_at=pointer.activated_at,
        activated_by=pointer.activated_by.name,
        action=pointer.action,
        reason=pointer.reason,
        previous_version_id=pointer.previous_version_id,
    )


def counts_out(version: VersionRecord) -> CountsOut:
    unresolved = [x for x in version.locations if x.status in UNRESOLVED_STATUSES]
    s = version.summary
    return CountsOut(
        records=s.records,
        unique_students=s.unique_students,
        incomplete_rows=s.incomplete_rows,
        unmatchable_rows=s.unmatchable_rows,
        students_needing_staff=s.students_needing_staff,
        unresolved_locations=len(unresolved),
        unresolved_exams=sum(x.exams for x in unresolved),
    )


def activity_out(event: dict[str, Any]) -> ActivityOut | None:
    """Only known event types, only allow-listed fields."""
    kind = event.get("event")
    if kind not in ACTIVITY_LABELS:
        return None
    try:
        actor = event.get("actor") or {}
        return ActivityOut(
            at=event["at"],
            event=kind,
            label=ACTIVITY_LABELS[kind],
            actor=str(actor.get("name", "unknown"))[:64],
            draft_id=event.get("draft_id"),
            version_id=event.get("version_id"),
            reason=event.get("reason") or None,
        )
    except (KeyError, ValueError, TypeError):
        return None
