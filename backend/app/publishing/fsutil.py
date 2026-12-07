"""Crash-safe file operations (no database needed).

Atomic replacement: write the new content to a temporary file IN THE SAME FOLDER,
flush it to disk (fsync), then os.replace() it over the target. The rename is a single
filesystem operation, so a reader (or a reboot) sees the complete old file or the
complete new file, never a mix. Same-folder matters: a rename is only atomic within one
volume.

Windows note: os.replace fails with PermissionError while another process has the
target open, and a reader opening the file during the swap can briefly get
PermissionError too. Neither means the content is partial (it never is), so BOTH sides
retry with a short, growing delay before giving up (verified by a reader/writer race
test).

The same holds for every other file operation of a publication. Antivirus and the Search
indexer open a freshly written file for a moment, and while ANY file inside a folder is
open, Windows refuses to rename that folder (WinError 5): exactly what failed on
2026-12-05 when a new version folder was renamed into place. So every operation goes
through retry_file_operation(): bounded (~5 s), only for "someone has it open" errors,
and logged by OPERATION and PATH CATEGORY only (never a file name: an incoming file's
name could identify a student).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.publishing.errors import MetadataError

logger = logging.getLogger(__name__)

_RETRY_ATTEMPTS = 60  # ~5 s in total with the growing delay below
# Windows errors meaning "another process has it open right now", not "forbidden":
# 5 ACCESS_DENIED (e.g. renaming a folder while a file inside it is open),
# 32 SHARING_VIOLATION, 33 LOCK_VIOLATION. A PermissionError raised by open() carries no
# winerror at all (the C runtime reports errno 13 only), so "unknown" is retried too:
# the retry is bounded either way.
_TRANSIENT_WINERRORS = frozenset({5, 32, 33})


def _retry_delay(attempt: int) -> float:
    return min(0.01 * (attempt + 1), 0.1)


def _transient(exc: PermissionError) -> bool:
    winerror = getattr(exc, "winerror", None)
    return winerror is None or winerror in _TRANSIENT_WINERRORS


# ---------------------------------------------------------------------- diagnostics
_FILE_CATEGORIES = {
    "active.json": "active-pointer",
    "audit.jsonl": "audit-log",
    "import-ledger.json": "import-ledger",
    "import-history.jsonl": "import-history",
    ".publish.lock": "publication-lock",
    ".import.lock": "import-lock",
    "uploads-ledger.json": "uploads-ledger",
    "IMPORT-STATUS.txt": "uploads-status",
}
_FOLDER_CATEGORIES = {
    "versions": "versions",
    "drafts": "drafts",
    "dated": "dated-head",
    "received": "received",
    "incoming": "incoming",
    "uploads": "uploads",
}
_TMP_NAME = re.compile(r"\.(.+)\.[0-9a-f]{8}\.tmp")  # atomic_write_bytes' temporary file
_FAILURE_ATTR = "_publishing_file_failure"


def path_category(path: Path) -> str:
    """What KIND of file this is ("versions/staging", "active-pointer", ...). Safe to log:
    never contains a file name, id, folder name or anything from the workbook."""
    tmp = _TMP_NAME.fullmatch(path.name)
    name = tmp.group(1) if tmp else path.name
    if name in _FILE_CATEGORIES:
        return _FILE_CATEGORIES[name]
    parts = path.parts
    for index in range(len(parts) - 1, -1, -1):  # the nearest known folder wins
        part = parts[index]
        if part.startswith(".staging-"):
            parent = parts[index - 1] if index else ""
            return f"{parent}/staging" if parent in ("versions", "drafts") else "staging"
        if part in _FOLDER_CATEGORIES:
            return _FOLDER_CATEGORIES[part]
    return "other"


@dataclass(frozen=True)
class FileFailure:
    operation: str  # e.g. "rename_dir", "replace", "read", "append", "unlink"
    category: str  # path_category()
    winerror: int | None
    attempts: int


def annotate_failure(exc: OSError, operation: str, path: Path, *, attempts: int) -> None:
    """Attach WHICH operation on WHICH kind of path failed, for describe_failure()."""
    failure = FileFailure(operation, path_category(path), getattr(exc, "winerror", None), attempts)
    setattr(exc, _FAILURE_ATTR, failure)


def describe_failure(exc: BaseException) -> str:
    """'PermissionError during rename_dir on versions/staging (winerror 5, 60 attempts)',
    or just the exception's type name. Follows wrapped causes. No paths, no data."""
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        failure = getattr(current, _FAILURE_ATTR, None)
        if isinstance(failure, FileFailure):
            code = f"winerror {failure.winerror}, " if failure.winerror is not None else ""
            return (
                f"{type(exc).__name__} during {failure.operation} on {failure.category} "
                f"({code}{failure.attempts} attempt(s))"
            )
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return type(exc).__name__


