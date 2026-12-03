"""The storage abstraction the staff API depends on (Phase 7A).

Today:   PublishingService (local folder data/publish) satisfies this Protocol.
Phase 7C: a SharePoint-backed implementation (university-approved storage, Microsoft
          Graph with Sites.Selected) will satisfy the same Protocol on the staff
          server. The kiosk keeps its local folder and PULLS published versions into
          it; it never accepts inbound connections and never exposes its folder.

The staff API only ever calls these methods, so swapping storage changes no endpoint.
"""

from __future__ import annotations

from typing import Any, Protocol

from app.publishing.auth import Actor
from app.publishing.models import ActivePointer, DraftRecord, VersionRecord


class PublicationBackend(Protocol):
    def stage_upload(
        self, data: bytes, filename: str, actor: Actor, *, via: str = "portal"
    ) -> DraftRecord: ...

    def validate(self, draft_id: str, actor: Actor) -> DraftRecord: ...

    def publish(
        self, draft_id: str, actor: Actor, reason: str = "", *, acknowledge_drop: bool = False
    ) -> VersionRecord: ...

    def read_active_workbook(self, actor: Actor) -> tuple[bytes, str, str]: ...

    def import_status(self, limit: int = 50) -> list[dict[str, Any]]: ...

    def rollback(self, version_id: str, actor: Actor, reason: str = "") -> ActivePointer: ...

    def get_draft(self, draft_id: str) -> DraftRecord: ...

    def get_version(self, version_id: str) -> VersionRecord: ...

    def list_drafts(self) -> list[DraftRecord | str]: ...

    def list_versions(self) -> list[VersionRecord | str]: ...

    def read_active_pointer(self) -> ActivePointer | None: ...

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]: ...

    def record_event(self, event: str, actor: Actor, **fields: str) -> None: ...
