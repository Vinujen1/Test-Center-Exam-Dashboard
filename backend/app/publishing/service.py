"""The publishing engine. The CLI uses it today; the Entra-protected staff API (Phase 7)
will call exactly these methods with an Entra-derived Actor.

Life of a schedule:

  incoming/x.xlsx --stage()--> draft IMPORTED --validate()--> VALIDATED | REJECTED
                                                                    |
                                              publish(draft, reason) (explicit, Admin)
                                                                    v
                               versions/<v>/  (immutable copy + version.json)
                                                                    |
                                   active.json  <-- atomic replace = THE commit point
                                                                    |
                         rollback(version) re-points active.json at an older version

Consistency without a database:
  * new drafts/versions are written under ".staging-<id>" and renamed into place in one
    step, so a half-written version is never visible under its real name;
  * active.json is replaced atomically, so it always names one complete version;
  * every stored file is checked against its SHA-256 before it is used;
  * one PublicationLock serialises publish/rollback across threads and processes;
  * a crash at any step leaves either the old active schedule or the new one, and
    recover() removes any ".staging-*" leftovers.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
from collections import Counter
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.publishing.auth import Actor, Permission, require
from app.publishing.errors import (
    IntegrityError,
    InvalidReasonError,
    MetadataError,
    NotFoundError,
    SourceRejectedError,
    StateError,
)
from app.publishing.fsutil import (
    append_json_line,
    atomic_write_model,
    read_model,
    sha256_bytes,
    write_new_file,
)
from app.publishing.lock import PublicationLock
from app.publishing.models import (
    ActivePointer,
    DraftRecord,
    DraftState,
    IssueEntry,
    LocationEntry,
    Rejection,
    ValidationSummary,
    VersionRecord,
)
from app.publishing.paths import (
    DRAFT_ID,
    SCHEDULE_FILE,
    VERSION_ID,
    PublishPaths,
    check_id,
    new_id,
    safe_display_name,
)
from app.schedule import parser as parser_limits
from app.schedule.locations import KNOWN_LOCATIONS_FILE, load_aliases, location_report
from app.schedule.models import ParsedSchedule, ScheduleRejectedError
from app.schedule.parser import parse_schedule_bytes, read_schedule_bytes

logger = logging.getLogger(__name__)

DRAFT_META = "draft.json"
VERSION_META = "version.json"
STAGING_PREFIX = ".staging-"
MAX_STORED_ISSUES = 500
MAX_REASON = 200
_NINE_DIGITS = re.compile(r"(?<![0-9])[0-9]{9}(?![0-9])")


def clean_reason(reason: str) -> str:
    """Staff reason text: single line, printable, short, and never a student number."""
    text = " ".join("".join(ch for ch in reason if ch.isprintable()).split())
    if len(text) > MAX_REASON:
        raise InvalidReasonError(f"reason must be at most {MAX_REASON} characters")
    if _NINE_DIGITS.search(text):
        raise InvalidReasonError("reason must not contain a student number")
    return text


def _details(
    parsed: ParsedSchedule, aliases_path: Path
) -> tuple[ValidationSummary, list[IssueEntry], bool, list[LocationEntry]]:
    summary = ValidationSummary(
        sheet_name=parsed.sheet_name,
        data_rows=parsed.data_rows,
        records=parsed.assignment_count,
        unique_students=parsed.student_count,
        unmatchable_rows=parsed.unmatched_rows,
        incomplete_rows=parsed.incomplete_rows,
        students_needing_staff=sum(1 for r in parsed.index.values() if r.needs_staff),
        issue_counts=dict(Counter(issue.code.value for issue in parsed.issues)),
    )
    issues = [
        IssueEntry(row=i.row, code=i.code.value, category=i.category.value, column=i.column)
        for i in parsed.issues[:MAX_STORED_ISSUES]
    ]
    locations = [
        LocationEntry(label=u.label, exams=u.exams, status=u.status.value)
        for u in location_report(parsed, load_aliases(aliases_path))
    ]
    return summary, issues, len(parsed.issues) > MAX_STORED_ISSUES, locations


class PublishingService:
    def __init__(
        self,
        data_dir: Path,
        *,
        clock: Callable[[], datetime] | None = None,
        lock_timeout: float = 10.0,
        aliases_path: Path = KNOWN_LOCATIONS_FILE,
    ) -> None:
        self.paths = PublishPaths(data_dir)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock_timeout = lock_timeout
        self._aliases_path = aliases_path

    # ------------------------------------------------------------------ helpers
    def _lock(self) -> PublicationLock:
        return PublicationLock(self.paths.lock, timeout=self._lock_timeout)

    def _audit(self, event: str, actor: Actor, **fields: Any) -> None:
        """Append-only audit trail: ids, hashes, counts and codes. No student data."""
        self.paths.publish.mkdir(parents=True, exist_ok=True)
        entry = {
            "at": self._clock().isoformat(),
            "event": event,
            "actor": actor.record().model_dump(),
        }
        append_json_line(self.paths.audit, entry | fields)

    def record_event(self, event: str, actor: Actor, **fields: str) -> None:
        """Public audit hook for callers (e.g. the staff API logs denied attempts)."""
        self._audit(event, actor, **fields)

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Newest first. Damaged lines are skipped, never trusted or shown."""
        try:
            lines = self.paths.audit.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            return []
        events: list[dict[str, Any]] = []
        for line in reversed(lines):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
            if len(events) >= limit:
                break
        return events

    @staticmethod
    def _read_verified(path: Path, expected_sha256: str) -> bytes:
        try:
            data = read_schedule_bytes(path)
        except ScheduleRejectedError as exc:
            raise IntegrityError(f"stored workbook unusable ({exc.reason.value})") from exc
        if sha256_bytes(data) != expected_sha256:
            raise IntegrityError("stored workbook does not match its recorded fingerprint")
        return data

    def _write_staged_dir(self, parent: Path, final: Path, files: dict[str, bytes]) -> None:
        """Write files into parent/.staging-<name>, then rename into place in one step."""
        staging = parent / f"{STAGING_PREFIX}{final.name}"
        staging.mkdir(parents=True)
        for name, data in files.items():
            write_new_file(staging / name, data)
        os.rename(staging, final)  # atomic on the same volume; fails if final exists

    # ------------------------------------------------------------------ reading
    def get_draft(self, draft_id: str) -> DraftRecord:
        folder = self.paths.draft_dir(draft_id)
        try:
            record = read_model(folder / DRAFT_META, DraftRecord)
        except FileNotFoundError as exc:
            raise NotFoundError("no such draft") from exc
        if record.draft_id != draft_id:
            raise MetadataError("draft metadata does not match its folder")
        return record

    def get_version(self, version_id: str) -> VersionRecord:
        folder = self.paths.version_dir(version_id)
        try:
            record = read_model(folder / VERSION_META, VersionRecord)
        except FileNotFoundError as exc:
            raise NotFoundError("no such version") from exc
        if record.version_id != version_id:
            raise MetadataError("version metadata does not match its folder")
        return record

    def version_file(self, version_id: str) -> tuple[VersionRecord, Path]:
        return self.get_version(version_id), self.paths.version_dir(version_id) / SCHEDULE_FILE

    def read_active_pointer(self) -> ActivePointer | None:
        """None if nothing was ever published. MetadataError if active.json is damaged."""
        try:
            return read_model(self.paths.active, ActivePointer)
        except FileNotFoundError:
            return None

    def _ids(self, folder: Path, pattern: re.Pattern[str]) -> list[str]:
        if not folder.is_dir():
            return []
        return sorted((p.name for p in folder.iterdir() if pattern.fullmatch(p.name)), reverse=True)

    def list_drafts(self) -> list[DraftRecord | str]:
        """Newest first. A damaged entry is returned as its id (string) instead of crashing."""
        out: list[DraftRecord | str] = []
        for draft_id in self._ids(self.paths.drafts, DRAFT_ID):
            try:
                out.append(self.get_draft(draft_id))
            except (MetadataError, NotFoundError):
                out.append(draft_id)
        return out

    def list_versions(self) -> list[VersionRecord | str]:
        out: list[VersionRecord | str] = []
        for version_id in self._ids(self.paths.versions, VERSION_ID):
            try:
                out.append(self.get_version(version_id))
            except (MetadataError, NotFoundError):
                out.append(version_id)
        return out

    # ------------------------------------------------------------------ stage + validate
    def stage(self, source: str | Path, actor: Actor) -> DraftRecord:
        """Copy a workbook from incoming/ into a new draft, then validate it.
        The source file is only READ, never modified or moved."""
        require(actor, Permission.STAGE)
        self.paths.ensure()
        path = self.paths.resolve_incoming(source)
        try:
            data = read_schedule_bytes(path)  # extension + size limits
        except ScheduleRejectedError as exc:
            self._audit("stage_refused", actor, reason=exc.reason.value)
            raise SourceRejectedError(f"{exc.reason.value}: {exc.detail}") from exc
        return self._create_draft(data, path.name, actor)

    def stage_upload(self, data: bytes, filename: str, actor: Actor) -> DraftRecord:
        """Phase 7A: create a draft directly from uploaded bytes (staff portal).

        The bytes go straight into a new draft folder named by a generated id; the
        client-supplied file name is only kept as a sanitised display label, so it can
        never choose where anything is written. Then validated, never published.
        """
        require(actor, Permission.STAGE)
        if not filename.lower().endswith(".xlsx"):
            self._audit("stage_refused", actor, reason="not_xlsx")
            raise SourceRejectedError("not_xlsx: only .xlsx workbooks are accepted")
        if not data:
            raise SourceRejectedError("empty: the uploaded file is empty")
        if len(data) > parser_limits.MAX_FILE_BYTES:
            self._audit("stage_refused", actor, reason="file_too_large")
            raise SourceRejectedError("file_too_large: the workbook is too large")
        self.paths.ensure()
        return self._create_draft(data, filename, actor)

    def _create_draft(self, data: bytes, filename: str, actor: Actor) -> DraftRecord:
        now = self._clock()
        draft_id = new_id("d", now)
        record = DraftRecord(
            draft_id=draft_id,
            state=DraftState.IMPORTED,
            original_filename=safe_display_name(filename),
            sha256=sha256_bytes(data),
            size_bytes=len(data),
            created_at=now,
            created_by=actor.record(),
        )
        meta = record.model_dump_json(indent=2).encode("utf-8")
        self._write_staged_dir(
            self.paths.drafts,
            self.paths.draft_dir(draft_id),
            {SCHEDULE_FILE: data, DRAFT_META: meta},
        )
        self._audit("draft_imported", actor, draft_id=draft_id, sha256=record.sha256)
        return self.validate(draft_id, actor)

    def validate(self, draft_id: str, actor: Actor) -> DraftRecord:
        """Parse the draft and record the result. NEVER publishes anything."""
        require(actor, Permission.VALIDATE)
        draft = self.get_draft(draft_id)
        if draft.state is DraftState.PUBLISHED:
            raise StateError("draft was already published")
        folder = self.paths.draft_dir(draft_id)
        data = self._read_verified(folder / SCHEDULE_FILE, draft.sha256)
        now = self._clock()
        try:
            parsed = parse_schedule_bytes(data)
        except ScheduleRejectedError as exc:
            updated = draft.model_copy(
                update={
                    "state": DraftState.REJECTED,
                    "validated_at": now,
                    "rejection": Rejection(reason=exc.reason.value, detail=exc.detail),
                }
            )
            atomic_write_model(folder / DRAFT_META, updated)
            self._audit("draft_rejected", actor, draft_id=draft_id, reason=exc.reason.value)
            return updated

        summary, issues, truncated, locations = _details(parsed, self._aliases_path)
        updated = draft.model_copy(
            update={
                "state": DraftState.VALIDATED,
                "validated_at": now,
                "rejection": None,
                "summary": summary,
                "issues": issues,
                "issues_truncated": truncated,
                "locations": locations,
            }
        )
        atomic_write_model(folder / DRAFT_META, updated)
        self._audit(
            "draft_validated",
            actor,
            draft_id=draft_id,
            records=summary.records,
            unique_students=summary.unique_students,
            issue_counts=summary.issue_counts,
        )
        return updated

    # ------------------------------------------------------------------ publish
    def publish(self, draft_id: str, actor: Actor, reason: str = "") -> VersionRecord:
        """Make a VALIDATED draft the active schedule. Explicit, authorised, atomic."""
        require(actor, Permission.PUBLISH)
        check_id(draft_id, DRAFT_ID, "draft")  # fail fast, before any filesystem access
        reason = clean_reason(reason)
        with self._lock():
            draft = self.get_draft(draft_id)
            if draft.state is not DraftState.VALIDATED or draft.summary is None:
                raise StateError(f"draft is {draft.state.value}; only validated drafts publish")
            folder = self.paths.draft_dir(draft_id)
            data = self._read_verified(folder / SCHEDULE_FILE, draft.sha256)
            try:
                parse_schedule_bytes(data)  # defence in depth: re-check the exact bytes
            except ScheduleRejectedError as exc:
                raise StateError(f"draft no longer validates ({exc.reason.value})") from exc

            now = self._clock()
            version = VersionRecord(
                version_id=new_id("v", now),
                sha256=draft.sha256,
                original_filename=draft.original_filename,
                published_at=now,
                published_by=actor.record(),
                reason=reason,
                source_draft_id=draft_id,
                summary=draft.summary,
                locations=draft.locations,
            )
            # 1. Immutable version folder (staged, then renamed into place).
            self._write_staged_dir(
                self.paths.versions,
                self.paths.version_dir(version.version_id),
                {SCHEDULE_FILE: data, VERSION_META: version.model_dump_json(indent=2).encode()},
            )
            # 2. THE COMMIT POINT: re-point active.json (atomic replace).
            previous = self._previous_version_id()
            self._activate(version, actor, "publish", reason, previous, now)
            # 3. Book-keeping (if this fails, the publication still stands).
            atomic_write_model(
                folder / DRAFT_META,
                draft.model_copy(
                    update={
                        "state": DraftState.PUBLISHED,
                        "published_version_id": version.version_id,
                    }
                ),
            )
            self._audit(
                "published",
                actor,
                version_id=version.version_id,
                draft_id=draft_id,
                sha256=version.sha256,
                previous_version_id=previous,
                reason=reason,
            )
            logger.info("Published %s (previous: %s)", version.version_id, previous)
            return version

    def _previous_version_id(self) -> str | None:
        try:
            current = self.read_active_pointer()
        except MetadataError:
            logger.error("active.json was damaged; it is being replaced")
            return None
        return current.version_id if current else None

    def _activate(
        self,
        version: VersionRecord,
        actor: Actor,
        action: str,
        reason: str,
        previous: str | None,
        now: datetime,
    ) -> ActivePointer:
        pointer = ActivePointer(
            version_id=version.version_id,
            sha256=version.sha256,
            activated_at=now,
            activated_by=actor.record(),
            action=action,
            reason=reason,
            previous_version_id=previous,
        )
        atomic_write_model(self.paths.active, pointer)
        return pointer

    # ------------------------------------------------------------------ rollback
    def rollback(self, version_id: str, actor: Actor, reason: str = "") -> ActivePointer:
        """Re-activate an earlier version. Nothing is copied, edited or deleted."""
        require(actor, Permission.ROLLBACK)
        check_id(version_id, VERSION_ID, "version")  # fail fast, before any filesystem access
        reason = clean_reason(reason)
        with self._lock():
            version, path = self.version_file(version_id)
            data = self._read_verified(path, version.sha256)
            try:
                parse_schedule_bytes(data)
            except ScheduleRejectedError as exc:
                raise StateError(f"version no longer validates ({exc.reason.value})") from exc
            previous = self._previous_version_id()
            if previous == version_id:
                raise StateError("that version is already active")
            pointer = self._activate(version, actor, "rollback", reason, previous, self._clock())
            self._audit(
                "rolled_back",
                actor,
                version_id=version_id,
                sha256=version.sha256,
                previous_version_id=previous,
                reason=reason,
            )
            logger.info("Rolled back to %s (from %s)", version_id, previous)
            return pointer

    # ------------------------------------------------------------------ integrity
    def verify(self) -> list[str]:
        """Check every stored file against its fingerprint. Returns problems (empty = OK)."""
        problems: list[str] = []
        try:
            pointer = self.read_active_pointer()
        except MetadataError:
            problems.append("active.json is damaged: run 'rollback' to a known version")
            pointer = None
        for item in self.list_versions():
            if isinstance(item, str):
                problems.append(f"{item}: metadata damaged")
                continue
            try:
                self._read_verified(
                    self.paths.version_dir(item.version_id) / SCHEDULE_FILE, item.sha256
                )
            except IntegrityError:
                problems.append(f"{item.version_id}: workbook does not match its fingerprint")
        if pointer is not None:
            try:
                active = self.get_version(pointer.version_id)
                if active.sha256 != pointer.sha256:
                    problems.append("active.json fingerprint differs from its version")
            except (NotFoundError, MetadataError):
                problems.append(f"active version {pointer.version_id} is missing or damaged")
        for folder in (self.paths.drafts, self.paths.versions):
            if folder.is_dir():
                problems += [
                    f"leftover {p.name} from an interrupted operation (run 'recover')"
                    for p in folder.iterdir()
                    if p.name.startswith(STAGING_PREFIX)
                ]
        return problems

    def recover(self, actor: Actor) -> list[str]:
        """Remove leftovers of interrupted operations. Never touches finished versions."""
        require(actor, Permission.PUBLISH)
        removed: list[str] = []
        with self._lock():
            for folder in (self.paths.drafts, self.paths.versions):
                if not folder.is_dir():
                    continue
                for item in folder.iterdir():
                    if item.name.startswith(STAGING_PREFIX) and item.is_dir():
                        shutil.rmtree(item)
                        removed.append(item.name)
            for tmp in self.paths.publish.glob(".*.tmp"):
                tmp.unlink(missing_ok=True)
                removed.append(tmp.name)
            self._audit("recovered", actor, removed=len(removed))
        return removed
