"""Scoped, metadata-only projections used by governance and administration UI."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.clinical.models import CareRelationship
from app.v2.clinical.care_relationships import relationship_scope
from app.v2.governance.kpis import credential_counts, structure_counts
from app.v2.governance.membership import Moment, not_ended, practitioner_scope, site_membership, site_of
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import Role
from app.v2.identity.service import AuthenticatedSession, STAFF_ROLE_CODES
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    PractitionerRole,
    PractitionerService,
    ProfessionalCredential,
    Room,
    Specialty,
    StaffMember,
)
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.scheduling.read import AvailabilityRulePage, AvailabilityRuleQuery, read_availability_rules
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.pagination import page_response
from app.v2.shared.scope_denial import OutOfScope, audited_denials
from pydantic import BaseModel, ConfigDict, Field


router = APIRouter(prefix="/api/v2", tags=["Governance V2"])


def _require(request: Request, db: DbSession, authenticated: AuthenticatedSession, permission: str) -> Principal:
    return request.app.state.authorization_service.require(
        db, authenticated, permission, request_id=request.headers.get("X-Request-ID")
    )


RuleKind = Literal["template", "exception", "closure", "block"]
DeactivationReason = Literal["SCHEDULE_CHANGED", "RESOURCE_UNAVAILABLE", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION"]


class RuleDeactivationInput(BaseModel):
    """C07 DEC-C07-05: closed reason (no free text) and the conflict count the operator saw in the preview."""
    model_config = ConfigDict(extra="forbid")
    reason_code: DeactivationReason
    expected_conflicts: int = Field(ge=0)


def _rule_body(response: Response, result) -> dict[str, object]:
    response.headers["ETag"] = strong_etag(f"availability-{result.kind}", result.public_id, result.version)
    response.headers["Cache-Control"] = "no-store"
    return {"data": {"kind": result.kind, "public_id": str(result.public_id), "status": result.status,
                     "version": result.version, "conflicts": result.conflicts}}


@router.get("/governance/availability-rules/{kind}/{public_id}/impact")
def availability_rule_impact(kind: RuleKind, public_id: UUID, request: Request, response: Response, db: DbSession = Depends(_db),
                             authenticated: AuthenticatedSession = Depends(authenticated_session)) -> dict[str, object]:
    """C07 DEC-C07-05: future appointments that would be left uncovered (counts only), with the ETag to confirm with."""
    principal = _require(request, db, authenticated, "organization.manage")
    result = request.app.state.scheduling_service.rule_impact(
        db, principal, kind=kind, public_id=public_id, timezone_name=request.app.state.settings.organization_timezone,
        request_id=request.headers.get("X-Request-ID"))
    return _rule_body(response, result)


@router.post("/governance/availability-rules/{kind}/{public_id}/deactivate")
def deactivate_availability_rule(kind: RuleKind, public_id: UUID, payload: RuleDeactivationInput, request: Request, response: Response,
                                 db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)) -> dict[str, object]:
    """C07 DEC-C07-05: deactivate after the preview; the count is re-checked under the scheduling locks. Nothing is cancelled."""
    principal = _require(request, db, authenticated, "organization.manage")
    result = request.app.state.scheduling_service.deactivate_rule(
        db, principal, kind=kind, public_id=public_id,
        expected_version=require_if_match(request.headers.get("If-Match"), f"availability-{kind}", public_id),
        expected_conflicts=payload.expected_conflicts, reason_code=payload.reason_code,
        timezone_name=request.app.state.settings.organization_timezone, request_id=request.headers.get("X-Request-ID"))
    return _rule_body(response, result)


def _paged(request: Request, db: DbSession, statement, mapper, page: int, page_size: int, order_by):
    total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
    rows = db.execute(statement.order_by(*order_by).offset((page - 1) * page_size).limit(page_size)).all()
    return page_response(request, [mapper(row) for row in rows], page=page, page_size=page_size, total=total)


@router.get("/governance/availability-rules", response_model=AvailabilityRulePage)
def availability_rule_projection(
    request: Request,
    response: Response,
    filters: Annotated[AvailabilityRuleQuery, Query()],
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _require(request, db, authenticated, "organization.manage")
    response.headers["Cache-Control"] = "no-store"
    return read_availability_rules(db, principal, request, filters, request.app.state.settings.organization_timezone)


@router.get("/governance/organization")
def organization_projection(request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "organization.read")
    row = db.get(Organization, principal.organization_id) if principal.organization_id else None
    return {"data": None if row is None else {"public_id": str(row.public_id), "code": row.code, "name": row.name, "status": row.status, "version": row.version}}


@router.get("/governance/locations")
def locations_projection(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "organization.read")
    statement = select(Location).where(Location.organization_id == principal.organization_id)
    if principal.location_id is not None:
        statement = statement.where(Location.id == principal.location_id)
    return _paged(request, db, statement, lambda result: {"public_id": str(result[0].public_id), "code": result[0].code, "name": result[0].name, "address": result[0].address, "status": result[0].status, "version": result[0].version}, page, page_size, (Location.code, Location.public_id))


@router.get("/governance/rooms")
def rooms_projection(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "organization.read")
    statement = select(Room, Location).join(Location, Location.id == Room.location_id).where(Location.organization_id == principal.organization_id)
    if principal.location_id is not None:
        statement = statement.where(Location.id == principal.location_id)
    return _paged(request, db, statement, lambda result: {"public_id": str(result[0].public_id), "code": result[0].code, "name": result[0].name, "room_type": result[0].room_type, "capacity": result[0].capacity, "status": result[0].status, "location_name": result[1].name, "version": result[0].version}, page, page_size, (Location.name, Room.code, Room.public_id))


@router.get("/governance/services")
def services_projection(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), q: str | None = Query(None, max_length=160), specialty: str | None = Query(None, max_length=160), status: str | None = Query(None, pattern="^(ACTIVE|INACTIVE)$"), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "catalog.manage")
    statement = select(HealthcareService, Specialty).join(Specialty, Specialty.id == HealthcareService.specialty_id).where(HealthcareService.organization_id == principal.organization_id)
    if q and q.strip():
        statement = statement.where(HealthcareService.name.ilike(f"%{q.strip()}%"))
    if specialty:
        statement = statement.where(Specialty.name == specialty)
    if status:
        statement = statement.where(HealthcareService.status == status)
    return _paged(request, db, statement, lambda result: {"public_id": str(result[0].public_id), "code": result[0].code, "name": result[0].name, "specialty": result[1].name, "duration_minutes": result[0].duration_minutes, "price_amount": str(result[0].price_amount) if result[0].price_amount is not None else None, "price_currency": result[0].price_currency, "status": result[0].status, "version": result[0].version}, page, page_size, (HealthcareService.code, HealthcareService.public_id))


def _practitioner_data(db: DbSession, practitioner: Practitioner, staff: StaffMember, *, roles_where=None, services_where=None) -> dict[str, object]:
    roles_where = roles_where or (PractitionerRole.practitioner_id == practitioner.id,)
    services_where = services_where or (PractitionerService.practitioner_id == practitioner.id,)
    credentials = db.scalars(select(ProfessionalCredential).where(ProfessionalCredential.practitioner_id == practitioner.id).order_by(ProfessionalCredential.valid_until.desc())).all()
    roles = db.execute(select(PractitionerRole, Specialty, Location).outerjoin(Specialty, Specialty.id == PractitionerRole.specialty_id).outerjoin(Location, Location.id == PractitionerRole.location_id).where(*roles_where).order_by(PractitionerRole.created_at.desc())).all()
    services = db.execute(select(PractitionerService, HealthcareService, Location).join(HealthcareService, HealthcareService.id == PractitionerService.healthcare_service_id).outerjoin(Location, Location.id == PractitionerService.location_id).where(*services_where).order_by(HealthcareService.name)).all()
    return {
        "public_id": str(practitioner.public_id), "staff_public_id": str(staff.public_id),
        "display_name": f"{staff.first_name} {staff.last_name}", "employee_code": staff.employee_code,
        "status": practitioner.status, "staff_status": staff.status,
        "registration_scheme": practitioner.registration_scheme, "registration_number": practitioner.registration_number,
        "credentials": [{"issuer": item.issuer, "credential_number": item.credential_number, "valid_from": item.valid_from.isoformat(), "valid_until": item.valid_until.isoformat(), "status": item.status, "verified": item.verified_at is not None} for item in credentials],
        "roles": [{"code": role.code, "specialty": specialty.name if specialty else None, "location": location.name if location else None, "status": role.status, "valid_from": role.valid_from.isoformat() if role.valid_from else None, "valid_until": role.valid_until.isoformat() if role.valid_until else None} for role, specialty, location in roles],
        "services": [{"name": service.name, "location": location.name if location else None, "status": assignment.status, "valid_from": assignment.valid_from.isoformat() if assignment.valid_from else None, "valid_until": assignment.valid_until.isoformat() if assignment.valid_until else None} for assignment, service, location in services],
    }


def _moment(request: Request) -> Moment:
    return Moment.at(request.app.state.clock.now(), request.app.state.settings.organization_timezone)


def _site_practitioner_data(db: DbSession, principal: Principal, practitioner: Practitioner, staff: StaffMember, moment: Moment) -> dict[str, object]:
    """R01-E: the minimum a site-bound Health Manager (and, since C09.1 Q02, a site Auditor) needs. No registration, credential number, issuer or staff identifier; only
    live roles and services of the site or without a site; another site is never named."""
    def pertinent(model):
        return (model.practitioner_id == practitioner.id, not_ended(model, moment.now),
                or_(model.location_id == principal.location_id, model.location_id.is_(None)))

    full = _practitioner_data(db, practitioner, staff, roles_where=pertinent(PractitionerRole), services_where=pertinent(PractitionerService))
    return {
        **{key: full[key] for key in ("public_id", "display_name", "employee_code", "status", "staff_status", "roles", "services")},
        "credentials": [{key: item[key] for key in ("status", "verified", "valid_until")} for item in full["credentials"]],
        **site_membership(db, principal, practitioner.id, moment),
    }


@router.get("/governance/practitioners")
def practitioners_projection(request: Request, archived: bool = Query(False), page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """Practitioners of the organization, or (R01-E, F24) those with a live link to the site of a site-bound Health Manager or
    (C09.1 Q02) of a site Auditor, with the minimal site projection. Archived professionals are left out; `archived=true` lists only them, in the same perimeter."""
    principal = _require(request, db, authenticated, "staff.read")
    moment = _moment(request)
    statement = select(Practitioner, StaffMember).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(*practitioner_scope(principal, moment, archived=archived))

    def projection(result):
        if site_of(principal) is not None:
            return _site_practitioner_data(db, principal, result[0], result[1], moment)
        return _practitioner_data(db, result[0], result[1])

    return _paged(request, db, statement, projection, page, page_size, (StaffMember.last_name, StaffMember.first_name, Practitioner.public_id))


@router.get("/governance/privacy-notices")
def privacy_notices_projection(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "privacy.notice.manage")
    statement = select(PrivacyNoticeVersion).where(PrivacyNoticeVersion.organization_id == principal.organization_id)
    return _paged(request, db, statement, lambda result: {"public_id": str(result[0].public_id), "version_code": result[0].version_code, "title": result[0].title, "body": result[0].body, "status": result[0].status, "published_at": result[0].published_at.isoformat() if result[0].published_at else None, "retired_at": result[0].retired_at.isoformat() if result[0].retired_at else None, "version": result[0].version}, page, page_size, (PrivacyNoticeVersion.created_at.desc(), PrivacyNoticeVersion.public_id))


@router.get("/governance/care-relationships")
def care_relationships_projection(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "care_relationship.manage")
    statement = select(CareRelationship, Patient, Practitioner, StaffMember, Location).outerjoin(Location, Location.id == CareRelationship.location_id).join(Patient, Patient.id == CareRelationship.patient_id).join(Practitioner, Practitioner.id == CareRelationship.practitioner_id).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(relationship_scope(principal.organization_id, principal.location_id))
    return _paged(request, db, statement, lambda result: {"public_id": str(result[0].public_id), "patient": {"public_id": str(result[1].public_id), "display_name": f"{result[1].first_name} {result[1].last_name}", "date_of_birth": result[1].date_of_birth.isoformat()}, "practitioner": {"public_id": str(result[2].public_id), "display_name": f"{result[3].first_name} {result[3].last_name}"}, "scope": result[0].scope, "scope_level": result[0].scope_level, "location_public_id": str(result[4].public_id) if result[4] else None, "source": result[0].source, "status": result[0].status, "valid_from": result[0].valid_from.isoformat(), "valid_until": result[0].valid_until.isoformat() if result[0].valid_until else None, "version": result[0].version}, page, page_size, (CareRelationship.created_at.desc(), CareRelationship.public_id))


def _narrowing_site(request: Request, db: DbSession, principal: Principal, location_public_id: UUID | None, permission_code: str) -> int | None:
    """C07 DEC-C07-10: optional site filter that can only narrow the principal's perimeter.

    A site of another organization, an unknown site, or (for a site-bound principal) any site other than its own is
    404, so the filter never widens the scope nor reveals which sites exist elsewhere. C09: the refusal is audited.
    """
    if location_public_id is None:
        return None
    location_id = db.scalar(select(Location.id).where(Location.public_id == location_public_id,
                                                      Location.organization_id == principal.organization_id))
    if location_id is None or principal.organization_id is None or (
            principal.location_id is not None and location_id != principal.location_id):
        with audited_denials(request.app.state.identity_service.audit, db, principal, permission_code=permission_code, target_type="Location",
                             target_public_id=location_public_id, request_id=request.headers.get("X-Request-ID")):
            raise OutOfScope()
    return location_id


@router.get("/governance/appointment-counts")
def appointment_counts(request: Request, local_date: date = Query(...), location_public_id: UUID | None = Query(default=None),
                       db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C07 DEC-C07-17: per-status totals for one local day (counts only), same scope as GET /appointments."""
    principal = _require(request, db, authenticated, "appointment.manage")
    counts = request.app.state.appointment_service.status_counts(
        db, principal, local_date=local_date, timezone_name=request.app.state.settings.organization_timezone,
        location_id=_narrowing_site(request, db, principal, location_public_id, "appointment.manage"))
    return {"data": {"local_date": local_date.isoformat(), "counts": counts, "total": sum(counts.values())}}


