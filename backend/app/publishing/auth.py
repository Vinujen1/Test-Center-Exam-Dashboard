"""Who may do what. Shaped for Microsoft Entra app roles, WITHOUT pretending to be Entra.

Phase 7 will build an Actor from a validated Entra access token:
    ExamSchedule.Staff -> VIEW, STAGE, VALIDATE
    ExamSchedule.Admin -> everything Staff can do + PUBLISH, ROLLBACK
and call the same PublishingService methods.

Today there is no login. The local CLI acts as a LOCAL OPERATOR: its authority comes
from Windows file permissions on the data/publish folder (only accounts allowed to write
there can publish). That is stated explicitly in the actor so audit records never
suggest an Entra-authenticated user did something.
"""

from __future__ import annotations

import getpass
from dataclasses import dataclass, field
from enum import StrEnum

from app.publishing.errors import NotAuthorizedError
from app.publishing.models import ActorRecord


class Permission(StrEnum):
    VIEW = "view"
    STAGE = "stage"
    VALIDATE = "validate"
    PUBLISH = "publish"
    ROLLBACK = "rollback"
    DOWNLOAD = "download"  # download the active approved workbook (contains student data)


ROLE_PERMISSIONS: dict[str, frozenset[Permission]] = {
    "ExamSchedule.Staff": frozenset(
        {Permission.VIEW, Permission.STAGE, Permission.VALIDATE, Permission.DOWNLOAD}
    ),
    "ExamSchedule.Admin": frozenset(Permission),
}


@dataclass(frozen=True)
class Actor:
    kind: str  # "local-cli" | "entra" (Phase 7) | "test"
    name: str
    roles: frozenset[str] = field(default_factory=frozenset)
    # Local operators are authorised by filesystem permissions, not roles.
    filesystem_authorised: bool = False

    def can(self, permission: Permission) -> bool:
        if self.filesystem_authorised:
            return True
        return any(permission in ROLE_PERMISSIONS.get(role, frozenset()) for role in self.roles)

    def record(self) -> ActorRecord:
        return ActorRecord(kind=self.kind, name=self.name)


def local_operator() -> Actor:
    """The person running the CLI on the kiosk PC, as Windows knows them."""
    try:
        name = getpass.getuser()
    except Exception:  # noqa: BLE001 - no user name available is not an error
        name = "unknown"
    return Actor(kind="local-cli", name=name[:64], filesystem_authorised=True)


def require(actor: Actor, permission: Permission) -> None:
    if not actor.can(permission):
        raise NotAuthorizedError(f"{actor.kind} actor may not {permission.value}")
