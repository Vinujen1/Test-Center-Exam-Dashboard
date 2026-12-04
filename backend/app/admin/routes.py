"""Staff API endpoints. Each one: check permission -> call the publishing backend ->
return an allow-listed response model. No business logic lives here.

Permissions (enforced HERE, server-side, whatever the UI shows):
    VIEW      dashboard, drafts, reports, active, versions, rooms   (Staff, Admin)
    STAGE     upload                                                 (Staff, Admin)
    VALIDATE  re-validate a draft                                    (Staff, Admin)
    PUBLISH   publish a validated draft                              (Admin)
    ROLLBACK  re-activate an earlier version                         (Admin)
    DOWNLOAD  download the ACTIVE approved workbook                  (Staff, Admin)
"""

from __future__ import annotations

import json
import logging
import re
from typing import Annotated
from urllib.parse import unquote

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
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
from app.admin.entra import (
    FLOW_COOKIE,
    FLOW_COOKIE_PATH,
    EntraProvider,
    SignInFailedError,
)
from app.publishing.auth import Actor, Permission
from app.publishing.backend import PublicationBackend
from app.publishing.errors import MetadataError
from app.schedule.locations import KNOWN_LOCATIONS_FILE

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/v1")
SIGN_IN_PAGE = "/sign-in/"
UPLOAD_PATH = "/api/v1/drafts"
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _backend(request: Request) -> PublicationBackend:
    backend: PublicationBackend = request.app.state.publishing
    return backend


Backend = Annotated[PublicationBackend, Depends(_backend)]


# ------------------------------------------------------------------ session
def _session_out(principal: Principal) -> s.SessionOut:
    expiry = principal.expiry
    return s.SessionOut(
        identity=principal.identity,
        display_name=principal.display_name,
        roles=sorted(principal.roles),
        permissions=principal.permissions(),
        csrf_token=principal.csrf_token,
        auth_mode=principal.kind,
        idle_timeout_seconds=expiry.idle_timeout_seconds if expiry else None,
        idle_expires_in_seconds=expiry.idle_expires_in_seconds if expiry else None,
        expires_in_seconds=expiry.expires_in_seconds if expiry else None,
    )


@router.get("/auth/session", response_model=s.SessionOut)
def session(principal: Annotated[Principal, Depends(current_principal)]) -> s.SessionOut:
    """Who am I, and how long until my session ends. Counts as activity, like any
    authenticated request (the portal does not poll it)."""
    return _session_out(principal)


@router.post("/auth/dev-login", response_model=s.SessionOut)
def dev_login(body: s.DevLoginIn, request: Request, response: Response) -> s.SessionOut:
    """DEVELOPMENT ONLY. Absent (404) unless the development provider is active."""
    provider = get_provider(request)
    if not isinstance(provider, DevSessionProvider):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    try:
        # Rotation: whatever session this browser already had is ended; a new id is issued.
        token, principal = provider.sign_in(
            body.identity, previous_token=request.cookies.get(SESSION_COOKIE)
        )
    except KeyError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Unknown test identity.") from None
    _set_session_cookie(response, token, provider.sessions.absolute_seconds)
    return _session_out(principal)


def _set_session_cookie(response: Response, token: str, max_age_seconds: float) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,  # not readable by page scripts
        samesite="strict",  # never sent on cross-site requests
        path="/",
        # The browser may drop it at the absolute limit; the SERVER enforces both limits.
        max_age=int(max_age_seconds),
        # secure=True is required if the portal is ever served over HTTPS (off loopback).
    )


def _audit(request: Request, event: str, actor: Actor, **fields: str) -> None:
    """Sign-in events: who and a reason CODE only (never tokens, codes or claims)."""
    try:
        request.app.state.publishing.record_event(event, actor, **fields)
    except Exception as exc:  # noqa: BLE001 - auditing must not break sign-in/out
        logger.warning("Could not record %s in the audit log (%s)", event, type(exc).__name__)


@router.get("/auth/options", response_model=s.AuthOptionsOut)
def auth_options(request: Request) -> s.AuthOptionsOut:
    """Public: which sign-in the portal should offer. Names the mode only, nothing else."""
    return s.AuthOptionsOut(mode=get_provider(request).mode)


def _entra(request: Request) -> EntraProvider:
    provider = get_provider(request)
    if not isinstance(provider, EntraProvider):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not found.")
    return provider


