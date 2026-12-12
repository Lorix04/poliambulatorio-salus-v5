"""Deterministic CareRelationship lifecycle and effective-scope policy."""

from __future__ import annotations

from datetime import timedelta
from uuid import UUID

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment
from app.v2.authorization.service import Principal
from app.v2.clinical.models import CareRelationship, Encounter
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    ForbiddenError,
    CareLocationRequiredError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from app.v2.organization.models import Location, Patient, Practitioner, StaffMember
from app.v2.identity.models import Role, UserRole
from app.v2.shared.clock import Clock


SCOPE_CAPABILITIES = {
    "PRE_VISIT": frozenset({"demographics.minimal", "appointment.reason.read", "alerts.read"}),
    "ACTIVE_CARE": frozenset({"dossier.read", "encounter.manage", "observation.read", "observation.create"}),
    "FOLLOW_UP": frozenset({"dossier.read", "episode.read", "follow_up.act"}),
    "LONGITUDINAL": frozenset({"dossier.read", "continuity.read"}),
}


def relationship_scope(organization_id, location_id=None):
    """Resolve the relationship's source site; never infer it from today's actor.

    Explicit site snapshots cover manual continuity grants too. Historical
    unresolved manual grants are never guessed from current assignments.
    """
    predicate = CareRelationship.organization_id == organization_id
    if location_id is not None:
        predicate = and_(predicate, or_(
            and_(CareRelationship.scope_level == 'LOCATION', CareRelationship.location_id == location_id),
            and_(CareRelationship.scope_level == 'UNRESOLVED', CareRelationship.encounter_id.in_(select(Encounter.id).where(
                Encounter.organization_id == organization_id, Encounter.location_id == location_id)),
            ),
            and_(CareRelationship.scope_level == 'UNRESOLVED', CareRelationship.encounter_id.is_(None), CareRelationship.appointment_id.in_(
                select(Appointment.id).where(Appointment.organization_id == organization_id, Appointment.location_id == location_id))),
        ))
    return predicate


