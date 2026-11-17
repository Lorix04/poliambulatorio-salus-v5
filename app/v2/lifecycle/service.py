"""History-preserving lifecycle transitions coordinated with scheduling writers."""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import InvalidStateError, PreconditionFailedError, ResourceNotFoundError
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


@dataclass(frozen=True, slots=True)
class LifecycleResult:
    resource_type: str
    public_id: UUID
    status: str
    version: int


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
    ) -> LifecycleResult:
        model = self.MODELS.get(resource_type)
        if model is None:
            raise ResourceNotFoundError()
        with db.begin():
            # Scheduling writers acquire advisory resource locks before row
            # locks. Resolve only immutable identifiers first so lifecycle
            # writers follow the same order and cannot deadlock booking.
            row_id = db.scalar(select(model.id).where(model.public_id == public_id))
            if row_id is None:
                raise ResourceNotFoundError()
            self.locks.acquire(db, self._lock_keys(db, resource_type, row_id))
            row = db.scalar(select(model).where(model.id == row_id).with_for_update())
            if row is None or not self._visible(db, principal, resource_type, row):
                raise ResourceNotFoundError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            target = self._target(resource_type, row.status, action)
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

    @staticmethod
    def _visible(db: DbSession, principal: Principal, resource_type: str, row: object) -> bool:
        if principal.organization_id is None:
            return False
        if resource_type == "organizations":
            return row.id == principal.organization_id
        if resource_type in {"locations", "services", "patients", "staff"}:
            if row.organization_id != principal.organization_id:
                return False
            return not (
                resource_type == "locations"
                and principal.location_id is not None
                and row.id != principal.location_id
            )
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
    def _lock_keys(db: DbSession, resource_type: str, row_id: int) -> set[tuple[object, ...]]:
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
        if resource_type == "staff":
            practitioner_id = db.scalar(
                select(Practitioner.id).where(Practitioner.staff_member_id == row_id)
            )
            if practitioner_id is not None:
                keys.add(("practitioner", practitioner_id, "global"))
        return keys