def retry_file_operation[T](operation: str, path: Path, action: Callable[[], T]) -> T:
    """Run `action`, retrying a TRANSIENT PermissionError (another process has the file or
    a file inside the folder open) with a short growing delay, ~5 s at most. A failure
    that persists is re-raised unchanged, annotated for describe_failure()."""
    started = time.monotonic()
    attempt = 0
    while True:
        try:
            result = action()
        except PermissionError as exc:
            attempt += 1
            if attempt >= _RETRY_ATTEMPTS or not _transient(exc):
                annotate_failure(exc, operation, path, attempts=attempt)
                logger.warning(
                    "File %s on %s failed after %d attempt(s) over %.2f s (%s)",
                    operation,
                    path_category(path),
                    attempt,
                    time.monotonic() - started,
                    describe_failure(exc),
                )
                raise
            time.sleep(_retry_delay(attempt - 1))
            continue
        if attempt:
            logger.info(
                "File %s on %s succeeded after %d retry(ies) over %.2f s "
                "(another process had it open)",
                operation,
                path_category(path),
                attempt,
                time.monotonic() - started,
            )
        return result


def _fsync_dir(folder: Path) -> None:
    """Persist the rename itself (POSIX). Windows cannot fsync directories: skipped."""
    if os.name == "nt":
        return
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_with_retry(src: Path, dst: Path) -> None:
    retry_file_operation("replace", dst, lambda: os.replace(src, dst))


def rename_dir_with_retry(src: Path, dst: Path) -> None:
    """Rename a finished staging folder into place. Still atomic and still refuses an
    existing `dst` (FileExistsError is never retried); only "a file inside is open right
    now" is waited out."""
    retry_file_operation("rename_dir", src, lambda: os.rename(src, dst))


def unlink_with_retry(path: Path) -> None:
    retry_file_operation("unlink", path, lambda: path.unlink(missing_ok=True))


def read_bytes_with_retry(path: Path) -> bytes:
    """Read a file that may be in the middle of an atomic replace (Windows)."""
    return retry_file_operation("read", path, path.read_bytes)


def write_new_file(path: Path, data: bytes) -> None:
    """Create a file that must not already exist, and flush it to disk."""
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def atomic_write_bytes(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        write_new_file(tmp, data)
        replace_with_retry(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)  # only exists if something failed
    _fsync_dir(path.parent)


def atomic_write_model(path: Path, model: BaseModel) -> None:
    atomic_write_bytes(path, model.model_dump_json(indent=2).encode("utf-8"))


def read_model[M: BaseModel](path: Path, model: type[M]) -> M:
    """Read and validate a metadata file. Any problem -> MetadataError (never trusted)."""
    try:
        return model.model_validate_json(read_bytes_with_retry(path))
    except FileNotFoundError:
        raise
    except (OSError, ValidationError, ValueError) as exc:
        raise MetadataError(f"{path.name} is unreadable or not valid metadata") from exc


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def append_json_line(path: Path, event: dict[str, Any]) -> None:
    """Append one event and flush it to disk (audit log).

    Unbuffered binary append: a write refused because another process holds the file
    writes nothing, so retrying the whole open + write never duplicates or splits a line.
    os.linesep keeps the line endings the earlier text-mode appends produced."""
    data = (json.dumps(event, sort_keys=True, default=str) + os.linesep).encode("utf-8")

    def append() -> None:
        with path.open("ab", buffering=0) as handle:
            view = memoryview(data)
            while view:
                view = view[handle.write(view) :]
            os.fsync(handle.fileno())

    retry_file_operation("append", path, append)
