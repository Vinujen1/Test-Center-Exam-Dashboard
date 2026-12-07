"""Publication metadata. Stored as JSON files; validated on every read.

PRIVACY: none of these records may contain a student number or a cell value other than
room/area labels. They hold counts, issue codes, row numbers, column names, hashes,
timestamps, file names and the staff-supplied reason (which is checked, see service).
"""

from __future__ import annotations

from datetime import date, datetime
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


class ScheduleComparison(_Record):
    """New draft vs. the schedule active when it was checked. Counts only, no ids."""

    active_version_id: str
    active_students: int
    active_records: int
    students_kept: int  # in both
    students_added: int  # only in the draft
    students_removed: int  # only in the active schedule
    records_delta: int  # draft exam entries - active exam entries
    # The draft has far fewer exam entries than the active schedule (configurable ratio).
    significant_drop: bool


class ValidationSummary(_Record):
    sheet_name: str
    data_rows: int
    records: int  # exam entries in the index
    unique_students: int
    unmatchable_rows: int
    incomplete_rows: int
    students_needing_staff: int
    issue_counts: dict[str, int]
    comparison: ScheduleComparison | None = None  # None: nothing active to compare with


class Rejection(_Record):
    reason: str
    detail: str


class ActorRecord(_Record):
    kind: str  # "local-cli" today; "entra" in Phase 7
    name: str


class DraftRecord(_Record):
    draft_id: str
    state: DraftState
    # How the workbook arrived: "folder" (incoming/ watcher), "portal" (staff upload),
    # "cli" (staff command line). None for drafts made before this was recorded.
    source: str | None = None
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
    # Automatic dated import: the exam day this schedule belongs to (from the folder
    # name data/incoming/YYYY-MM-DD/). None for Admin-published, undated schedules.
    exam_date: date | None = None


class ImportEntry(_Record):
    """What the incoming-folder importer did with one file (no cell values)."""

    file: str  # sanitised display name
    size: int
    mtime_ns: int
    sha256: str | None = None
    # "draft_created" | "duplicate" (identical bytes already a draft) | "refused" | "error"
    status: str
    detail: str = ""  # a reason CODE (e.g. "file_too_large"), never file contents
    draft_id: str | None = None
    at: datetime
    exam_date: date | None = None  # dated folder imports only
    version_id: str | None = None  # dated folder imports that produced a version


class DatedHead(_Record):
    """The newest schedule version for one exam day (data/publish/dated/YYYY-MM-DD.json)."""

    exam_date: date
    version_id: str
    sha256: str
    updated_at: datetime


class ImportLedger(_Record):
    """Exact incoming file name -> last outcome. Prevents re-importing unchanged files."""

    entries: dict[str, ImportEntry] = Field(default_factory=dict)


class PriorImport(_Record):
    """The last APPLIED content of an uploads file, kept while a changed copy is checked:
    a corrected copy is compared with it, and an unchanged copy restores it."""

    sha256: str
    status: str
    detail: str = ""
    exam_date: date | None = None
    version_id: str | None = None
    kiosk_loaded: bool = False
    kiosk_verified: bool = False


class UploadEntry(_Record):
    """What happened to one workbook in data/uploads/ (no cell values, no raw file name)."""

    file: str  # display name with long digit runs masked (a name may hold a student number)
    size: int
    mtime_ns: int
    sha256: str | None = None
    status: str  # app.publishing.uploads.UploadStatus
    detail: str = ""  # codes and counts only
    detected_on: date  # LOCAL date this version of the file was first seen
    exam_date: date | None = None  # the day its records were (or are being) imported into
    version_id: str | None = None
    draft_id: str | None = None
    kiosk_loaded: bool = False  # the running kiosk loaded the published version
    kiosk_verified: bool = False  # ...and every student in the file can be looked up
    attempts: int = 0  # temporary failures so far (bounded, see uploads.MAX_ATTEMPTS)
    retry_at: datetime | None = None
    missing: bool = False  # the file has been removed from the folder (records are kept)
    prior: PriorImport | None = None
    at: datetime


class UploadsLedger(_Record):
    """SHA-256 of the file name -> latest outcome. Survives restarts and midnight."""

    entries: dict[str, UploadEntry] = Field(default_factory=dict)


class ActivePointer(_Record):
    """The ONE file that says which version is live. Replaced atomically, never edited."""

    version_id: str
    sha256: str
    activated_at: datetime
    activated_by: ActorRecord
    action: str  # "publish", "rollback" or "scheduled" (a dated schedule's day began)
    reason: str
    previous_version_id: str | None = None
    # Set for dated schedules: the kiosk serves this version ONLY on this local date.
    exam_date: date | None = None
