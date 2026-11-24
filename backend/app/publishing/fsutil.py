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
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ValidationError

from app.publishing.errors import MetadataError

_RETRY_ATTEMPTS = 60  # ~5 s in total with the growing delay below


def _retry_delay(attempt: int) -> float:
    return min(0.01 * (attempt + 1), 0.1)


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
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == _RETRY_ATTEMPTS - 1:
                raise
            time.sleep(_retry_delay(attempt))


def read_bytes_with_retry(path: Path) -> bytes:
    """Read a file that may be in the middle of an atomic replace (Windows)."""
    for attempt in range(_RETRY_ATTEMPTS):
        try:
            return path.read_bytes()
        except PermissionError:
            if attempt == _RETRY_ATTEMPTS - 1:
                raise
            time.sleep(_retry_delay(attempt))
    raise AssertionError("unreachable")  # pragma: no cover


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
    """Append one event and flush it to disk (audit log)."""
    line = json.dumps(event, sort_keys=True, default=str) + "\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())