LONGITUDINAL_EXPIRY_HORIZON_DAYS = 30  # INT-04: administrative horizon, no automatic authorization consequence


@router.get("/governance/care-relationship-counts")
def care_relationship_counts(request: Request, location_public_id: UUID | None = Query(default=None), db: DbSession = Depends(_db),
                             authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C07 DEC-C07-17: ACTIVE LONGITUDINAL relationships ending within the horizon (server clock), relationship site scope."""
    principal = _require(request, db, authenticated, "care_relationship.manage")
    site = _narrowing_site(request, db, principal, location_public_id, "care_relationship.manage")
    now = request.app.state.clock.now()
    total = db.scalar(select(func.count()).select_from(CareRelationship).where(
        relationship_scope(principal.organization_id, site if site is not None else principal.location_id),
        CareRelationship.scope == "LONGITUDINAL", CareRelationship.status == "ACTIVE",
        # C07 final closure EXT-C07-08: only relationships already in force (start inclusive); a relationship that has not
        # started yet is not "expiring". Indicator only: authorizations are unchanged.
        CareRelationship.valid_from <= now,
        CareRelationship.valid_until > now,
        CareRelationship.valid_until <= now + timedelta(days=LONGITUDINAL_EXPIRY_HORIZON_DAYS))) or 0
    return {"data": {"horizon_days": LONGITUDINAL_EXPIRY_HORIZON_DAYS, "longitudinal_expiring": int(total)}}


@router.get("/governance/credential-counts")
def credential_counts_projection(request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C07 final closure EXT-C07-05: the overview's five credential categories as counts (permission and scope of GET
    /governance/practitioners); no names, codes, registration or credential numbers."""
    principal = _require(request, db, authenticated, "staff.read")
    return {"data": credential_counts(db, principal, _moment(request))}


@router.get("/governance/structure-counts")
def structure_counts_projection(request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C07 final closure EXT-C07-05: totals of the structure indicator, one key per list the principal may already read
    (organization.read: locations and rooms; catalog.manage: services; staff.read: practitioners), same scope as the lists."""
    principal = _require(request, db, authenticated, "organization.read")
    return {"data": structure_counts(db, principal, _moment(request))}


@router.get("/admin/provisioning-options")
def provisioning_options(request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _require(request, db, authenticated, "identity.user.manage")
    organization_query = select(Organization).where(Organization.status == "ACTIVE")
    if principal.organization_id is not None:
        organization_query = organization_query.where(Organization.id == principal.organization_id)
    organizations = db.scalars(organization_query.order_by(Organization.name, Organization.code)).all()
    organization_ids = {row.id: str(row.public_id) for row in organizations}
    location_query = select(Location).where(Location.organization_id.in_(organization_ids), Location.status == "ACTIVE")
    if principal.location_id is not None:
        location_query = location_query.where(Location.id == principal.location_id)
    locations = db.scalars(location_query.order_by(Location.name, Location.code, Location.public_id)).all()
    roles = db.scalars(select(Role).where(Role.code.in_(STAFF_ROLE_CODES), Role.active.is_(True)).order_by(Role.display_name)).all()
    return {"data": {
        "organizations": [{"public_id": str(row.public_id), "name": row.name, "code": row.code} for row in organizations],
        "locations": [{"public_id": str(row.public_id), "organization_public_id": organization_ids[row.organization_id],
                       "name": row.name, "code": row.code} for row in locations],
        "roles": [{"code": row.code, "display_name": row.display_name} for row in roles],
    }}
