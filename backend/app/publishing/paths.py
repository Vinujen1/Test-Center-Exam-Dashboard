"""Where everything lives, and the rules for paths, names and ids.

    <data_dir>/                      (git-ignored; default <project>/data)
      uploads/                       THE staff folder: workbooks are imported for TODAY and
                                     published automatically by the kiosk (app.publishing.uploads)
        IMPORT-STATUS.txt            plain-text result of every workbook (written by us)
      incoming/                      advanced: drafts (root) or dated folders (YYYY-MM-DD/)
      publish/
        drafts/<draft_id>/           schedule.xlsx + draft.json
        versions/<version_id>/       schedule.xlsx + version.json   (never modified)
        active.json                  pointer to the live version (replaced atomically)
        audit.jsonl                  append-only event log (no student data)
        .publish.lock                exists only while a publish/rollback runs

Security rules enforced here:
  * sources must resolve INSIDE incoming/ (symlinks and ".." cannot escape)
  * ids must match a strict pattern before they are ever joined to a path
  * the original file name is reduced to a safe, short display name
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from app.publishing.errors import InvalidIdError, SourceRejectedError

SCHEDULE_FILE = "schedule.xlsx"
DRAFT_ID = re.compile(r"d-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
VERSION_ID = re.compile(r"v-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}")
# data/incoming/YYYY-MM-DD/: the folder name IS the exam date (the workbook has no date).
DATED_FOLDER = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_SAFE_NAME = re.compile(r"[^A-Za-z0-9 ._()-]")
MAX_DISPLAY_NAME = 100


def new_id(prefix: str, now: datetime) -> str:
    """'v-20261210T143000Z-1a2b3c4d': sortable by time, unguessable, collision-free."""
    return f"{prefix}-{now:%Y%m%dT%H%M%SZ}-{secrets.token_hex(4)}"


def check_id(value: str, pattern: re.Pattern[str], kind: str) -> str:
    if not pattern.fullmatch(value):
        raise InvalidIdError(f"not a valid {kind} id")
    return value


def safe_display_name(name: str) -> str:
    """A file name safe to store and print: base name only, limited characters."""
    base = Path(name).name
    cleaned = _SAFE_NAME.sub("_", base)[:MAX_DISPLAY_NAME]
    return cleaned or SCHEDULE_FILE


@dataclass(frozen=True)
class PublishPaths:
    data_dir: Path

    @property
    def incoming(self) -> Path:
        return self.data_dir / "incoming"

    @property
    def uploads(self) -> Path:
        """The ONE folder staff use day to day (see app.publishing.uploads)."""
        return self.data_dir / "uploads"

    @property
    def uploads_status_text(self) -> Path:
        return self.uploads / "IMPORT-STATUS.txt"

    @property
    def uploads_ledger(self) -> Path:
        """Hashed file name -> latest outcome (what was already imported, and for which day)."""
        return self.publish / "uploads-ledger.json"

    @property
    def publish(self) -> Path:
        return self.data_dir / "publish"

    @property
    def drafts(self) -> Path:
        return self.publish / "drafts"

    @property
    def versions(self) -> Path:
        return self.publish / "versions"

    @property
    def active(self) -> Path:
        return self.publish / "active.json"

    @property
    def audit(self) -> Path:
        return self.publish / "audit.jsonl"

    @property
    def lock(self) -> Path:
        return self.publish / ".publish.lock"

    @property
    def import_ledger(self) -> Path:
        return self.publish / "import-ledger.json"

    @property
    def import_history(self) -> Path:
        """Append-only: every incoming-folder outcome, never overwritten (the ledger above
        keeps only the LATEST outcome per file, to know what was already handled)."""
        return self.publish / "import-history.jsonl"

    @property
    def received(self) -> Path:
        """received/<sha256>.xlsx: dated workbooks whose records are in a day's schedule,
        kept so a later REPLACEMENT of the same file can be compared with it."""
        return self.publish / "received"

    @property
    def import_lock(self) -> Path:
        return self.publish / ".import.lock"

    @property
    def dated(self) -> Path:
        """publish/dated/YYYY-MM-DD.json: the newest version for each exam day."""
        return self.publish / "dated"

    def dated_head(self, exam_date: date) -> Path:
        return self.dated / f"{exam_date.isoformat()}.json"

    def ensure(self) -> None:
        for folder in (self.incoming, self.drafts, self.versions, self.dated):
            folder.mkdir(parents=True, exist_ok=True)

    def draft_dir(self, draft_id: str) -> Path:
        return self.drafts / check_id(draft_id, DRAFT_ID, "draft")

    def version_dir(self, version_id: str) -> Path:
        return self.versions / check_id(version_id, VERSION_ID, "version")

    def resolve_incoming(self, source: str | Path) -> Path:
        """Turn a CLI argument into a file inside incoming/, or refuse.

        Accepts a bare name ("day1.xlsx") or a path. After resolving symlinks and "..",
        the file must still be inside incoming/ (so "..\\..\\Sample.xlsx" is refused).
        """
        candidate = Path(source)
        if not candidate.is_absolute():
            candidate = self.incoming / candidate
        try:
            resolved = candidate.resolve(strict=True)
        except (FileNotFoundError, OSError) as exc:
            raise SourceRejectedError("file not found in the incoming folder") from exc
        root = self.incoming.resolve()
        if not resolved.is_relative_to(root):
            raise SourceRejectedError("files must be placed in the incoming folder")
        if not resolved.is_file():
            raise SourceRejectedError("not a regular file")
        if resolved.suffix.lower() != ".xlsx":
            raise SourceRejectedError("only .xlsx workbooks are accepted")
        if resolved.name.startswith("~$"):
            raise SourceRejectedError("that is an Excel lock file, not a workbook")
        return resolved
