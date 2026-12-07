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
import re
import shutil
from collections import Counter
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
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
    rename_dir_with_retry,
    sha256_bytes,
    write_new_file,
)
from app.publishing.lock import PublicationLock
from app.publishing.models import (
    ActivePointer,
    DatedHead,
    DraftRecord,
    DraftState,
    ImportLedger,
    IssueEntry,
    LocationEntry,
    Rejection,
    ScheduleComparison,
    UploadsLedger,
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
        significant_drop_ratio: float = 0.5,
    ) -> None:
        self.paths = PublishPaths(data_dir)
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock_timeout = lock_timeout
        self._aliases_path = aliases_path
        # A draft with fewer than (1 - ratio) x the active schedule's exam entries needs an
        # explicit acknowledgement to publish (guards against a half-copied export). Counts,
        # not student overlap: each exam day is its own schedule with different students.
        self._drop_ratio = significant_drop_ratio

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

    def import_status(self, limit: int = 50) -> list[dict[str, Any]]:
        """Recent folder import outcomes (incoming/ AND uploads/), newest first.
        Non-sensitive: display names (long numbers masked for uploads), codes and counts."""
        entries: list[tuple[datetime, dict[str, Any]]] = []
        try:
            ledger = read_model(self.paths.import_ledger, ImportLedger)
            entries += [
                (e.at, e.model_dump(mode="json", exclude={"mtime_ns"}))
                for e in ledger.entries.values()
            ]
        except FileNotFoundError:
            pass
        except MetadataError:
            logger.warning("Import ledger unreadable")
        try:
            uploads = read_model(self.paths.uploads_ledger, UploadsLedger)
            entries += [
                (
                    e.at,
                    {
                        "file": f"uploads\\{e.file}",
                        "size": e.size,
                        "status": e.status,
                        "detail": e.detail,
                        "draft_id": e.draft_id,
                        "at": e.at.isoformat(),
                        "exam_date": e.exam_date.isoformat() if e.exam_date else None,
                        "version_id": e.version_id,
                    },
                )
                for e in uploads.entries.values()
                if not e.missing
            ]
        except FileNotFoundError:
            pass
        except MetadataError:
            logger.warning("Uploads ledger unreadable")
        entries.sort(key=lambda pair: pair[0], reverse=True)
        return [row for _, row in entries[:limit]]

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
        # Atomic on the same volume; fails if final exists. On Windows the rename is refused
        # while ANY file inside is open (antivirus / indexer scanning the new workbook):
        # that brief state is waited out, boundedly (incident 2026-12-05).
        rename_dir_with_retry(staging, final)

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
        """Publication history, newest first, in a DETERMINISTIC order.

        Version ids only have one-second resolution (plus a random suffix), so ordering by
        id alone is random for versions published in the same second. Records are ordered
        by published_at (strictly increasing, see _next_publish_time), then version_id as a
        final tie-break. A damaged entry is returned as its id, after all readable ones.
        """
        records: list[VersionRecord] = []
        damaged: list[str] = []
        for version_id in self._ids(self.paths.versions, VERSION_ID):
            try:
                records.append(self.get_version(version_id))
            except (MetadataError, NotFoundError):
                damaged.append(version_id)
        records.sort(key=lambda v: (v.published_at, v.version_id), reverse=True)
        return [*records, *damaged]

    def _next_publish_time(self) -> datetime:
        """The clock, but always LATER than every existing version (call under the lock).

        Guarantees publication order is recorded even if two publishes land on the same
        clock tick (Windows clocks can be coarse) or the system clock steps backwards.
        """
        now = self._clock()
        latest = max(
            (v.published_at for v in self.list_versions() if not isinstance(v, str)),
            default=None,
        )
        if latest is not None and now <= latest:
            now = latest + timedelta(microseconds=1)
        return now

    # ------------------------------------------------------------------ stage + validate
    def stage(self, source: str | Path, actor: Actor, *, via: str = "cli") -> DraftRecord:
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
        return self._create_draft(data, path.name, actor, via)

    def stage_upload(
        self, data: bytes, filename: str, actor: Actor, *, via: str = "portal"
    ) -> DraftRecord:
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
        return self._create_draft(data, filename, actor, via)

    def find_draft_by_sha256(self, sha256: str) -> DraftRecord | None:
        """An existing draft with exactly these bytes (duplicate-import detection)."""
        for entry in self.list_drafts():
            if not isinstance(entry, str) and entry.sha256 == sha256:
                return entry
        return None

    def _create_draft(self, data: bytes, filename: str, actor: Actor, via: str) -> DraftRecord:
        now = self._clock()
        draft_id = new_id("d", now)
        record = DraftRecord(
            draft_id=draft_id,
            state=DraftState.IMPORTED,
            source=via,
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
        self._audit("draft_imported", actor, draft_id=draft_id, sha256=record.sha256, via=via)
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
        summary = summary.model_copy(update={"comparison": self.compare_with_active(parsed)})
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

    # ------------------------------------------------------------------ comparison
    def compare_with_active(self, parsed: ParsedSchedule) -> ScheduleComparison | None:
        """Counts of students kept / added / removed versus the active schedule.

        Only counts leave this function; student numbers are compared in memory and
        never stored. None when nothing is active or the active file cannot be read.
        """
        try:
            pointer = self.read_active_pointer()
            if pointer is None:
                return None
            version = self.get_version(pointer.version_id)
            folder = self.paths.version_dir(pointer.version_id)
            active = parse_schedule_bytes(
                self._read_verified(folder / SCHEDULE_FILE, version.sha256)
            )
        except (MetadataError, NotFoundError, IntegrityError, ScheduleRejectedError, OSError):
            logger.warning("Active schedule unavailable for comparison")
            return None
        old, new = set(active.index), set(parsed.index)
        removed = len(old - new)
        return ScheduleComparison(
            active_version_id=pointer.version_id,
            active_students=len(old),
            active_records=active.assignment_count,
            students_kept=len(old & new),
            students_added=len(new - old),
            students_removed=removed,
            records_delta=parsed.assignment_count - active.assignment_count,
            significant_drop=(
                active.assignment_count > 0
                and parsed.assignment_count < active.assignment_count * (1 - self._drop_ratio)
            ),
        )

    # ------------------------------------------------------------------ publish
    def publish(
        self,
        draft_id: str,
        actor: Actor,
        reason: str = "",
        *,
        acknowledge_drop: bool = False,
        exam_date: date | None = None,
        activate: bool = True,
    ) -> VersionRecord:
        """Make a VALIDATED draft the active schedule. Explicit, authorised, atomic.

        Dated automatic import only: `exam_date` tags the version with its exam day, and
        `activate=False` stores it for a FUTURE day without making it live."""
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
                parsed = parse_schedule_bytes(data)  # defence in depth: re-check the exact bytes
            except ScheduleRejectedError as exc:
                raise StateError(f"draft no longer validates ({exc.reason.value})") from exc
            # Re-compare against what is active NOW (it may have changed since validation).
            comparison = self.compare_with_active(parsed)
            if comparison is not None and comparison.significant_drop and not acknowledge_drop:
                self._audit("publish_held", actor, draft_id=draft_id, reason="significant_drop")
                raise StateError("draft drops many students; acknowledgement required")

            now = self._next_publish_time()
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
                exam_date=exam_date,
            )
            # 1. Immutable version folder (staged, then renamed into place).
            self._write_staged_dir(
                self.paths.versions,
                self.paths.version_dir(version.version_id),
                {SCHEDULE_FILE: data, VERSION_META: version.model_dump_json(indent=2).encode()},
            )
            # 2. THE COMMIT POINT: re-point active.json (atomic replace).
            previous = self._previous_version_id()
            if activate:
                self._activate(version, actor, "publish", reason, previous, now)
            if exam_date is not None:
                self._write_dated_head(version, now)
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
                previous_version_id=previous if activate else None,
                reason=reason,
                exam_date=exam_date.isoformat() if exam_date else None,
                activated=activate,
            )
            logger.info("Published %s (activated: %s)", version.version_id, activate)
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
            exam_date=version.exam_date,
        )
        atomic_write_model(self.paths.active, pointer)
        return pointer

    # ------------------------------------------------------------------ dated schedules
    def read_dated_head(self, exam_date: date) -> DatedHead | None:
        try:
            return read_model(self.paths.dated_head(exam_date), DatedHead)
        except FileNotFoundError:
            return None

    def _write_dated_head(self, version: VersionRecord, now: datetime) -> None:
        assert version.exam_date is not None  # noqa: S101 - caller checked
        self.paths.dated.mkdir(parents=True, exist_ok=True)
        atomic_write_model(
            self.paths.dated_head(version.exam_date),
            DatedHead(
                exam_date=version.exam_date,
                version_id=version.version_id,
                sha256=version.sha256,
                updated_at=now,
            ),
        )

    def activate_scheduled(self, version_id: str, actor: Actor, reason: str) -> ActivePointer:
        """A dated schedule's exam day has begun: make its (already published) version live."""
        require(actor, Permission.PUBLISH)
        check_id(version_id, VERSION_ID, "version")
        with self._lock():
            version, path = self.version_file(version_id)
            self._read_verified(path, version.sha256)
            previous = self._previous_version_id()
            if previous == version_id:
                raise StateError("that version is already active")
            pointer = self._activate(
                version, actor, "scheduled", clean_reason(reason), previous, self._clock()
            )
            self._audit(
                "scheduled_activated",
                actor,
                version_id=version_id,
                previous_version_id=previous,
                exam_date=version.exam_date.isoformat() if version.exam_date else None,
            )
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
            if version.exam_date is not None:
                # Later automatic imports for that day build on what the Admin chose.
                self._write_dated_head(version, self._clock())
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
    # ------------------------------------------------------------------ download
    def read_active_workbook(self, actor: Actor) -> tuple[bytes, str, str]:
        """(bytes, display file name, version id) of the ACTIVE approved workbook.

        Integrity-checked; audited. The staff API serves it only to callers with the
        DOWNLOAD permission; the student kiosk has no route to it at all.
        """
        require(actor, Permission.DOWNLOAD)
        pointer = self.read_active_pointer()
        if pointer is None:
            raise NotFoundError("nothing has been published")
        version = self.get_version(pointer.version_id)
        folder = self.paths.version_dir(pointer.version_id)
        data = self._read_verified(folder / SCHEDULE_FILE, version.sha256)
        self._audit("workbook_downloaded", actor, version_id=pointer.version_id)
        return data, version.original_filename, pointer.version_id

    # ------------------------------------------------------------------ retention
    def prune_drafts(
        self, actor: Actor, older_than_days: int, *, dry_run: bool = True
    ) -> list[str]:
        """Delete UNPUBLISHED drafts (and their workbook copies) older than N days.

        Published versions are never touched (they are the approved history and the
        rollback targets). Admin only. dry_run=True only lists what would be removed.
        """
        require(actor, Permission.PUBLISH)
        if older_than_days < 1:
            raise StateError("retention must be at least one day")
        cutoff = self._clock() - timedelta(days=older_than_days)
        doomed = [
            d.draft_id
            for d in self.list_drafts()
            if not isinstance(d, str)
            and d.state is not DraftState.PUBLISHED
            and d.created_at < cutoff
        ]
        if not dry_run:
            for draft_id in doomed:
                shutil.rmtree(self.paths.draft_dir(draft_id))
            self._audit("drafts_pruned", actor, count=len(doomed), older_than_days=older_than_days)
        return doomed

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
