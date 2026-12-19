"""Deterministic CareRelationship lifecycle and effective-scope policy."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment
from app.v2.authorization.service import Principal
from app.v2.clinical.models import CareRelationship, Encounter
from app.v2.governance.membership import Moment, linked_to_site
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    ForbiddenError,
    CareLocationRequiredError,
    CareRelationshipConflictError,
    CareRelationshipIntervalError,
    CareRelationshipStartError,
    InvalidStateError,
    PreconditionFailedError,
    ReasonNotAllowedError,
    ResourceNotFoundError,
)
from app.v2.organization.models import Location, Patient, Practitioner, StaffMember
from app.v2.identity.models import Role, UserRole
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import Clock
from app.v2.shared.lock_wait import bounded_lock_waits
from app.v2.shared.scope_denial import OutOfScope, absent, audited_denials


SCOPE_CAPABILITIES = {
    "PRE_VISIT": frozenset({"demographics.minimal", "appointment.reason.read", "alerts.read"}),
    "ACTIVE_CARE": frozenset({"dossier.read", "encounter.manage", "observation.read", "observation.create"}),
    "FOLLOW_UP": frozenset({"dossier.read", "episode.read", "follow_up.act"}),
    "LONGITUDINAL": frozenset({"dossier.read", "continuity.read"}),
}


# C07 DEC-C07-03: closed list of creation reasons (kept in step with LongitudinalCreateReason in clinical/api.py).
LONGITUDINAL_CREATE_REASONS = frozenset({"CONTINUITY_OF_CARE", "REFERRAL", "COVERAGE", "ADMINISTRATIVE_CORRECTION"})
# C07 final closure (user approval 2026-12-14): closed list of MANUAL revocation reasons (LongitudinalRevokeReason in
# clinical/api.py). The automatic revocations (revoke_for_appointment, check-in rectification) keep their internal codes.
LONGITUDINAL_REVOKE_REASONS = frozenset({"END_OF_CARE", "PATIENT_REQUEST", "PRACTITIONER_UNAVAILABLE", "CREATED_IN_ERROR",
                                         "DUPLICATE_RELATIONSHIP", "ADMINISTRATIVE_CORRECTION"})
MAX_LONGITUDINAL_DURATION = timedelta(days=365)


def _longitudinal_lock_key(organization_id: int, patient_id: int, practitioner_id: int) -> int:
    """C07 DEC-C07-15: one transaction advisory lock per (organization, patient, practitioner).

    The site is deliberately not part of the key: a row without a resolved site covers every site, so every creation
    for the pair must serialize on the same key whatever site it names."""
    payload = "\x1f".join(("care_relationship.longitudinal", str(organization_id), str(patient_id), str(practitioner_id))).encode()
    unsigned = int.from_bytes(sha256(payload).digest()[:8], "big")
    return unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned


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
    def __init__(self, clock: Clock, audit: AuditWriter, organization_timezone: str = "Europe/Rome") -> None:
        self.clock = clock
        self.organization_timezone = organization_timezone
        self.audit = audit
        self.locks = SchedulingLockManager()  # stateless: transaction advisory locks of PostgreSQL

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

    def create_longitudinal(self, db: DbSession, principal: Principal, *, activation: str, patient_public_id: UUID, practitioner_public_id: UUID, valid_from, valid_until, reason_code: str, location_public_id: UUID | None = None, request_id: str | None = None) -> CareRelationship:
        if principal.active_role_code != "HEALTH_MANAGER" or principal.organization_id is None:
            raise ForbiddenError() if principal.active_role_code != "HEALTH_MANAGER" else InvalidStateError()
        # C07 final closure: explicit activation mode (backstop of LongitudinalInput). NOW never takes a client start.
        if activation not in ("NOW", "SCHEDULED") or (activation == "NOW") != (valid_from is None):
            raise CareRelationshipStartError()
        if reason_code not in LONGITUDINAL_CREATE_REASONS:
            raise ReasonNotAllowedError()                      # backstop: the API already answers 422 VALIDATION_ERROR
        now = self.clock.now()
        self._check_interval(activation, valid_from, valid_until, now)   # early refusal; repeated after the pair lock
        with self._refusals(db, principal, "Patient", patient_public_id, request_id), bounded_lock_waits(db), db.begin():
            # R01-D (R02-2): the checks run twice. The first run only resolves the identifiers and refuses early; then the
            # creation takes, shared, the same advisory keys a booking takes and a lifecycle change takes exclusively
            # (practitioner, patient, site) and runs them again on fresh rows. A deactivation first is seen here; a creation
            # first is waited for, and counted, by the deactivation.
            patient, practitioner, site_id, _ = self._recipient(db, principal, patient_public_id, practitioner_public_id, location_public_id, now)
            self.locks.acquire_shared(db, {("patient", patient.id, "global"), ("practitioner", practitioner.id, "global"), ("location", site_id, "global")})
            patient, practitioner, confirmed_site, assignment = self._recipient(
                db, principal, patient_public_id, practitioner_public_id, location_public_id, self.clock.now(), lock=True)
            if confirmed_site != site_id:
                raise InvalidStateError()                      # the Doctor's site changed meanwhile: its key is not held
            # DEC-C07-15: serialize every creation for the pair, then refuse an effective overlapping duplicate. A row
            # without a resolved site (location NULL) covers every site, so it cannot be bypassed by naming one.
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _longitudinal_lock_key(principal.organization_id, patient.id, practitioner.id)})
            # C07 final closure: the authoritative instant is read AFTER the pair lock (a wait may be long). NOW starts at
            # that instant; a SCHEDULED start that is no longer strictly future is refused, never made immediate.
            now = self.clock.now()
            if assignment.valid_until is not None and not now < assignment.valid_until:
                raise InvalidStateError()                      # R01-D: the Doctor assignment ended while waiting
            valid_from = self._check_interval(activation, valid_from, valid_until, now)
            duplicate = db.scalar(select(CareRelationship.id).where(
                CareRelationship.organization_id == principal.organization_id,
                CareRelationship.patient_id == patient.id,
                CareRelationship.practitioner_id == practitioner.id,
                CareRelationship.source == "MANUAL",
                CareRelationship.scope == "LONGITUDINAL",
                CareRelationship.status == "ACTIVE",
                or_(CareRelationship.location_id.is_(None), CareRelationship.location_id == site_id),
                or_(CareRelationship.valid_until.is_(None), CareRelationship.valid_until > now),
                or_(CareRelationship.valid_until.is_(None), CareRelationship.valid_until > valid_from),
                CareRelationship.valid_from < valid_until,
            ).limit(1))
            if duplicate is not None:
                raise CareRelationshipConflictError()
            row = CareRelationship(organization_id=principal.organization_id, location_id=site_id, scope_level='LOCATION', patient_id=patient.id, practitioner_id=practitioner.id, source="MANUAL", scope="LONGITUDINAL", status="ACTIVE", valid_from=valid_from, valid_until=valid_until, reason_code=reason_code, created_by=principal.user_id, version=1, created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "CARE_RELATIONSHIP_CREATED", row.public_id, reason_code, request_id)
        return row

    def _recipient(self, db, principal, patient_public_id, practitioner_public_id, location_public_id, now, *, lock: bool = False):
        """Patient, practitioner, site and current DOCTOR assignment of a new manual relationship, all checked in fresh
        statements; `lock` also keeps the assignment row as read (FOR SHARE) until the end of the transaction."""
        fresh = {"populate_existing": True}
        # DEC-C07-14: only an ACTIVE patient can receive a new manual relationship. A non-ACTIVE patient is answered as
        # not found: the Health Manager has no patient read and must not learn the patient's status.
        patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id, Patient.organization_id == principal.organization_id, Patient.status == "ACTIVE").execution_options(**fresh))
        found = db.execute(select(Practitioner, StaffMember).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(Practitioner.public_id == practitioner_public_id, StaffMember.organization_id == principal.organization_id).execution_options(**fresh)).one_or_none()
        if patient is None:
            raise absent(db, Patient, patient_public_id, principal.organization_id)
        if found is None:
            raise OutOfScope(target=("Practitioner", practitioner_public_id))
        practitioner, staff = found
        assignment = select(UserRole).join(Role, Role.id == UserRole.role_id).join(StaffMember, StaffMember.user_id == UserRole.user_id).where(
            StaffMember.id == practitioner.staff_member_id, UserRole.organization_id == principal.organization_id,
            UserRole.is_current.is_(True), UserRole.active.is_(True), Role.code == 'DOCTOR', Role.active.is_(True),
            or_(UserRole.valid_from.is_(None), UserRole.valid_from <= now),
            or_(UserRole.valid_until.is_(None), now < UserRole.valid_until),
        ).execution_options(**fresh)
        target_assignment = db.scalar(assignment.with_for_update(read=True, of=UserRole) if lock else assignment)
        site_id = principal.location_id
        if location_public_id is not None:
            site = db.scalar(select(Location).where(Location.public_id == location_public_id, Location.organization_id == principal.organization_id).execution_options(**fresh))
            if site is None or (principal.location_id is not None and site.id != principal.location_id):
                raise OutOfScope(target=("Location", location_public_id))
            if site.status != "ACTIVE":
                raise ResourceNotFoundError()
            site_id = site.id
        elif site_id is None and target_assignment is not None:
            # A new grant may snapshot the target's current, explicit site.
            # This is grant creation, never historical-data inference.
            site_id = target_assignment.location_id
        if site_id is None:
            raise CareLocationRequiredError()
        site = db.scalar(select(Location).where(Location.id == site_id, Location.organization_id == principal.organization_id, Location.status == 'ACTIVE').execution_options(**fresh))
        if site is None:
            raise ResourceNotFoundError()
        if target_assignment is not None and target_assignment.location_id is not None and target_assignment.location_id != site_id:
            if principal.location_id is not None:
                raise OutOfScope(target=("Practitioner", practitioner_public_id))
            raise ResourceNotFoundError()                      # two own resources that do not go together
        # DEC-C07-03: the recipient is an ACTIVE practitioner whose StaffMember is ACTIVE and who holds a current DOCTOR
        # assignment coherent with the site (checked above). No non-clinical recipient can receive the grant.
        if practitioner.status != "ACTIVE" or staff.status != "ACTIVE" or target_assignment is None:
            if not linked_to_site(db, principal, practitioner.id, Moment.at(now, self.organization_timezone)):
                raise OutOfScope(target=("Practitioner", practitioner_public_id))   # R01-BL-04: for a site manager, as unknown
            raise InvalidStateError()
        return patient, practitioner, site_id, target_assignment

    @staticmethod
    def _check_interval(activation: str, valid_from, valid_until, now):
        """[start, end): start = now for NOW, the requested instant for SCHEDULED (strictly after now); the end is later
        than the start and than now, at most 365 days (absolute duration) after the start. Returns the start."""
        start = now if activation == "NOW" else valid_from
        if activation == "SCHEDULED" and not start > now:
            raise CareRelationshipStartError()
        if valid_until <= start or valid_until <= now or valid_until - start > MAX_LONGITUDINAL_DURATION:
            raise CareRelationshipIntervalError()
        return start

    def revoke_longitudinal(
        self,
        db: DbSession,
        principal: Principal,
        *,
        public_id: UUID,
        expected_version: int,
        reason_code: str,
        request_id: str | None = None,
    ) -> CareRelationship:
        if principal.active_role_code != "HEALTH_MANAGER" or principal.organization_id is None:
            raise ForbiddenError()
        if reason_code not in LONGITUDINAL_REVOKE_REASONS:
            raise ReasonNotAllowedError()                      # backstop: the API already answers 422 VALIDATION_ERROR
        with self._refusals(db, principal, "CareRelationship", public_id, request_id), db.begin():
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
                raise OutOfScope()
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
            self._audit(db, principal, "CARE_RELATIONSHIP_REVOKED", row.public_id, reason_code, request_id)
        return row

    def _refusals(self, db, principal, target_type, target_public_id, request_id):
        return audited_denials(self.audit, db, principal, permission_code="care_relationship.manage", target_type=target_type,
                               target_public_id=target_public_id, request_id=request_id)

    def _audit(self, db, principal, code, public_id, reason, request_id=None):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="CareRelationship", target_public_id=public_id, request_id=request_id, metadata={"reason_code": reason} if reason else {})
