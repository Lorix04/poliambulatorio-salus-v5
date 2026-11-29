"""Phase 6 appointment booking and state-transition HTTP contracts."""

from __future__ import annotations

import json
from datetime import date, timedelta
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.appointments.service import AppointmentService
from app.v2.authorization.service import Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import ForbiddenError, InvalidStateError
from app.v2.identity.service import AuthenticatedSession
from app.v2.organization.models import HealthcareService, Location, Patient, Practitioner, Room
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.pagination import page_response


router = APIRouter(prefix="/api/v2/appointments", tags=["Appointment V2"])


class BookingInput(BaseModel):
    patient_public_id: UUID | None = None
    service_public_id: UUID
    location_public_id: UUID
    starts_at: AwareDatetime
    practitioner_public_id: UUID | None = None
    slot_id: str | None = Field(default=None, min_length=64, max_length=64)


class RescheduleInput(BaseModel):
    starts_at: AwareDatetime
    practitioner_public_id: UUID | None = None
    slot_id: str | None = Field(default=None, min_length=64, max_length=64)
    reason_code: str = Field(min_length=1, max_length=64)


class ReasonInput(BaseModel):
    reason_code: str = Field(min_length=1, max_length=64)


def _service(request: Request) -> AppointmentService:
    return request.app.state.appointment_service


def _principal(request: Request, db: DbSession, authenticated: AuthenticatedSession, permissions: frozenset[str]) -> Principal:
    return request.app.state.authorization_service.require_any(
        db,
        authenticated,
        permissions,
        request_id=request.headers.get("X-Request-ID"),
    )


def _clinical_access_invalidated(db: DbSession, appointment_ids: list[int]) -> set[int]:
    """Appointments whose clinical access (Encounter) was entered in error (ADR-037): derived, no new status."""
    from app.v2.clinical.models import Encounter  # local import: clinical depends on appointments

    if not appointment_ids:
        return set()
    return set(db.scalars(select(Encounter.appointment_id).where(Encounter.appointment_id.in_(appointment_ids), Encounter.status == "ENTERED_IN_ERROR")))


def _summary(row: Appointment) -> dict[str, object]:
    return {
        "public_id": str(row.public_id),
        "status": row.status,
        "starts_at": row.starts_at.isoformat(),
        "ends_at": row.ends_at.isoformat(),
        "service_code": row.service_code_snapshot,
        "service_name": row.service_name_snapshot,
        "price_amount": str(row.price_amount_snapshot) if row.price_amount_snapshot is not None else None,
        "price_currency": row.price_currency_snapshot,
        "version": row.version,
    }


def _detail(db: DbSession, row: Appointment, principal: Principal, service: AppointmentService) -> dict[str, object]:
    result = _summary(row)
    result.update(
        {
            "clinical_access_invalidated": row.status == "CHECKED_IN" and row.id in _clinical_access_invalidated(db, [row.id]),
            "patient_public_id": str(db.get(Patient, row.patient_id).public_id),
            "practitioner_public_id": str(db.get(Practitioner, row.practitioner_id).public_id),
            "service_public_id": str(db.get(HealthcareService, row.healthcare_service_id).public_id),
            "location_public_id": str(db.get(Location, row.location_id).public_id),
            "duration_minutes": row.duration_minutes,
            "buffer_before_minutes": row.buffer_before_minutes,
            "buffer_after_minutes": row.buffer_after_minutes,
            "late": service.late_status(db, row),
        }
    )
    if principal.active_role_code != "PATIENT":
        result["room_public_id"] = str(db.get(Room, row.room_id).public_id)
    return result


