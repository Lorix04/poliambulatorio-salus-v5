"""History-preserving lifecycle transitions coordinated with scheduling writers."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import exists, func, literal, or_, select
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment
from app.v2.authorization.service import Principal
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.governance.membership import hold_role_assignment
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    InvalidStateError,
    LifecycleCountsError,
    LifecycleImpactChangedError,
    PreconditionFailedError,
    ReasonNotAllowedError,
    ResourceNotFoundError,
)
from app.v2.identity.models import Role, UserRole
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    Room,
    Specialty,
    StaffMember,
)
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import Clock
from app.v2.shared.lock_wait import bounded_lock_waits
from app.v2.shared.scope_denial import OutOfScope, audited_denials, deny_outside_perimeter


# C07 final closure, I7 (user approval 2026-12-14): closed list of reasons for the administrative deactivation of a
# PRACTITIONER (the list of practitioner-deactivation.mjs). Administrative codes: no clinical or disciplinary detail, no
# automatic effect. R01-B (REV-F2, alternative B): the same list governs the deactivation of a StaffMember linked to a
# practitioner, and a second list the archive of both, so no path goes around it. C08 Q02: two more lists for the way back,
# restore (ARCHIVED -> INACTIVE) and activate (INACTIVE -> ACTIVE). Every other lifecycle operation keeps the shared
# `^[A-Z0-9_]+$` contract of LifecycleInput.
PRACTITIONER_DEACTIVATION_REASONS = frozenset({"LEFT_ORGANIZATION", "TEMPORARY_SUSPENSION", "CREATED_IN_ERROR",
                                               "ADMINISTRATIVE_CORRECTION"})
PROFESSIONAL_REASONS = {
    "archive": frozenset({"LEFT_ORGANIZATION", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION"}),
    "restore": frozenset({"ARCHIVED_IN_ERROR", "RETURN_TO_ORGANIZATION", "ADMINISTRATIVE_CORRECTION"}),
    "activate": frozenset({"RETURN_TO_SERVICE", "SUSPENSION_ENDED", "ADMINISTRATIVE_CORRECTION"}),
}


@dataclass(frozen=True, slots=True)
class LifecycleResult:
    resource_type: str
    public_id: UUID
    status: str
    version: int


@dataclass(frozen=True, slots=True)
class LifecycleImpact:
    """C07 DEC-C07-06: what a deactivation would leave behind (counts only, no names, no patient identifiers)."""

    resource_type: str
    public_id: UUID
    status: str
    version: int
    counts: dict[str, int]


IMPACT_RESOURCES = frozenset({"practitioners", "staff"})


# C07 DEC-C07-01: resources whose lifecycle has effects beyond a single site. C08.1 (C08-Q10): the sites themselves too; a
# site-bound manager keeps the rooms of the own site.
ORGANIZATION_LEVEL = frozenset({"organizations", "locations", "services", "staff", "practitioners"})
LIFECYCLE_PERMISSIONS = {"organizations": "organization.manage", "locations": "organization.manage", "rooms": "organization.manage",
                         "specialties": "catalog.manage", "services": "catalog.manage", "staff": "staff.manage",
                         "practitioners": "staff.manage", "patients": "patient.update"}


class LifecycleService:
    """Apply explicit soft-state transitions; no Core path performs a purge."""

    MODELS = {
        "organizations": Organization,
        "locations": Location,
        "rooms": Room,
        "specialties": Specialty,
        "services": HealthcareService,
        "patients": Patient,
        "staff": StaffMember,
        "practitioners": Practitioner,
    }
    ACTION_TARGETS = {
        "activate": "ACTIVE",
        "inactivate": "INACTIVE",
        "archive": "ARCHIVED",
        "mark-deceased": "DECEASED",
    }

    def __init__(self, clock: Clock, audit: AuditWriter, locks: SchedulingLockManager) -> None:
        self.clock = clock
        self.audit = audit
        self.locks = locks

    def transition(
        self,
        db: DbSession,
        principal: Principal,
        *,
        resource_type: str,
        public_id: UUID,
        action: str,
        expected_version: int,
        reason_code: str,
        request_id: str | None,
        expected_counts: dict[str, int] | None = None,
    ) -> LifecycleResult:
        """One explicit transition. R01-B/C, for practitioners and staff: order of the refusals 403 perimeter, 422 reason or
        counts, 404, 412 version, 409 state, 409 LIFECYCLE_IMPACT_CHANGED. Only for the deactivation of a StaffMember linked to
        a practitioner or of a Nurse (C08 Q08) the 422 follows the 404 (it depends on data of the resource), and a link or role that appeared during the wait gives its 409
        right after the 412. The confirmed counts are compared with the ones recomputed here, after the locks and with the
        current clock; any difference, up or down, changes nothing. Two different sets of activities with the same five
        counts cannot be told apart (accepted limit)."""
        model = self.MODELS.get(resource_type)
        if model is None:
            raise ResourceNotFoundError()
        # C07 DEC-C07-01: specialties are a global catalogue (no organization): no existing grant authorizes a Health
        # Manager to change them (C08). A site-bound principal cannot change organization-level resources.
        if resource_type == "specialties" or (principal.location_id is not None and resource_type in ORGANIZATION_LEVEL):
            deny_outside_perimeter(self.audit, db, principal, permission_code=LIFECYCLE_PERMISSIONS[resource_type],
                                   target_type=model.__name__, target_public_id=public_id, request_id=request_id)
        # After the perimeter check, before any lock or write (I7).
        if resource_type == "practitioners" and action == "inactivate":
            self._check_governed_deactivation(reason_code, expected_counts)
        if resource_type in IMPACT_RESOURCES and action in PROFESSIONAL_REASONS and reason_code not in PROFESSIONAL_REASONS[action]:
            raise ReasonNotAllowedError()
        if expected_counts is not None and not (resource_type in IMPACT_RESOURCES and action == "inactivate"):
            raise LifecycleCountsError()
        with audited_denials(self.audit, db, principal, permission_code=LIFECYCLE_PERMISSIONS[resource_type], target_type=model.__name__,
                             target_public_id=public_id, request_id=request_id), bounded_lock_waits(db), db.begin():
            # Scheduling writers acquire advisory resource locks before row
            # locks. Read without locks first, so lifecycle writers follow the
            # same order and cannot deadlock booking; R01: a resource outside the
            # organization and a refused reason never take or wait for a lock.
            found = db.scalar(select(model).where(model.public_id == public_id))
            if found is None or not self._visible(db, principal, resource_type, found):
                raise OutOfScope()
            row_id = found.id
            linked = self._practitioner_of(db, row_id) if resource_type == "staff" else None
            governed = resource_type == "staff" and action == "inactivate" and (linked is not None or self._is_nurse(db, row_id))
            if governed:
                self._check_governed_deactivation(reason_code, expected_counts)
            self.locks.acquire(db, self._lock_keys(resource_type, row_id, linked))
            # populate_existing: the checks read the row as it is after the wait, never a copy loaded before it.
            row = db.scalar(select(model).where(model.id == row_id).with_for_update().execution_options(populate_existing=True))
            if row is None or not self._visible(db, principal, resource_type, row):
                raise OutOfScope()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if resource_type == "staff" and action == "inactivate":
                if linked is None and self._practitioner_of(db, row_id) is not None:
                    raise LifecycleImpactChangedError()   # became a practitioner meanwhile: its lock key is not held
                # C08 RV3-3: held, so every change of role waits for this deactivation or its result is seen here.
                hold_role_assignment(db, row.user_id)
                if not governed and self._is_nurse(db, row_id):
                    raise LifecycleImpactChangedError()   # became a Nurse meanwhile: no impact was confirmed
            target = self._target(resource_type, row.status, action)
            if expected_counts is not None and self._counts(db, resource_type, row.id, self.clock.now()) != expected_counts:
                raise LifecycleImpactChangedError()
            row.status = target
            row.version += 1
            row.updated_at = self.clock.now()
            self.audit.append(
                db,
                event_code="RESOURCE_LIFECYCLE_CHANGED",
                outcome="SUCCESS",
                actor_user_id=principal.user_id,
                actor_session_id=principal.session_id,
                active_role_code=principal.active_role_code,
                target_type=model.__name__,
                target_public_id=row.public_id,
                request_id=request_id,
                metadata={"reason_code": reason_code},
            )
        return LifecycleResult(resource_type, row.public_id, row.status, row.version)

    @staticmethod
    def _check_governed_deactivation(reason_code: str, expected_counts: dict[str, int] | None) -> None:
        if reason_code not in PRACTITIONER_DEACTIVATION_REASONS:
            raise ReasonNotAllowedError()
        if expected_counts is None:
            raise LifecycleCountsError()

    @staticmethod
    def _practitioner_of(db: DbSession, staff_id: int) -> int | None:
        return db.scalar(select(Practitioner.id).where(Practitioner.staff_member_id == staff_id))

    @staticmethod
    def _is_nurse(db: DbSession, staff_id: int) -> bool:
        """C08 Q08: the account has the NURSE assignment as its current one, whatever the state of the account, or a Nurse
        participation is still active after a change of role."""
        role = exists(select(UserRole.id).join(Role, Role.id == UserRole.role_id).join(StaffMember, StaffMember.user_id == UserRole.user_id)
                      .where(StaffMember.id == staff_id, UserRole.is_current.is_(True), Role.code == "NURSE"))
        activity = exists(select(EncounterParticipant.id).where(EncounterParticipant.staff_member_id == staff_id,
                                                                EncounterParticipant.role_code == "NURSE", EncounterParticipant.status == "ACTIVE"))
        return bool(db.scalar(select(or_(role, activity))))

    @staticmethod
    def _target(resource_type: str, current: str, action: str) -> str:
        if action == "restore":
            if current != "ARCHIVED":
                raise InvalidStateError()
            return "ACTIVE" if resource_type == "patients" else "INACTIVE"
        target = LifecycleService.ACTION_TARGETS.get(action)
        if target is None:
            raise InvalidStateError()
        if resource_type == "patients":
            allowed = {
                ("ACTIVE", "ARCHIVED"),
                ("ACTIVE", "DECEASED"),
            }
        elif resource_type == "services":
            allowed = {
                ("DRAFT", "ARCHIVED"),
                ("INACTIVE", "ACTIVE"),
                ("ACTIVE", "INACTIVE"),
                ("ACTIVE", "ARCHIVED"),
                ("INACTIVE", "ARCHIVED"),
            }
        elif resource_type in IMPACT_RESOURCES:
            # R01-B: ACTIVE -> INACTIVE -> ARCHIVED. The archive never skips the deactivation and its confirmed impact.
            allowed = {
                ("INACTIVE", "ACTIVE"),
                ("ACTIVE", "INACTIVE"),
                ("INACTIVE", "ARCHIVED"),
            }
        else:
            allowed = {
                ("INACTIVE", "ACTIVE"),
                ("ACTIVE", "INACTIVE"),
                ("ACTIVE", "ARCHIVED"),
                ("INACTIVE", "ARCHIVED"),
            }
        if (current, target) not in allowed:
            raise InvalidStateError()
        return target

    def impact(self, db: DbSession, principal: Principal, *, resource_type: str, public_id: UUID,
               request_id: str | None = None) -> LifecycleImpact:
        """C07 DEC-C07-06: read-only preview before inactivating a practitioner or a staff member.

        Nothing is changed by the preview nor, later, by the transition: bookings, encounters, care relationships and
        Nurse assignments stay as they are (no cancellation, reassignment or revocation). Same perimeter as the transition
        (DEC-C07-01): a site-bound manager is refused with ACCESS_DENIED; an unknown or foreign resource is 404.
        """
        model = self.MODELS.get(resource_type)
        if model is None or resource_type not in IMPACT_RESOURCES:
            raise ResourceNotFoundError()
        if principal.location_id is not None:
            deny_outside_perimeter(self.audit, db, principal, permission_code=LIFECYCLE_PERMISSIONS[resource_type],
                                   target_type=model.__name__, target_public_id=public_id, request_id=request_id)
        with audited_denials(self.audit, db, principal, permission_code=LIFECYCLE_PERMISSIONS[resource_type], target_type=model.__name__,
                             target_public_id=public_id, request_id=request_id):
            row = db.scalar(select(model).where(model.public_id == public_id))
            if row is None or not self._visible(db, principal, resource_type, row):
                raise OutOfScope()
        counts = self._counts(db, resource_type, row.id, self.clock.now())
        return LifecycleImpact(resource_type, row.public_id, row.status, row.version, counts)

    @staticmethod
    def _counts(db: DbSession, resource_type: str, row_id: int, now) -> dict[str, int]:
        """The five counts of the preview and of the re-check, computed by ONE statement (one snapshot), so the numbers the
        operator confirms and the numbers compared in the transaction cannot follow two definitions."""
        if resource_type == "practitioners":
            practitioner = select(Practitioner.id).where(Practitioner.id == row_id)
        else:
            practitioner = select(Practitioner.id).where(Practitioner.staff_member_id == row_id)
        open_encounters = select(Encounter.id).where(Encounter.responsible_practitioner_id.in_(practitioner),
                                                     Encounter.status.in_(("PLANNED", "IN_PROGRESS")))

        def count(column, *where):
            return select(func.count(column)).where(*where).scalar_subquery()

        row = db.execute(select(
            count(Appointment.id, Appointment.practitioner_id.in_(practitioner), Appointment.status.in_(("BOOKED", "CHECKED_IN")),
                  Appointment.ends_at > now).label("future_appointments"),
            count(Encounter.id, Encounter.id.in_(open_encounters)).label("open_encounters"),
            count(CareRelationship.id, CareRelationship.practitioner_id.in_(practitioner), CareRelationship.status == "ACTIVE",
                  CareRelationship.valid_until.is_(None) | (CareRelationship.valid_until > now)).label("active_care_relationships"),
            count(EncounterParticipant.id, EncounterParticipant.role_code == "NURSE", EncounterParticipant.status == "ACTIVE",
                  EncounterParticipant.encounter_id.in_(open_encounters)).label("nurse_assignments"),
            (count(EncounterParticipant.id, EncounterParticipant.staff_member_id == row_id, EncounterParticipant.status == "ACTIVE")
             if resource_type == "staff" else literal(0)).label("own_participations"),
        )).one()
        return {key: int(value) for key, value in row._mapping.items()}

    @staticmethod
    def _visible(db: DbSession, principal: Principal, resource_type: str, row: object) -> bool:
        if principal.organization_id is None:
            return False
        if resource_type == "organizations":
            return row.id == principal.organization_id
        if resource_type in {"locations", "services", "patients", "staff"}:
            return row.organization_id == principal.organization_id
        if resource_type == "rooms":
            location = db.get(Location, row.location_id)
            return bool(
                location
                and location.organization_id == principal.organization_id
                and (principal.location_id is None or location.id == principal.location_id)
            )
        if resource_type == "practitioners":
            staff = db.get(StaffMember, row.staff_member_id)
            return bool(staff and staff.organization_id == principal.organization_id)
        # Specialty is a shared catalogue item; catalog.manage is checked by the API.
        return resource_type == "specialties"

    @staticmethod
    def _lock_keys(resource_type: str, row_id: int, practitioner_id: int | None = None) -> set[tuple[object, ...]]:
        key_type = {
            "organizations": "organization",
            "locations": "location",
            "rooms": "room",
            "services": "service",
            "patients": "patient",
            "practitioners": "practitioner",
            "specialties": "specialty",
            "staff": "staff",
        }[resource_type]
        keys = {(key_type, row_id, "global")}
        if practitioner_id is not None:  # a staff member linked to a practitioner stops that practitioner's bookings too
            keys.add(("practitioner", practitioner_id, "global"))
        return keys
