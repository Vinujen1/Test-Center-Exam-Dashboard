"""Staff API endpoints. Each one: check permission -> call the publishing backend ->
return an allow-listed response model. No business logic lives here.

Permissions (enforced HERE, server-side, whatever the UI shows):
    VIEW      dashboard, drafts, reports, active, versions, rooms   (Staff, Admin)
    STAGE     upload                                                 (Staff, Admin)
    VALIDATE  re-validate a draft                                    (Staff, Admin)
    PUBLISH   publish a validated draft                              (Admin)
    ROLLBACK  re-activate an earlier version                         (Admin)
"""

from __future__ import annotations

import json
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from starlette.concurrency import run_in_threadpool

from app.admin import schemas as s
from app.admin.auth import (
    SESSION_COOKIE,
    DevSessionProvider,
    Principal,
    current_principal,
    get_provider,
    require,
)
from app.publishing.auth import Permission
from app.publishing.backend import PublicationBackend
from app.publishing.errors import MetadataError
from app.schedule.locations import KNOWN_LOCATIONS_FILE

router = APIRouter(prefix="/v1")
UPLOAD_PATH = "/api/v1/drafts"


def _backend(request: Request) -> PublicationBackend:
    backend: PublicationBackend = request.app.state.publishing
    return backend


Backend = Annotated[PublicationBackend, Depends(_backend)]


# ------------------------------------------------------------------ session
@router.get("/auth/session", response_model=s.SessionOut)
def session(principal: Annotated[Principal, Depends(current_principal)]) -> s.SessionOut:
    return s.SessionOut(
        identity=principal.identity,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        permissions=principal.permissions(),
        csrf_token=principal.csrf_token,
        auth_mode=principal.kind,
    )


@router.post("/auth/dev-login", response_model=s.SessionOut)
def dev_login(body: s.DevLoginIn, request: Request, response: Response) -> s.SessionOut:
    """DEVELOPMENT ONLY. Absent (404) unless the development provider is active."""
    provider = get_provider(request)
    if not isinstance(provider, DevSessionProvider):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    try:
        token, principal = provider.sign_in(body.identity)
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown test identity.") from None
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,  # not readable by page scripts
        samesite="strict",  # never sent on cross-site requests
        path="/",
        max_age=8 * 60 * 60,
        # secure=True is required in Phase 7B (HTTPS); loopback dev is plain HTTP.
    )
    return s.SessionOut(
        identity=principal.identity,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        permissions=principal.permissions(),
        csrf_token=principal.csrf_token,
        auth_mode=principal.kind,
    )


@router.post("/auth/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    _: Annotated[Principal, Depends(current_principal)],
) -> None:
    provider = get_provider(request)
    if isinstance(provider, DevSessionProvider):
        provider.sign_out(request.cookies.get(SESSION_COOKIE))
    response.delete_cookie(SESSION_COOKIE, path="/")