@router.post("", status_code=201)
def create_appointment(
    payload: BookingInput,
    request: Request,
    response: Response,
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=1, max_length=128),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.create"}))
    canonical = json.dumps(payload.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    fingerprint = sha256(f"POST\n/api/v2/appointments\n{principal.user_id}\n{canonical}".encode()).digest()
    result = _service(request).create(
        db,
        principal,
        **payload.model_dump(),
        idempotency_key=idempotency_key,
        request_fingerprint=fingerprint,
        timezone_name=request.app.state.settings.organization_timezone,
        request_id=request.headers.get("X-Request-ID"),
    )
    response.headers["ETag"] = strong_etag("appointment", result.appointment.public_id, result.appointment.version)
    if result.replayed:
        response.headers["Idempotency-Replayed"] = "true"
    return {"data": _detail(db, result.appointment, principal, _service(request))}


@router.get("")
def list_appointments(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    local_date: date | None = None,
    status: str | None = Query(default=None, pattern="^(BOOKED|CHECKED_IN|FULFILLED|CANCELLED|NO_SHOW)$"),
    patient_public_id: UUID | None = None,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.manage", "appointment.create"}))
    rows, total = _service(request).list(
        db,
        principal,
        page=page,
        page_size=page_size,
        local_date=local_date,
        status=status,
        patient_public_id=patient_public_id,
        timezone_name=request.app.state.settings.organization_timezone,
    )
    invalidated = _clinical_access_invalidated(db, [row.id for row in rows if row.status == "CHECKED_IN"])
    return page_response(
        request,
        [{**_summary(row), "clinical_access_invalidated": row.id in invalidated} for row in rows],
        page=page,
        page_size=page_size,
        total=total,
    )



@router.get("/agenda")
def reception_agenda_projection(
    request: Request,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    local_date: date = Query(...),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    """Reception-only, tenant/site-scoped, paginated minimal agenda view.

    The list service enforces the same organization and assigned-location predicates
    as the existing appointment endpoint; no patient/appointment per-row round trips.
    """
    principal = _principal(request, db, authenticated, frozenset({"appointment.manage"}))
    if principal.active_role_code != "RECEPTION":
        raise ForbiddenError()
    rows, total = _service(request).list(
        db, principal, page=page, page_size=page_size, local_date=local_date,
        timezone_name=request.app.state.settings.organization_timezone,
    )
    if not rows:
        return page_response(request, [], page=page, page_size=page_size, total=total)
    ids = [row.id for row in rows]
    projection = db.execute(
        select(
            Appointment.id, Patient.first_name, Patient.last_name,
            Patient.date_of_birth, Practitioner.public_id, HealthcareService.public_id,
            Location.public_id, Room.public_id, Room.name,
        )
        .join(Patient, Patient.id == Appointment.patient_id)
        .join(Practitioner, Practitioner.id == Appointment.practitioner_id)
        .join(HealthcareService, HealthcareService.id == Appointment.healthcare_service_id)
        .join(Location, Location.id == Appointment.location_id)
        .join(Room, Room.id == Appointment.room_id)
        .where(
            Appointment.id.in_(ids),
            Appointment.organization_id == principal.organization_id,
            Patient.organization_id == principal.organization_id,
            HealthcareService.organization_id == principal.organization_id,
            Location.organization_id == principal.organization_id,
            Room.location_id == Location.id,
        )
    ).all()
    by_id = {result[0]: result for result in projection}
    # At most one extra query, regardless of the number of appointments.
    checked_ids = [row.id for row in rows if row.status in {"CHECKED_IN", "FULFILLED"}]
    checkins = dict(db.execute(
        select(AppointmentHistory.appointment_id, AppointmentHistory.occurred_at)
        .where(AppointmentHistory.appointment_id.in_(checked_ids), AppointmentHistory.event_code == "CHECKED_IN")
    ).all()) if checked_ids else {}
    invalidated = _clinical_access_invalidated(db, [row.id for row in rows if row.status == "CHECKED_IN"])
    data = []
    for row in rows:
        related = by_id.get(row.id)
        if related is None:
            # No partially projected patient names when references are inconsistent.
            raise InvalidStateError()
        item = _summary(row)
        item.update({
            "practitioner_public_id": str(related[4]),
            "service_public_id": str(related[5]),
            "location_public_id": str(related[6]),
            "room_name": related[8],
            "patient": {
                "first_name": related[1], "last_name": related[2],
                "date_of_birth": related[3].isoformat(),
            },
            "late": (checkins[row.id] > row.starts_at + timedelta(minutes=10)) if row.id in checkins else None,
            "clinical_access_invalidated": row.id in invalidated,
        })
        data.append(item)
    return page_response(request, data, page=page, page_size=page_size, total=total)


@router.get("/{appointment_public_id}")
def get_appointment(appointment_public_id: UUID, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.manage", "appointment.create"}))
    row = _service(request).read(db, principal, appointment_public_id)
    response.headers["ETag"] = strong_etag("appointment", row.public_id, row.version)
    return {"data": _detail(db, row, principal, _service(request))}


@router.post("/{appointment_public_id}/reschedule")
def reschedule_appointment(appointment_public_id: UUID, payload: RescheduleInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.manage", "appointment.create"}))
    row = _service(request).reschedule(db, principal, appointment_public_id=appointment_public_id, expected_version=require_if_match(request.headers.get("If-Match"), "appointment", appointment_public_id), **payload.model_dump(), timezone_name=request.app.state.settings.organization_timezone, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("appointment", row.public_id, row.version)
    return {"data": _detail(db, row, principal, _service(request))}


@router.post("/{appointment_public_id}/cancel")
def cancel_appointment(appointment_public_id: UUID, payload: ReasonInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.manage", "appointment.create"}))
    row = _service(request).cancel(db, principal, appointment_public_id=appointment_public_id, expected_version=require_if_match(request.headers.get("If-Match"), "appointment", appointment_public_id), reason_code=payload.reason_code, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("appointment", row.public_id, row.version)
    return {"data": _detail(db, row, principal, _service(request))}


@router.post("/{appointment_public_id}/no-show")
def mark_no_show(appointment_public_id: UUID, payload: ReasonInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _principal(request, db, authenticated, frozenset({"appointment.check_in"}))
    row = _service(request).mark_no_show(db, principal, appointment_public_id=appointment_public_id, expected_version=require_if_match(request.headers.get("If-Match"), "appointment", appointment_public_id), reason_code=payload.reason_code, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("appointment", row.public_id, row.version)
    return {"data": _detail(db, row, principal, _service(request))}
