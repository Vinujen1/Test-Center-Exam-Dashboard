"""Publication metadata. Stored as JSON files; validated on every read.

PRIVACY: none of these records may contain a student number or a cell value other than
room/area labels. They hold counts, issue codes, row numbers, column names, hashes,
timestamps, file names and the staff-supplied reason (which is checked, see service).
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class _Record(BaseModel):
    # extra="forbid": an unexpected key in a metadata file means it was not written by
    # us (corruption or tampering) and the file is treated as invalid.
    model_config = ConfigDict(frozen=True, extra="forbid")


class DraftState(StrEnum):
    IMPORTED = "imported"  # copied into drafts/, not yet checked
    VALIDATED = "validated"  # parsed successfully: may be published
    REJECTED = "rejected"  # unusable file: can never be published
    PUBLISHED = "published"  # became a version (drafts are never published twice)


class IssueEntry(_Record):
    row: int
    code: str
    category: str
    column: str | None = None


class LocationEntry(_Record):
    label: str
    exams: int
    status: str


class ValidationSummary(_Record):
    sheet_name: str
    data_rows: int
    records: int  # exam entries in the index
    unique_students: int
    unmatchable_rows: int
    incomplete_rows: int
    students_needing_staff: int
    issue_counts: dict[str, int]


class Rejection(_Record):
    reason: str
    detail: str


class ActorRecord(_Record):
    kind: str  # "local-cli" today; "entra" in Phase 7
    name: str


class DraftRecord(_Record):
    draft_id: str
    state: DraftState
    original_filename: str
    sha256: str
    size_bytes: int
    created_at: datetime
    created_by: ActorRecord
    validated_at: datetime | None = None
    summary: ValidationSummary | None = None
    rejection: Rejection | None = None
    issues: list[IssueEntry] = Field(default_factory=list)
    issues_truncated: bool = False
    locations: list[LocationEntry] = Field(default_factory=list)
    published_version_id: str | None = None


class VersionRecord(_Record):
    version_id: str
    sha256: str
    original_filename: str
    published_at: datetime
    published_by: ActorRecord
    reason: str
    source_draft_id: str
    summary: ValidationSummary
    locations: list[LocationEntry]


class ActivePointer(_Record):
    """The ONE file that says which version is live. Replaced atomically, never edited."""

    version_id: str
    sha256: str
    activated_at: datetime
    activated_by: ActorRecord
    action: str  # "publish" or "rollback"
    reason: str
    previous_version_id: str | None = None
