"""Phase 5 scheduling and computed-availability HTTP contracts."""

from __future__ import annotations

from datetime import date, time
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.scheduling.service import ComputedSlot, SchedulingService
from app.v2.shared.http import strong_etag


router = APIRouter(prefix="/api/v2", tags=["Scheduling V2"])


class TemplateInput(BaseModel):
    practitioner_public_id: UUID
    location_public_id: UUID
    service_public_id: UUID | None = None
    weekday: int = Field(ge=0, le=6)
    local_start: time
    local_end: time
    valid_from: date
    valid_until: date


class ExceptionInput(BaseModel):
    practitioner_public_id: UUID
    location_public_id: UUID
    service_public_id: UUID | None = None
    local_date: date
    local_start: time
    local_end: time
    kind: str = Field(pattern="^(ADD|REMOVE)$")
    reason: str = Field(min_length=1, max_length=500)


class ClosureInput(BaseModel):
    location_public_id: UUID | None = None
    room_public_id: UUID | None = None
    closed_date: date
    reason: str = Field(min_length=1, max_length=500)


class BlockInput(BaseModel):
    practitioner_public_id: UUID | None = None
    room_public_id: UUID | None = None
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    reason: str = Field(min_length=1, max_length=500)


def _service(request: Request) -> SchedulingService:
    return request.app.state.scheduling_service


def _principal(request: Request, db: DbSession, authenticated: AuthenticatedSession, permission: str) -> Principal:
    return request.app.state.authorization_service.require(
        db,
        authenticated,
        permission,
        request_id=request.headers.get("X-Request-ID"),
    )


def slot_data(slot: ComputedSlot, *, with_room: bool = True) -> dict[str, object]:
    data = {
        "slot_id": slot.slot_id,
        "starts_at": slot.starts_at.isoformat(),
        "ends_at": slot.ends_at.isoformat(),
        "practitioner_public_id": str(slot.practitioner_public_id),
        "room_public_id": str(slot.room_public_id),
        "healthcare_service_public_id": str(slot.healthcare_service_public_id),
        "location_public_id": str(slot.location_public_id),
        "timezone": slot.timezone,
    }
    if not with_room:  # C04.1 F07: the Patient books a time; the server assigns the room (no room id disclosed)
        del data["room_public_id"]
    return data


@router.get("/availability")
def availability(
    request: Request,
    service_public_id: UUID,
    location_public_id: UUID,
    date_from: date,
    date_to: date,
    practitioner_public_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=100),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _principal(request, db, authenticated, "appointment.search")
    rows = _service(request).compute_slots(
        db,
        principal,
        service_public_id=service_public_id,
        location_public_id=location_public_id,
        date_from=date_from,
        date_to=date_to,
        practitioner_public_id=practitioner_public_id,
        timezone_name=request.app.state.settings.organization_timezone,
        limit=limit,
    )
    with_room = principal.active_role_code != "PATIENT"
    return {"items": [slot_data(row, with_room=with_room) for row in rows], "count": len(rows)}


@router.get("/availability/days")
def available_days(
    request: Request,
    service_public_id: UUID,
    location_public_id: UUID,
    date_from: date,
    date_to: date,
    practitioner_public_id: UUID | None = None,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    """C11 calendar: the days with at least one free slot, for the month view of the booking and of the Patient change.
    Same rules as /availability (permission, scope, horizon, occupied time); dates only, no times, practitioners or
    rooms; `date_to - date_from` below AVAILABLE_DAYS_MAX_RANGE (else 409 INVALID_STATE)."""
    principal = _principal(request, db, authenticated, "appointment.search")
    days = _service(request).available_days(
        db,
        principal,
        service_public_id=service_public_id,
        location_public_id=location_public_id,
        date_from=date_from,
        date_to=date_to,
        practitioner_public_id=practitioner_public_id,
        timezone_name=request.app.state.settings.organization_timezone,
    )
    return {"days": [str(day) for day in days]}


@router.get("/availability/locations")
def offering_locations(
    request: Request,
    service_public_id: UUID,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    """C04.1 F61: the active sites (of the caller's scope) that offer an ACTIVE service; 404 for an unknown or
    non-ACTIVE service. Names only: no rooms, practitioners or calendars."""
    principal = _principal(request, db, authenticated, "appointment.search")
    rows = _service(request).offering_locations(db, principal, service_public_id)
    return {"items": [{"public_id": str(row.public_id), "name": row.name} for row in rows]}


@router.get("/availability/first")
def first_available(
    request: Request,
    service_public_id: UUID,
    date_from: date,
    date_to: date,
    location_public_id: UUID | None = None,
    practitioner_public_id: UUID | None = None,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    """The earliest slot, a proposal only (booking re-checks it). C04.1 F61: without `location_public_id` the search runs
    across the offering sites, with `date_to - date_from` below FIRST_SEARCH_HORIZON_DAYS (else 409 INVALID_STATE)."""
    principal = _principal(request, db, authenticated, "appointment.search")
    row = _service(request).first_available(
        db,
        principal,
        service_public_id=service_public_id,
        location_public_id=location_public_id,
        date_from=date_from,
        date_to=date_to,
        practitioner_public_id=practitioner_public_id,
        timezone_name=request.app.state.settings.organization_timezone,
    )
    result: dict[str, object] = {"data": slot_data(row, with_room=principal.active_role_code != "PATIENT") if row else None}
    if location_public_id is None:
        result["search"] = {"date_from": str(date_from), "date_to": str(date_to),
                            "horizon_days": SchedulingService.FIRST_SEARCH_HORIZON_DAYS}
    return result


@router.post("/admin/availability-templates", status_code=201)
def create_template(payload: TemplateInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, "organization.manage")
    row = _service(request).create_template(db, principal, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("availability-template", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "status": row.status, "version": row.version}}


@router.post("/admin/availability-exceptions", status_code=201)
def create_exception(payload: ExceptionInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, "organization.manage")
    row = _service(request).create_exception(db, principal, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("availability-exception", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "status": row.status, "version": row.version}}


@router.post("/admin/closure-days", status_code=201)
def create_closure(payload: ClosureInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, "organization.manage")
    row = _service(request).create_closure(db, principal, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("closure-day", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "status": row.status, "version": row.version}}


@router.post("/admin/schedule-blocks", status_code=201)
def create_block(payload: BlockInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, "organization.manage")
    row = _service(request).create_block(db, principal, **payload.model_dump(), timezone_name=request.app.state.settings.organization_timezone, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("schedule-block", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "status": row.status, "version": row.version}}