# ------------------------------------------------------------------ dashboard
@router.get("/dashboard", response_model=s.DashboardOut)
def dashboard(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> s.DashboardOut:
    active: s.ActiveOut | None = None
    counts: s.CountsOut | None = None
    problem: str | None = None
    try:
        pointer = backend.read_active_pointer()
        if pointer is not None:
            version = backend.get_version(pointer.version_id)
            active = s.active_out(pointer, version)
            counts = s.counts_out(version)
    except MetadataError:
        problem = "The record of the active schedule is damaged. Please contact IT."
    drafts = [d for d in backend.list_drafts() if not isinstance(d, str)]
    activity = [a for a in (s.activity_out(e) for e in backend.recent_events(15)) if a]
    return s.DashboardOut(
        active=active,
        active_problem=problem,
        counts=counts,
        drafts_ready=sum(1 for d in drafts if d.state.value == "validated"),
        drafts_rejected=sum(1 for d in drafts if d.state.value == "rejected"),
        recent_activity=activity,
    )


# ------------------------------------------------------------------ drafts
@router.get("/drafts", response_model=list[s.DraftListItem])
def list_drafts(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> list[s.DraftListItem]:
    return [s.draft_list_item(d) for d in backend.list_drafts() if not isinstance(d, str)]


@router.post("/drafts", response_model=s.DraftOut, status_code=201)
async def upload(
    request: Request,
    backend: Backend,
    principal: Annotated[Principal, Depends(require(Permission.STAGE))],
    x_upload_filename: Annotated[str, Header(max_length=300)],
) -> s.DraftOut:
    """Body = the raw .xlsx bytes (size-limited by middleware before this runs)."""
    data = await request.body()
    draft = await run_in_threadpool(
        backend.stage_upload, data, unquote(x_upload_filename), principal.actor()
    )
    return s.draft_out(draft)


@router.get("/drafts/{draft_id}", response_model=s.DraftOut)
def get_draft(
    draft_id: str,
    backend: Backend,
    _: Annotated[Principal, Depends(require(Permission.VIEW))],
) -> s.DraftOut:
    return s.draft_out(backend.get_draft(draft_id))


@router.post("/drafts/{draft_id}/validate", response_model=s.DraftOut)
async def validate(
    draft_id: str,
    backend: Backend,
    principal: Annotated[Principal, Depends(require(Permission.VALIDATE))],
) -> s.DraftOut:
    draft = await run_in_threadpool(backend.validate, draft_id, principal.actor())
    return s.draft_out(draft)


@router.post("/drafts/{draft_id}/publish", response_model=s.VersionOut)
async def publish(
    draft_id: str,
    body: s.ConfirmIn,
    backend: Backend,
    principal: Annotated[Principal, Depends(require(Permission.PUBLISH))],
) -> s.VersionOut:
    version = await run_in_threadpool(backend.publish, draft_id, principal.actor(), body.reason)
    return s.version_out(version, version.version_id)


# ------------------------------------------------------------------ versions
def _active_id(backend: PublicationBackend) -> str | None:
    try:
        pointer = backend.read_active_pointer()
    except MetadataError:
        return None
    return pointer.version_id if pointer else None


@router.get("/active", response_model=s.ActiveOut | None)
def active(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> s.ActiveOut | None:
    pointer = backend.read_active_pointer()
    if pointer is None:
        return None
    return s.active_out(pointer, backend.get_version(pointer.version_id))


@router.get("/versions", response_model=list[s.VersionOut])
def list_versions(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> list[s.VersionOut]:
    active_id = _active_id(backend)
    return [s.version_out(v, active_id) for v in backend.list_versions() if not isinstance(v, str)]


@router.get("/versions/{version_id}", response_model=s.VersionOut)
def get_version(
    version_id: str,
    backend: Backend,
    _: Annotated[Principal, Depends(require(Permission.VIEW))],
) -> s.VersionOut:
    return s.version_out(backend.get_version(version_id), _active_id(backend))


@router.post("/versions/{version_id}/rollback", response_model=s.ActiveOut)
async def rollback(
    version_id: str,
    body: s.ConfirmIn,
    backend: Backend,
    principal: Annotated[Principal, Depends(require(Permission.ROLLBACK))],
) -> s.ActiveOut:
    pointer = await run_in_threadpool(backend.rollback, version_id, principal.actor(), body.reason)
    return s.active_out(pointer, backend.get_version(pointer.version_id))


# ------------------------------------------------------------------ rooms (read-only)
@router.get("/rooms", response_model=s.RoomsOut)
def rooms(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> s.RoomsOut:
    raw = json.loads(KNOWN_LOCATIONS_FILE.read_text(encoding="utf-8"))
    verified_routes = set(raw.get("verifiedRoutes", []))
    by_place: dict[str, list[s.RoomAliasOut]] = {}
    for alias in raw["aliases"]:
        by_place.setdefault(alias["placeId"], []).append(
            s.RoomAliasOut(text=alias["text"], verified=bool(alias["verified"]))
        )
    rooms_out = [
        s.RoomOut(place_id=pid, aliases=aliases, route_verified=pid in verified_routes)
        for pid, aliases in sorted(by_place.items())
    ]
    active_locations: list[s.LocationOut] = []
    active_id = _active_id(backend)
    if active_id:
        active_locations = s.version_out(backend.get_version(active_id), active_id).locations
    return s.RoomsOut(
        rooms=rooms_out,
        unverified_aliases=[a for r in rooms_out for a in r.aliases if not a.verified],
        active_schedule_locations=active_locations,
        routes_verified=sum(1 for r in rooms_out if r.route_verified),
        routes_pending=sum(1 for r in rooms_out if not r.route_verified),
    )