@router.get("/auth/login", response_class=RedirectResponse, status_code=302)
def login(request: Request) -> RedirectResponse:
    """Start Microsoft sign-in (a full-page navigation, not fetch). The flow (state, nonce,
    PKCE verifier) stays on the server; the browser gets only a random single-use key."""
    provider = _entra(request)
    # Entra returns the browser to the REGISTERED host only; a flow started on the other
    # loopback name would lose its cookie (risk R5). Move there first.
    origin = provider.config.redirect_origin
    if f"{request.url.scheme}://{request.headers.get('host', '')}" != origin:
        return RedirectResponse(f"{origin}{request.url.path}", status_code=302)
    try:
        flow_token, authorize_url = provider.begin()
    except Exception as exc:  # noqa: BLE001 - Microsoft unreachable: say so, generically
        logger.warning("Staff sign-in could not start (%s)", type(exc).__name__)
        return RedirectResponse(f"{SIGN_IN_PAGE}?error=unavailable", status_code=302)
    response = RedirectResponse(authorize_url, status_code=302)
    response.set_cookie(
        FLOW_COOKIE,
        flow_token,
        httponly=True,
        samesite="lax",  # Entra's return is a cross-site top-level GET
        path=FLOW_COOKIE_PATH,
        max_age=int(provider.flows.ttl_seconds),
    )
    return response


@router.get("/auth/callback", response_class=RedirectResponse, status_code=302)
def callback(request: Request) -> RedirectResponse:
    """Finish Microsoft sign-in (docs/authentication.md §5.4). Success: a NEW session and
    back to the portal. Any failure: no session, the same generic message, a reason code
    in the audit log. The query string (authorization code) is never logged."""
    provider = _entra(request)
    pairs = request.query_params.multi_items()
    keys = [key for key, _ in pairs]
    try:
        if len(keys) != len(set(keys)):  # a repeated parameter is never legitimate
            raise SignInFailedError("duplicate_parameter")
        token, principal = provider.complete(
            request.cookies.get(FLOW_COOKIE),
            dict(pairs),
            previous_token=request.cookies.get(SESSION_COOKIE),
        )
    except SignInFailedError as exc:
        logger.warning("Staff sign-in refused (%s)", exc.reason)
        _audit(request, "sign_in_denied", Actor(kind="entra", name="unknown"), code=exc.reason)
        response = RedirectResponse(f"{SIGN_IN_PAGE}?error=signin_failed", status_code=302)
    else:
        logger.info("Staff sign-in: %s", principal.actor().name)
        _audit(request, "sign_in", principal.actor())
        response = RedirectResponse("/", status_code=302)
        _set_session_cookie(response, token, provider.sessions.absolute_seconds)
    response.delete_cookie(FLOW_COOKIE, path=FLOW_COOKIE_PATH, httponly=True, samesite="lax")
    return response


@router.post("/auth/logout", status_code=204, response_model=None)
def logout(
    request: Request,
    principal: Annotated[Principal, Depends(current_principal)],
) -> Response:
    """Ends the session. Development: 204. Entra: 200 with Microsoft's sign-out URL, which
    the portal opens so the shared browser does not stay signed in to Microsoft."""
    provider = get_provider(request)
    response: Response = Response(status_code=204)
    if isinstance(provider, DevSessionProvider):
        provider.sign_out(request.cookies.get(SESSION_COOKIE))
    elif isinstance(provider, EntraProvider):
        provider.sign_out(request.cookies.get(SESSION_COOKIE))
        _audit(request, "sign_out", principal.actor())
        body = s.LogoutOut(sign_out_url=provider.sign_out_url()).model_dump_json()
        response = Response(body, status_code=200, media_type="application/json")
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, samesite="strict")
    return response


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
    version = await run_in_threadpool(
        lambda: backend.publish(
            draft_id, principal.actor(), body.reason, acknowledge_drop=body.acknowledge_drop
        )
    )
    return s.version_out(version, version.version_id)


# ------------------------------------------------------------------ workbook download
@router.get("/active/workbook")
async def download_active_workbook(
    backend: Backend,
    principal: Annotated[Principal, Depends(require(Permission.DOWNLOAD))],
) -> Response:
    """The ACTIVE approved workbook, exactly as published (integrity-checked).

    Staff edit it in desktop Excel and upload it again as a NEW draft; the live file is
    never edited in place. Served only here (staff API, loopback, signed in, DOWNLOAD
    permission), never by the student kiosk; Cache-Control: no-store (all /api).
    """
    data, filename, version_id = await run_in_threadpool(
        backend.read_active_workbook, principal.actor()
    )
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", filename)[:100] or "schedule.xlsx"
    if not safe.lower().endswith(".xlsx"):
        safe += ".xlsx"
    return Response(
        content=data,
        media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{safe}"',
            "X-Schedule-Version": version_id,
        },
    )


# ------------------------------------------------------------------ folder imports
@router.get("/imports", response_model=list[s.ImportOut])
def imports(
    backend: Backend, _: Annotated[Principal, Depends(require(Permission.VIEW))]
) -> list[s.ImportOut]:
    """What the incoming-folder importer did recently (refusals included)."""
    return [
        s.ImportOut(
            file=i["file"],
            size=i["size"],
            status=i["status"],
            detail=i["detail"],
            draft_id=i.get("draft_id"),
            at=i["at"],
            exam_date=i.get("exam_date"),
            version_id=i.get("version_id"),
        )
        for i in backend.import_status(50)
    ]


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