class CareRelationshipService:
    def __init__(self, clock: Clock, audit: AuditWriter) -> None:
        self.clock = clock
        self.audit = audit

    def effective_capabilities(self, db: DbSession, *, patient_id: int, practitioner_id: int, organization_id=None, location_id=None) -> frozenset[str]:
        now = self.clock.now()
        statement = select(CareRelationship).join(Practitioner, Practitioner.id == CareRelationship.practitioner_id).where(
                CareRelationship.patient_id == patient_id,
                CareRelationship.practitioner_id == practitioner_id,
                CareRelationship.status == "ACTIVE",
                CareRelationship.valid_from <= now,
                or_(CareRelationship.valid_until.is_(None), now < CareRelationship.valid_until),
                Practitioner.status == "ACTIVE",
                or_(CareRelationship.scope_level != 'UNRESOLVED', CareRelationship.encounter_id.is_not(None), CareRelationship.appointment_id.is_not(None)),
            )
        if organization_id is not None:
            statement = statement.where(relationship_scope(organization_id, location_id))
        rows = db.scalars(statement)
        capabilities: set[str] = set()
        for row in rows:
            capabilities.update(SCOPE_CAPABILITIES[row.scope])
        return frozenset(capabilities)

    def on_booking(self, db: DbSession, appointment: Appointment, principal: Principal) -> CareRelationship:
        now = self.clock.now()
        row = CareRelationship(
            organization_id=appointment.organization_id, patient_id=appointment.patient_id,
            location_id=appointment.location_id, scope_level='LOCATION',
            practitioner_id=appointment.practitioner_id, appointment_id=appointment.id,
            source="APPOINTMENT", scope="PRE_VISIT", status="ACTIVE",
            valid_from=now, valid_until=appointment.starts_at + timedelta(minutes=15),
            created_by=principal.user_id, version=1, created_at=now, updated_at=now,
        )
        db.add(row)
        db.flush()
        self._audit(db, principal, "CARE_RELATIONSHIP_CREATED", row.public_id, None)
        return row

    def on_reschedule(self, db: DbSession, appointment: Appointment, principal: Principal, *, previous_practitioner_id: int) -> CareRelationship:
        self.revoke_for_appointment(db, appointment.id, principal, "RESCHEDULED")
        return self.on_booking(db, appointment, principal)

    def revoke_for_appointment(self, db: DbSession, appointment_id: int, principal: Principal, reason: str) -> None:
        now = self.clock.now()
        rows = list(db.scalars(select(CareRelationship).where(CareRelationship.appointment_id == appointment_id, CareRelationship.status == "ACTIVE").order_by(CareRelationship.id).with_for_update()))
        for row in rows:
            row.status = "REVOKED"; row.revoked_at = now; row.revoked_by = principal.user_id
            row.reason_code = reason; row.version += 1; row.updated_at = now
            self._audit(db, principal, "CARE_RELATIONSHIP_REVOKED", row.public_id, reason)

    def on_check_in(self, db: DbSession, appointment: Appointment, encounter_id: int, principal: Principal) -> CareRelationship:
        self.revoke_for_appointment(db, appointment.id, principal, "CHECKED_IN")
        now = self.clock.now()
        row = CareRelationship(
            organization_id=appointment.organization_id, patient_id=appointment.patient_id,
            location_id=appointment.location_id, scope_level='LOCATION',
            practitioner_id=appointment.practitioner_id, appointment_id=appointment.id,
            encounter_id=encounter_id, source="ENCOUNTER", scope="ACTIVE_CARE", status="ACTIVE",
            valid_from=now, valid_until=None, created_by=principal.user_id,
            version=1, created_at=now, updated_at=now,
        )
        db.add(row); db.flush()
        self._audit(db, principal, "CARE_RELATIONSHIP_CREATED", row.public_id, None)
        return row

    def on_check_in_rectified(self, db: DbSession, appointment: Appointment, encounter_id: int, principal: Principal) -> CareRelationship | None:
        """ADR-044 D3: revoke only the relationships created by the rectified check-in (this encounter, source
        ENCOUNTER); the appointment is BOOKED again, so PRE_VISIT is restored with its original bound
        (starts_at + 15 min, the no-show threshold) and only while that bound lies in the future: it is never extended."""
        now = self.clock.now()
        rows = list(db.scalars(select(CareRelationship).where(
            CareRelationship.encounter_id == encounter_id, CareRelationship.source == "ENCOUNTER",
            CareRelationship.status == "ACTIVE").order_by(CareRelationship.id).with_for_update()))
        for row in rows:
            row.status = "REVOKED"; row.revoked_at = now; row.revoked_by = principal.user_id
            row.reason_code = "CHECK_IN_RECTIFIED"; row.version += 1; row.updated_at = now
            self._audit(db, principal, "CARE_RELATIONSHIP_REVOKED", row.public_id, "CHECK_IN_RECTIFIED")
        if now < appointment.starts_at + timedelta(minutes=15):
            return self.on_booking(db, appointment, principal)
        return None

    def on_complete(self, db: DbSession, appointment: Appointment, encounter_id: int, principal: Principal) -> CareRelationship:
        self.revoke_for_appointment(db, appointment.id, principal, "ENCOUNTER_COMPLETED")
        now = self.clock.now()
        row = CareRelationship(
            organization_id=appointment.organization_id, patient_id=appointment.patient_id,
            location_id=appointment.location_id, scope_level='LOCATION',
            practitioner_id=appointment.practitioner_id, appointment_id=appointment.id,
            encounter_id=encounter_id, source="ENCOUNTER", scope="FOLLOW_UP", status="ACTIVE",
            valid_from=now, valid_until=now + timedelta(days=30), created_by=principal.user_id,
            version=1, created_at=now, updated_at=now,
        )
        db.add(row); db.flush()
        self._audit(db, principal, "CARE_RELATIONSHIP_CREATED", row.public_id, None)
        return row

    def create_longitudinal(self, db: DbSession, principal: Principal, *, patient_public_id: UUID, practitioner_public_id: UUID, valid_from, valid_until, reason_code: str, location_public_id: UUID | None = None) -> CareRelationship:
        if principal.active_role_code != "HEALTH_MANAGER" or principal.organization_id is None or valid_until <= valid_from or valid_until - valid_from > timedelta(days=365):
            raise ForbiddenError() if principal.active_role_code != "HEALTH_MANAGER" else InvalidStateError()
        with db.begin():
            patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id, Patient.organization_id == principal.organization_id))
            practitioner = db.scalar(select(Practitioner).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(Practitioner.public_id == practitioner_public_id, StaffMember.organization_id == principal.organization_id))
            if patient is None or practitioner is None:
                raise ResourceNotFoundError()
            target_assignment = db.scalar(select(UserRole).join(Role, Role.id == UserRole.role_id).join(StaffMember, StaffMember.user_id == UserRole.user_id).where(
                StaffMember.id == practitioner.staff_member_id, UserRole.organization_id == principal.organization_id,
                UserRole.is_current.is_(True), UserRole.active.is_(True), Role.code == 'DOCTOR', Role.active.is_(True),
                or_(UserRole.valid_from.is_(None), UserRole.valid_from <= self.clock.now()),
                or_(UserRole.valid_until.is_(None), self.clock.now() < UserRole.valid_until),
            ))
            site_id = principal.location_id
            if location_public_id is not None:
                site = db.scalar(select(Location).where(Location.public_id == location_public_id, Location.organization_id == principal.organization_id, Location.status == 'ACTIVE'))
                if site is None or (principal.location_id is not None and site.id != principal.location_id):
                    raise ResourceNotFoundError()
                site_id = site.id
            elif site_id is None and target_assignment is not None:
                # A new grant may snapshot the target's current, explicit site.
                # This is grant creation, never historical-data inference.
                site_id = target_assignment.location_id
            if site_id is None:
                raise CareLocationRequiredError()
            site = db.scalar(select(Location).where(Location.id == site_id, Location.organization_id == principal.organization_id, Location.status == 'ACTIVE'))
            if site is None:
                raise ResourceNotFoundError()
            if target_assignment is not None and target_assignment.location_id is not None and target_assignment.location_id != site_id:
                raise ResourceNotFoundError()
            row = CareRelationship(organization_id=principal.organization_id, location_id=site_id, scope_level='LOCATION', patient_id=patient.id, practitioner_id=practitioner.id, source="MANUAL", scope="LONGITUDINAL", status="ACTIVE", valid_from=valid_from, valid_until=valid_until, reason_code=reason_code, created_by=principal.user_id, version=1, created_at=self.clock.now(), updated_at=self.clock.now())
            db.add(row); db.flush(); self._audit(db, principal, "CARE_RELATIONSHIP_CREATED", row.public_id, reason_code)
        return row

    def revoke_longitudinal(
        self,
        db: DbSession,
        principal: Principal,
        *,
        public_id: UUID,
        expected_version: int,
        reason_code: str,
    ) -> CareRelationship:
        if principal.active_role_code != "HEALTH_MANAGER" or principal.organization_id is None:
            raise ForbiddenError()
        with db.begin():
            row = db.scalar(
                select(CareRelationship)
                .where(
                    CareRelationship.public_id == public_id,
                    CareRelationship.organization_id == principal.organization_id,
                    CareRelationship.scope == "LONGITUDINAL",
                    CareRelationship.source == "MANUAL",
                    relationship_scope(principal.organization_id, principal.location_id),
                )
                .with_for_update()
            )
            if row is None:
                raise ResourceNotFoundError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "ACTIVE":
                raise InvalidStateError()
            now = self.clock.now()
            row.status = "REVOKED"
            row.revoked_at = now
            row.revoked_by = principal.user_id
            row.reason_code = reason_code
            row.version += 1
            row.updated_at = now
            self._audit(db, principal, "CARE_RELATIONSHIP_REVOKED", row.public_id, reason_code)
        return row

    def _audit(self, db, principal, code, public_id, reason):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="CareRelationship", target_public_id=public_id, metadata={"reason_code": reason} if reason else {})
