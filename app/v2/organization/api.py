"""Scoped Phase 4 master-data and staff administration API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import AuthorizationService, Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import ForbiddenError
from app.v2.identity.service import AuthenticatedSession
from app.v2.organization.models import Patient
from app.v2.organization.service import OrganizationService
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.pagination import PageParams, page_response
from app.v2.shared.scope_denial import deny_outside_perimeter


router = APIRouter(prefix="/api/v2", tags=["Organization V2"])


class OrganizationInput(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)


class LocationInput(BaseModel):
    organization_public_id: UUID
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    address: str | None = Field(default=None, max_length=320)


class RoomInput(BaseModel):
    location_public_id: UUID
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    room_type: str = Field(min_length=1, max_length=64)
    capacity: int = Field(ge=1, le=1000)


class SpecialtyInput(BaseModel):
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    description: str | None = None


class ServiceInput(BaseModel):
    organization_public_id: UUID
    specialty_public_id: UUID
    code: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=160)
    duration_minutes: int = Field(ge=1, le=1440)
    buffer_before_minutes: int = Field(default=0, ge=0, le=1440)
    buffer_after_minutes: int = Field(default=0, ge=0, le=1440)
    required_room_type: str | None = Field(default=None, max_length=64)
    price_amount: Decimal | None = Field(default=None, ge=0, max_digits=10, decimal_places=2)


class PatientInput(BaseModel):
    organization_public_id: UUID | None = None
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    date_of_birth: date
    fiscal_code: str | None = Field(default=None, max_length=32)
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=320)


class PatientUpdate(BaseModel):
    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=320)


# C07 DEC-C07-02: roles a Health Manager (staff.manage without identity.user.manage) may invite.
HEALTH_MANAGER_INVITABLE_ROLES = frozenset({"RECEPTION", "DOCTOR", "NURSE"})


class StaffAccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    organization_public_id: UUID
    location_public_id: UUID | None = None
    email: str = Field(min_length=3, max_length=320)
    role_code: str = Field(min_length=1, max_length=64)
    employee_code: str | None = Field(default=None, min_length=1, max_length=64)
    first_name: str | None = Field(default=None, min_length=1, max_length=100)
    last_name: str | None = Field(default=None, min_length=1, max_length=100)


class StaffInput(BaseModel):
    organization_public_id: UUID
    user_public_id: UUID | None = None
    role_code: str | None = None
    employee_code: str = Field(min_length=1, max_length=64)
    first_name: str = Field(min_length=1, max_length=100)
    last_name: str = Field(min_length=1, max_length=100)
    email: str = Field(min_length=3, max_length=320)
    location_public_id: UUID | None = None


class PractitionerInput(BaseModel):
    staff_public_id: UUID
    registration_scheme: str = Field(min_length=1, max_length=64)
    registration_number: str = Field(min_length=1, max_length=128)


class PractitionerRoleInput(BaseModel):
    practitioner_public_id: UUID
    code: str = Field(min_length=1, max_length=64)
    specialty_public_id: UUID | None = None
    location_public_id: UUID | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class CredentialInput(BaseModel):
    practitioner_public_id: UUID
    issuer: str = Field(min_length=1, max_length=160)
    credential_number: str = Field(min_length=1, max_length=128)
    valid_from: date
    valid_until: date
    verified: bool = False


class PractitionerServiceInput(BaseModel):
    practitioner_public_id: UUID
    service_public_id: UUID
    location_public_id: UUID | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class ServiceStatusInput(BaseModel):
    status: str


class ClinicalCodeInput(BaseModel):
    organization_public_id: UUID
    category: str = Field(min_length=1, max_length=64)
    system: str = Field(min_length=1, max_length=160)
    code: str = Field(min_length=1, max_length=128)
    version_label: str = Field(min_length=1, max_length=64)
    display: str = Field(min_length=1, max_length=320)


def _authz(request: Request) -> AuthorizationService:
    return request.app.state.authorization_service


def _service(request: Request) -> OrganizationService:
    return request.app.state.organization_service


def _request_id(request: Request) -> str | None:
    return request.headers.get("X-Request-ID")


def _require(
    request: Request,
    db: DbSession,
    authenticated: AuthenticatedSession,
    permission: str,
) -> Principal:
    return _authz(request).require(
        db, authenticated, permission, request_id=_request_id(request)
    )


def _patient_data(row: Patient) -> dict[str, object]:
    return {
        "public_id": str(row.public_id),
        "first_name": row.first_name,
        "last_name": row.last_name,
        "date_of_birth": row.date_of_birth.isoformat(),
        "fiscal_code": row.normalized_fiscal_code,
        "email": row.email,
        "phone": row.phone,
        "address": row.address,
        "status": row.status,
        "version": row.version,
    }


def _list(
    request: Request,
    items: list[dict[str, object]],
    page: int,
    page_size: int,
    total: int,
) -> dict[str, object]:
    return page_response(
        request, items, page=page, page_size=page_size, total=total
    )


@router.get("/organizations")
def list_organizations(
    request: Request,
    pagination: PageParams = Depends(),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _require(request, db, authenticated, "organization.read")
    rows, total = _service(request).list_organizations(db, principal, pagination.page, pagination.page_size)
    return _list(request, [{"public_id": str(row.public_id), "code": row.code, "name": row.name, "status": row.status} for row in rows], pagination.page, pagination.page_size, total)


@router.post("/admin/organizations", status_code=201)
def create_organization(
    payload: OrganizationInput,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    principal = _require(request, db, authenticated, "organization.manage")
    row = _service(request).create_organization(
        db, principal, code=payload.code, name=payload.name, request_id=_request_id(request)
    )
    return {"data": {"public_id": str(row.public_id), "code": row.code, "name": row.name}}


@router.post("/admin/locations", status_code=201)
def create_location(payload: LocationInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "organization.manage")
    row = _service(request).create_location(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "code": row.code, "name": row.name}}


@router.post("/admin/rooms", status_code=201)
def create_room(payload: RoomInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "organization.manage")
    row = _service(request).create_room(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "code": row.code, "capacity": row.capacity}}


@router.post("/admin/specialties", status_code=201)
def create_specialty(payload: SpecialtyInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.manage")
    if principal.organization_id is None:
        raise ForbiddenError()
    row = _service(request).create_specialty(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "code": row.code, "name": row.name}}


@router.post("/admin/services", status_code=201)
def create_service(payload: ServiceInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.manage")
    row = _service(request).create_service(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "code": row.code, "status": row.status}}


@router.get("/locations")
def list_locations(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_locations(db, principal, pagination.page, pagination.page_size)
    return _list(request, [{"public_id": str(row.public_id), "code": row.code, "name": row.name} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/rooms")
def list_rooms(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_rooms(db, principal, pagination.page, pagination.page_size)
    return _list(request, [{"public_id": str(row.public_id), "code": row.code, "name": row.name, "room_type": row.room_type, "capacity": row.capacity} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/specialties")
def list_specialties(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_specialties(db, pagination.page, pagination.page_size)
    return _list(request, [{"public_id": str(row.public_id), "code": row.code, "name": row.name} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/clinical-codes")
def list_clinical_codes(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_clinical_codes(db, principal, pagination.page, pagination.page_size)
    units = OrganizationService.definition_units(db, principal, rows)  # C11-QA Q-19
    return _list(request, [{"public_id": str(row.public_id), "category": row.category, "system": row.system, "code": row.code, "version_label": row.version_label, "display": row.display, "unit_codes": units.get(row.id, [])} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/staff")
def list_staff(request: Request, archived: bool = Query(False), pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.read")
    rows, total = _service(request).list_staff(db, principal, pagination.page, pagination.page_size, archived=archived)
    return _list(request, [{"public_id": str(row.public_id), "employee_code": row.employee_code, "first_name": row.first_name, "last_name": row.last_name, "status": row.status} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/services")
def list_services(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_services(db, principal, pagination.page, pagination.page_size)
    return _list(request, [{"public_id": str(row.public_id), "code": row.code, "name": row.name, "duration_minutes": row.duration_minutes, "price_amount": str(row.price_amount) if row.price_amount is not None else None, "price_currency": row.price_currency, "version": row.version} for row in rows], pagination.page, pagination.page_size, total)


@router.get("/services/{service_public_id}")
def get_service(service_public_id: UUID, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    row = _service(request).read_service(db, principal, service_public_id)
    response.headers["ETag"] = strong_etag("service", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "code": row.code, "name": row.name, "duration_minutes": row.duration_minutes, "price_amount": str(row.price_amount) if row.price_amount is not None else None, "price_currency": row.price_currency, "status": row.status, "version": row.version}}


@router.get("/practitioners")
def list_practitioners(request: Request, pagination: PageParams = Depends(), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.read")
    rows, total = _service(request).list_practitioners(
        db,
        principal,
        organization_timezone=request.app.state.settings.organization_timezone,
        page=pagination.page,
        page_size=pagination.page_size,
    )
    return _list(request, [{"public_id": str(practitioner.public_id), "first_name": staff.first_name, "last_name": staff.last_name, "registration_scheme": practitioner.registration_scheme} for practitioner, staff in rows], pagination.page, pagination.page_size, total)


@router.get("/patients")
def list_patients(
    request: Request,
    pagination: PageParams = Depends(),
    q: str | None = Query(default=None, max_length=160),
    status: Literal["ACTIVE", "DECEASED"] | None = None,
    sort: Literal["name", "dob"] = "name",
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _require(request, db, authenticated, "patient.read.demographics")
    rows, total = _service(request).list_patients(
        db, principal, pagination.page, pagination.page_size, q, status=status, sort=sort,
    )
    return _list(request, [_patient_data(row) for row in rows], pagination.page, pagination.page_size, total)


@router.get("/patients/{patient_public_id}")
def get_patient(patient_public_id: UUID, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "patient.read.demographics")
    row = _service(request).read_patient(
        db,
        principal,
        patient_public_id=patient_public_id,
        request_id=_request_id(request),
    )
    response.headers["ETag"] = strong_etag("patient", row.public_id, row.version)
    data = _patient_data(row)
    if "patient.portal.invite" in principal.permissions:
        # C03-F22: portal state only for the role that manages invitations; detail view only (no list N+1).
        data["portal_access"] = request.app.state.patient_service.portal_access(db, row.id)
    return {"data": data}


@router.post("/patients", status_code=201)
def create_patient(payload: PatientInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "patient.create")
    row = _service(request).create_patient(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": _patient_data(row)}


@router.patch("/patients/{patient_public_id}")
def update_patient(patient_public_id: UUID, payload: PatientUpdate, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "patient.update")
    row = _service(request).update_patient(db, principal, patient_public_id=patient_public_id, **payload.model_dump(exclude_unset=True), expected_version=require_if_match(request.headers.get("If-Match"), "patient", patient_public_id), request_id=_request_id(request))
    response.headers["ETag"] = strong_etag("patient", row.public_id, row.version)
    return {"data": _patient_data(row)}


@router.post("/admin/staff-accounts", status_code=201)
def provision_staff_account(payload: StaffAccountInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _authz(request).require_any(
        db,
        authenticated,
        frozenset({"identity.user.manage", "staff.manage"}),
        request_id=_request_id(request),
    )
    if not principal.has("identity.user.manage") and payload.role_code not in HEALTH_MANAGER_INVITABLE_ROLES:
        # C07 DEC-C07-02: HEALTH_MANAGER and AUDITOR invitations stay on the SysAdmin path (identity.user.manage).
        deny_outside_perimeter(request.app.state.organization_service.audit, db, principal, permission_code="identity.user.manage",
                               target_type="User", target_public_id=None, request_id=_request_id(request))
    organization_id, location_id = _service(request).resolve_account_scope(
        db,
        principal,
        organization_public_id=payload.organization_public_id,
        location_public_id=payload.location_public_id,
        request_id=_request_id(request),
    )
    result = request.app.state.identity_service.provision_staff_user(
        db, email=payload.email, role_code=payload.role_code,
        organization_id=organization_id, location_id=location_id,
        employee_code=payload.employee_code, first_name=payload.first_name,
        last_name=payload.last_name, actor=authenticated, request_id=_request_id(request),
    )
    return {"data": {"public_id": str(result.user.public_id), "status": result.user.status, "delivery_succeeded": result.delivered, "reissued": result.reissued}}


@router.post("/admin/staff", status_code=201)
def create_staff(payload: StaffInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.manage")
    row = _service(request).create_staff(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "employee_code": row.employee_code}}


@router.post("/admin/practitioners", status_code=201)
def create_practitioner(payload: PractitionerInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.manage")
    row = _service(request).create_practitioner(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "status": row.status}}


@router.post("/admin/practitioner-roles", status_code=201)
def create_practitioner_role(payload: PractitionerRoleInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.manage")
    row = _service(request).create_practitioner_role(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "status": row.status}}


@router.post("/admin/credentials", status_code=201)
def create_credential(payload: CredentialInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.manage")
    row = _service(request).create_credential(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "status": row.status}}


@router.post("/admin/practitioner-services", status_code=201)
def create_practitioner_service(payload: PractitionerServiceInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "staff.manage")
    row = _service(request).create_practitioner_service(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "status": row.status}}


@router.patch("/admin/services/{service_public_id}/status")
def change_service_status(service_public_id: UUID, payload: ServiceStatusInput, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.manage")
    row = _service(request).change_service_status(db, principal, service_public_id=service_public_id, status=payload.status, expected_version=require_if_match(request.headers.get("If-Match"), "service", service_public_id), request_id=_request_id(request))
    response.headers["ETag"] = strong_etag("service", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "status": row.status, "version": row.version}}


@router.post("/admin/clinical-codes", status_code=201)
def create_clinical_code(payload: ClinicalCodeInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    principal = _require(request, db, authenticated, "catalog.manage")
    row = _service(request).create_clinical_code(db, principal, **payload.model_dump(), request_id=_request_id(request))
    return {"data": {"public_id": str(row.public_id), "system": row.system, "code": row.code, "version_label": row.version_label}}
