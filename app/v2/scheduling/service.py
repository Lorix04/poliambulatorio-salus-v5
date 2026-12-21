"""Computed availability and deterministic first-available application service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
import sys
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment, ResourceOccupancy
from app.v2.authorization.service import Principal
from app.v2.governance.membership import Moment, require_pertinent
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    AvailabilityRuleConflictsChangedError,
    AvailabilityRuleOverlapError,
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ReasonNotAllowedError,
    ResourceNotFoundError,
    SlotAlreadyBookedError,
)
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Practitioner,
    PractitionerRole,
    PractitionerService,
    ProfessionalCredential,
    Room,
    StaffMember,
)
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.scheduling.models import (
    AvailabilityException,
    AvailabilityTemplate,
    ClosureDay,
    ScheduleBlock,
)
from app.v2.scheduling.time import valid_local_instants
from app.v2.shared.scope_denial import OutOfScope, audited_denials, deny_outside_perimeter
from app.v2.shared.clock import Clock


@dataclass(frozen=True, slots=True)
class ComputedSlot:
    slot_id: str
    starts_at: datetime
    ends_at: datetime
    occupancy_starts_at: datetime
    occupancy_ends_at: datetime
    practitioner_public_id: UUID
    room_public_id: UUID
    healthcare_service_public_id: UUID
    location_public_id: UUID
    timezone: str


def _overlaps(start_a: datetime, end_a: datetime, start_b: datetime, end_b: datetime) -> bool:
    return start_a < end_b and start_b < end_a


def _candidate_id(*parts: object) -> str:
    canonical = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return sha256(canonical).hexdigest()


@dataclass(frozen=True, slots=True)
class RuleImpact:
    kind: str
    public_id: UUID
    status: str
    version: int
    conflicts: int


def credential_is_bookable(row, local_day) -> bool:
    """The booking rule for a professional credential on a civil day: status VALID, verified (verified_at set) and
    valid_from <= day <= valid_until (dates, both ends inclusive). compute_slots already loads only VALID verified rows;
    C07 EXT-C07-05 reuses this single rule for the Health Manager credential indicator (governance/kpis.py)."""
    return row.status == "VALID" and row.verified_at is not None and row.valid_from <= local_day <= row.valid_until


class SchedulingService:
    SLOT_STEP = timedelta(minutes=15)
    CORE_HORIZON = timedelta(days=180)
    # C04.1 F61: the first-availability search across sites scans at most FIRST_SEARCH_HORIZON_DAYS from date_from, in
    # windows of FIRST_SEARCH_WINDOW_DAYS: at most ceil(60/14) = 5 windows x offering sites `compute_slots(limit=1)` calls.
    FIRST_SEARCH_HORIZON_DAYS = 60
    FIRST_SEARCH_WINDOW_DAYS = 14
    # C11 calendar: GET /availability/days covers at most the 6 weeks of a month grid in one compute_slots call.
    AVAILABLE_DAYS_MAX_RANGE = 42

    def __init__(
        self,
        clock: Clock,
        audit_writer: AuditWriter,
        lock_manager: SchedulingLockManager | None = None,
        *,
        organization_timezone: str = "Europe/Rome",
    ) -> None:
        self.clock = clock
        self.organization_timezone = organization_timezone
        self.audit = audit_writer
        self.locks = lock_manager or SchedulingLockManager()

    @staticmethod
    def _scope(principal: Principal) -> int:
        if principal.organization_id is None:
            raise ForbiddenError()
        return principal.organization_id

    def compute_slots(
        self,
        db: DbSession,
        principal: Principal,
        *,
        service_public_id: UUID,
        location_public_id: UUID,
        date_from: date,
        date_to: date,
        practitioner_public_id: UUID | None,
        timezone_name: str,
        limit: int = 100,
        exclude_appointment_id: int | None = None,
        exclude_rule: tuple[str, int] | None = None,
    ) -> list[ComputedSlot]:
        organization_id = self._scope(principal)
        if date_to < date_from or (date_to - date_from).days > 180:
            raise InvalidStateError()
        now = self.clock.now().astimezone(UTC)
        zone = ZoneInfo(timezone_name)
        if datetime.combine(date_from, time.min, zone).astimezone(UTC) > now + self.CORE_HORIZON:
            raise InvalidStateError()
        service = db.scalar(
            select(HealthcareService).where(
                HealthcareService.public_id == service_public_id,
                HealthcareService.organization_id == organization_id,
                HealthcareService.status == "ACTIVE",
            )
        )
        location = db.scalar(
            select(Location).where(
                Location.public_id == location_public_id,
                Location.organization_id == organization_id,
                Location.status == "ACTIVE",
            )
        )
        organization = db.get(Organization, organization_id)
        if service is None or location is None or organization is None or organization.status != "ACTIVE":
            raise ResourceNotFoundError()
        if principal.site_scope is not None and principal.site_scope != location.id:
            raise ResourceNotFoundError()

        assignment_statement = (
            select(PractitionerService, Practitioner, StaffMember)
            .join(Practitioner, Practitioner.id == PractitionerService.practitioner_id)
            .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
            .where(
                PractitionerService.healthcare_service_id == service.id,
                PractitionerService.status == "ACTIVE",
                or_(PractitionerService.location_id.is_(None), PractitionerService.location_id == location.id),
                Practitioner.status == "ACTIVE",
                StaffMember.status == "ACTIVE",
                StaffMember.organization_id == organization_id,
            )
        )
        if practitioner_public_id is not None:
            assignment_statement = assignment_statement.where(Practitioner.public_id == practitioner_public_id)
        assignments = list(db.execute(assignment_statement).tuples())
        if not assignments:
            return []
        practitioner_ids = {practitioner.id for _, practitioner, _ in assignments}
        templates = list(
            db.scalars(
                select(AvailabilityTemplate).where(
                    AvailabilityTemplate.practitioner_id.in_(practitioner_ids),
                    AvailabilityTemplate.location_id == location.id,
                    or_(AvailabilityTemplate.healthcare_service_id.is_(None), AvailabilityTemplate.healthcare_service_id == service.id),
                    AvailabilityTemplate.status == "ACTIVE",
                    AvailabilityTemplate.valid_from <= date_to,
                    AvailabilityTemplate.valid_until >= date_from,
                    # C07 DEC-C07-05: the conflict preview asks "covered without this rule?" with the same computation.
                    *((AvailabilityTemplate.id != exclude_rule[1],) if exclude_rule and exclude_rule[0] == "template" else ()),
                )
            )
        )
        exceptions = list(
            db.scalars(
                select(AvailabilityException).where(
                    AvailabilityException.practitioner_id.in_(practitioner_ids),
                    AvailabilityException.location_id == location.id,
                    or_(AvailabilityException.healthcare_service_id.is_(None), AvailabilityException.healthcare_service_id == service.id),
                    AvailabilityException.status == "ACTIVE",
                    AvailabilityException.local_date.between(date_from, date_to),
                    *((AvailabilityException.id != exclude_rule[1],) if exclude_rule and exclude_rule[0] == "exception" else ()),
                )
            )
        )
        roles = list(
            db.scalars(
                select(PractitionerRole).where(
                    PractitionerRole.practitioner_id.in_(practitioner_ids),
                    PractitionerRole.status == "ACTIVE",
                    or_(PractitionerRole.location_id.is_(None), PractitionerRole.location_id == location.id),
                    or_(PractitionerRole.specialty_id.is_(None), PractitionerRole.specialty_id == service.specialty_id),
                )
            )
        )
        credentials = list(
            db.scalars(
                select(ProfessionalCredential).where(
                    ProfessionalCredential.practitioner_id.in_(practitioner_ids),
                    ProfessionalCredential.status == "VALID",
                    ProfessionalCredential.verified_at.is_not(None),
                )
            )
        )
        rooms = list(
            db.scalars(
                select(Room).where(
                    Room.location_id == location.id,
                    Room.status == "ACTIVE",
                    *(
                        (Room.room_type == service.required_room_type,)
                        if service.required_room_type is not None
                        else ()
                    ),
                ).order_by(Room.public_id)
            )
        )
        if not rooms:
            return []
        closures = list(
            db.scalars(
                select(ClosureDay).where(
                    ClosureDay.organization_id == organization_id,
                    ClosureDay.status == "ACTIVE",
                    ClosureDay.closed_date.between(date_from - timedelta(days=1), date_to + timedelta(days=1)),
                    or_(ClosureDay.location_id.is_(None), ClosureDay.location_id == location.id),
                )
            )
        )
        broad_start = datetime.combine(date_from - timedelta(days=1), time.min, zone).astimezone(UTC)
        broad_end = datetime.combine(date_to + timedelta(days=2), time.min, zone).astimezone(UTC)
        blocks = list(
            db.scalars(
                select(ScheduleBlock).where(
                    ScheduleBlock.organization_id == organization_id,
                    ScheduleBlock.status == "ACTIVE",
                    ScheduleBlock.starts_at < broad_end,
                    ScheduleBlock.ends_at > broad_start,
                )
            )
        )
        occupancy_statement = select(ResourceOccupancy).where(
                    ResourceOccupancy.active.is_(True),
                    ResourceOccupancy.starts_at < broad_end,
                    ResourceOccupancy.ends_at > broad_start,
                )
        if exclude_appointment_id is not None:
            occupancy_statement = occupancy_statement.where(
                or_(ResourceOccupancy.appointment_id.is_(None), ResourceOccupancy.appointment_id != exclude_appointment_id)
            )
        occupancies = list(db.scalars(occupancy_statement))

        template_by_practitioner: dict[int, list[AvailabilityTemplate]] = {}
        exception_by_practitioner: dict[int, list[AvailabilityException]] = {}
        for row in templates:
            template_by_practitioner.setdefault(row.practitioner_id, []).append(row)
        for row in exceptions:
            exception_by_practitioner.setdefault(row.practitioner_id, []).append(row)

        slots: dict[tuple[datetime, UUID, UUID], ComputedSlot] = {}
        current_date = date_from
        while current_date <= date_to:
            for assignment, practitioner, _staff in assignments:
                sources: list[tuple[time, time]] = [
                    (row.local_start, row.local_end)
                    for row in template_by_practitioner.get(practitioner.id, [])
                    if row.weekday == current_date.weekday()
                    and row.valid_from <= current_date <= row.valid_until
                ]
                sources.extend(
                    (row.local_start, row.local_end)
                    for row in exception_by_practitioner.get(practitioner.id, [])
                    if row.local_date == current_date and row.kind == "ADD"
                )
                for source_start, source_end in sources:
                    cursor = datetime.combine(current_date, source_start)
                    local_end = datetime.combine(current_date, source_end)
                    while cursor < local_end:
                        for starts_at in valid_local_instants(cursor, timezone_name):
                            ends_at = starts_at + timedelta(minutes=service.duration_minutes)
                            occupancy_start = starts_at - timedelta(minutes=service.buffer_before_minutes)
                            occupancy_end = ends_at + timedelta(minutes=service.buffer_after_minutes)
                            if starts_at <= now or starts_at > now + self.CORE_HORIZON:
                                continue
                            if assignment.valid_from is not None and starts_at < assignment.valid_from:
                                continue
                            if assignment.valid_until is not None and starts_at >= assignment.valid_until:
                                continue
                            if not self._inside_civil_source(
                                current_date, source_start, source_end, occupancy_start, occupancy_end, timezone_name
                            ):
                                continue
                            if not self._eligible(
                                practitioner.id, starts_at, zone, roles, credentials
                            ):
                                continue
                            if self._removed(
                                practitioner.id, current_date, occupancy_start, occupancy_end,
                                exception_by_practitioner, timezone_name,
                            ):
                                continue
                            for room in rooms:
                                if self._closed(
                                    organization_id, location.id, room.id,
                                    occupancy_start, occupancy_end, zone, closures,
                                ):
                                    continue
                                if any(
                                    _overlaps(occupancy_start, occupancy_end, row.starts_at, row.ends_at)
                                    and (row.practitioner_id == practitioner.id or row.room_id == room.id)
                                    for row in blocks
                                ):
                                    continue
                                if any(
                                    _overlaps(occupancy_start, occupancy_end, row.starts_at, row.ends_at)
                                    and (row.practitioner_id == practitioner.id or row.room_id == room.id)
                                    for row in occupancies
                                ):
                                    continue
                                slot = ComputedSlot(
                                    slot_id=_candidate_id(starts_at.isoformat(), practitioner.public_id, room.public_id, service.public_id, location.public_id),
                                    starts_at=starts_at,
                                    ends_at=ends_at,
                                    occupancy_starts_at=occupancy_start,
                                    occupancy_ends_at=occupancy_end,
                                    practitioner_public_id=practitioner.public_id,
                                    room_public_id=room.public_id,
                                    healthcare_service_public_id=service.public_id,
                                    location_public_id=location.public_id,
                                    timezone=timezone_name,
                                )
                                slots[(starts_at, practitioner.public_id, room.public_id)] = slot
                        cursor += self.SLOT_STEP
            current_date += timedelta(days=1)
        return [slots[key] for key in sorted(slots)][:limit]

    def available_days(self, db: DbSession, principal: Principal, *, service_public_id: UUID, location_public_id: UUID,
                       date_from: date, date_to: date, practitioner_public_id: UUID | None, timezone_name: str) -> list[date]:
        """C11 calendar: the civil days (organization time zone) with at least one free slot, from the same
        compute_slots as /availability, so a marked day is a day where /availability lists slots (same permission,
        scope, horizon, past and occupied time excluded). Dates only; at most AVAILABLE_DAYS_MAX_RANGE days."""
        if date_to < date_from or (date_to - date_from).days >= self.AVAILABLE_DAYS_MAX_RANGE:
            raise InvalidStateError()
        slots = self.compute_slots(db, principal, service_public_id=service_public_id, location_public_id=location_public_id,
                                   date_from=date_from, date_to=date_to, practitioner_public_id=practitioner_public_id,
                                   timezone_name=timezone_name, limit=sys.maxsize)
        zone = ZoneInfo(timezone_name)
        return sorted({slot.starts_at.astimezone(zone).date() for slot in slots})

    def offering_locations(self, db: DbSession, principal: Principal, service_public_id: UUID) -> list[Location]:
        """C04.1 F61: the active sites of the principal's scope that actually offer an ACTIVE service: an active
        practitioner assignment valid there, an active availability template there, a compatible active room. One query;
        real bookability stays with `compute_slots`. A site outside a staff site scope is filtered out, never an error."""
        organization_id = self._scope(principal)
        service = db.scalar(select(HealthcareService).where(
            HealthcareService.public_id == service_public_id, HealthcareService.organization_id == organization_id,
            HealthcareService.status == "ACTIVE"))
        if service is None:
            raise ResourceNotFoundError()
        assigned_template = (
            select(AvailabilityTemplate.id)
            .join(PractitionerService, PractitionerService.practitioner_id == AvailabilityTemplate.practitioner_id)
            .join(Practitioner, Practitioner.id == AvailabilityTemplate.practitioner_id)
            .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
            .where(
                AvailabilityTemplate.location_id == Location.id, AvailabilityTemplate.status == "ACTIVE",
                or_(AvailabilityTemplate.healthcare_service_id.is_(None), AvailabilityTemplate.healthcare_service_id == service.id),
                AvailabilityTemplate.valid_until >= self.clock.now().date(),
                PractitionerService.healthcare_service_id == service.id, PractitionerService.status == "ACTIVE",
                or_(PractitionerService.location_id.is_(None), PractitionerService.location_id == Location.id),
                Practitioner.status == "ACTIVE", StaffMember.status == "ACTIVE", StaffMember.organization_id == organization_id,
            )
        )
        room = select(Room.id).where(Room.location_id == Location.id, Room.status == "ACTIVE",
                                     *((Room.room_type == service.required_room_type,) if service.required_room_type is not None else ()))
        statement = select(Location).where(Location.organization_id == organization_id, Location.status == "ACTIVE",
                                           exists(assigned_template), exists(room))
        if principal.site_scope is not None:
            statement = statement.where(Location.id == principal.site_scope)
        return list(db.scalars(statement.order_by(Location.name, Location.public_id)))

    def first_available(self, db: DbSession, principal: Principal, *, service_public_id: UUID,
                        location_public_id: UUID | None, date_from: date, date_to: date,
                        practitioner_public_id: UUID | None, timezone_name: str) -> ComputedSlot | None:
        """The earliest slot. With a site: `compute_slots(limit=1)` there, as before. Without a site (C04.1 F61): the
        offering sites, scanned in FIRST_SEARCH_WINDOW_DAYS windows in date order within FIRST_SEARCH_HORIZON_DAYS; the
        first window with any slot gives the global earliest. A proposal only: the booking re-checks everything."""
        common = {"service_public_id": service_public_id, "practitioner_public_id": practitioner_public_id,
                  "timezone_name": timezone_name, "limit": 1}
        if location_public_id is not None:
            slots = self.compute_slots(db, principal, location_public_id=location_public_id, date_from=date_from,
                                       date_to=date_to, **common)
            return slots[0] if slots else None
        if date_to < date_from or (date_to - date_from).days >= self.FIRST_SEARCH_HORIZON_DAYS:
            raise InvalidStateError()
        sites = self.offering_locations(db, principal, service_public_id)
        window_start = date_from
        while window_start <= date_to and sites:
            window_end = min(window_start + timedelta(days=self.FIRST_SEARCH_WINDOW_DAYS - 1), date_to)
            found = [slot for site in sites for slot in self.compute_slots(
                db, principal, location_public_id=site.public_id, date_from=window_start, date_to=window_end, **common)]
            if found:
                return min(found, key=lambda slot: (slot.starts_at, slot.location_public_id.int, slot.practitioner_public_id.int))
            window_start = window_end + timedelta(days=1)
        return None

    def create_template(
        self,
        db: DbSession,
        principal: Principal,
        *,
        practitioner_public_id: UUID,
        location_public_id: UUID,
        service_public_id: UUID | None,
        weekday: int,
        local_start: time,
        local_end: time,
        valid_from: date,
        valid_until: date,
        request_id: str | None,
    ) -> AvailabilityTemplate:
        organization_id = self._scope(principal)
        now = self.clock.now()
        with audited_denials(self.audit, db, principal, permission_code="organization.manage", target_type="Practitioner",
                             target_public_id=practitioner_public_id, request_id=request_id), db.begin():
            # C08 Q03: availability never gives a site its first link with a practitioner, and a removal acts only on a
            # practitioner of the site.
            require_pertinent(db, principal, practitioner_public_id, self._moment())
            practitioner = self._practitioner_in_scope(db, practitioner_public_id, organization_id)
            location = self._location_in_scope(db, location_public_id, organization_id, principal)
            service = None
            if service_public_id is not None:
                service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == service_public_id, HealthcareService.organization_id == organization_id))
                if service is None:
                    raise ResourceNotFoundError()
            keys = {
                ("organization", organization_id, "global"),
                ("practitioner", practitioner.id, "global"),
                ("location", location.id, "global"),
            }
            if service:
                keys.add(("service", service.id, "global"))
            self.locks.acquire(db, keys)
            require_pertinent(db, principal, practitioner_public_id, self._moment(), hold=True)
            self._require_active_masters(
                db,
                organization_id=organization_id,
                practitioner_id=practitioner.id,
                location_id=location.id,
                service_id=service.id if service else None,
            )
            # C07 RV03-05: under the locks above, refuse a template overlapping an ACTIVE one of the same practitioner, site
            # and weekday (same service, or either for every service). Existing rows are left untouched.
            overlap = db.scalar(select(AvailabilityTemplate.id).where(
                AvailabilityTemplate.practitioner_id == practitioner.id,
                AvailabilityTemplate.location_id == location.id,
                AvailabilityTemplate.weekday == weekday,
                AvailabilityTemplate.status == "ACTIVE",
                AvailabilityTemplate.local_start < local_end,
                AvailabilityTemplate.local_end > local_start,
                AvailabilityTemplate.valid_from <= valid_until,
                AvailabilityTemplate.valid_until >= valid_from,
                or_(AvailabilityTemplate.healthcare_service_id.is_(None), service is None,
                    AvailabilityTemplate.healthcare_service_id == (service.id if service else None)),
            ).limit(1))
            if overlap is not None:
                raise AvailabilityRuleOverlapError()
            row = AvailabilityTemplate(
                practitioner_id=practitioner.id,
                location_id=location.id,
                healthcare_service_id=service.id if service else None,
                weekday=weekday,
                local_start=local_start,
                local_end=local_end,
                valid_from=valid_from,
                valid_until=valid_until,
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            db.flush()
            self._audit(db, principal, "AVAILABILITY_TEMPLATE_CREATED", "AvailabilityTemplate", row.public_id, request_id)
        return row

    def create_exception(
        self,
        db: DbSession,
        principal: Principal,
        *,
        practitioner_public_id: UUID,
        location_public_id: UUID,
        service_public_id: UUID | None,
        local_date: date,
        local_start: time,
        local_end: time,
        kind: str,
        reason: str,
        request_id: str | None,
    ) -> AvailabilityException:
        organization_id = self._scope(principal)
        now = self.clock.now()
        with audited_denials(self.audit, db, principal, permission_code="organization.manage", target_type="Practitioner",
                             target_public_id=practitioner_public_id, request_id=request_id), db.begin():
            # C08 Q03: availability never gives a site its first link with a practitioner, and a removal acts only on a
            # practitioner of the site.
            require_pertinent(db, principal, practitioner_public_id, self._moment())
            practitioner = self._practitioner_in_scope(db, practitioner_public_id, organization_id)
            location = self._location_in_scope(db, location_public_id, organization_id, principal)
            service = None
            if service_public_id is not None:
                service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == service_public_id, HealthcareService.organization_id == organization_id))
                if service is None:
                    raise ResourceNotFoundError()
            keys = {
                ("organization", organization_id, "global"),
                ("practitioner", practitioner.id, "global"),
                ("practitioner", practitioner.id, local_date.isoformat()),
                ("location", location.id, "global"),
                ("location", location.id, local_date.isoformat()),
            }
            if service:
                keys.add(("service", service.id, "global"))
            self.locks.acquire(db, keys)
            require_pertinent(db, principal, practitioner_public_id, self._moment(), hold=True)
            self._require_active_masters(
                db,
                organization_id=organization_id,
                practitioner_id=practitioner.id,
                location_id=location.id,
                service_id=service.id if service else None,
            )
            row = AvailabilityException(
                practitioner_id=practitioner.id,
                location_id=location.id,
                healthcare_service_id=service.id if service else None,
                local_date=local_date,
                local_start=local_start,
                local_end=local_end,
                kind=kind,
                reason=reason,
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            db.flush()
            self._audit(db, principal, "AVAILABILITY_EXCEPTION_CREATED", "AvailabilityException", row.public_id, request_id)
        return row

    def create_closure(
        self,
        db: DbSession,
        principal: Principal,
        *,
        location_public_id: UUID | None,
        room_public_id: UUID | None,
        closed_date: date,
        reason: str,
        request_id: str | None,
    ) -> ClosureDay:
        organization_id = self._scope(principal)
        if location_public_id is None and principal.location_id is not None:
            # C07 (permission-matrix.md:108): a closure without a site is organization-wide; a site-bound principal may
            # only close its own site. Refused before any lock, audited as ACCESS_DENIED.
            self._deny_site_scope(db, principal, "ClosureDay", None, request_id)
        now = self.clock.now()
        with self._refusals(db, principal, "Location", location_public_id, request_id), db.begin():
            location = self._location_in_scope(db, location_public_id, organization_id, principal) if location_public_id else None
            room = None
            if room_public_id is not None:
                room = db.scalar(select(Room).join(Location, Location.id == Room.location_id).where(Room.public_id == room_public_id, Location.organization_id == organization_id))
                if room is None or (principal.location_id is not None and room.location_id != principal.location_id):
                    raise OutOfScope(target=("Room", room_public_id))
                if location is None or room.location_id != location.id:
                    raise ResourceNotFoundError()      # two own resources that do not go together
            keys = {
                ("organization", organization_id, "global"),
                ("organization", organization_id, closed_date.isoformat()),
            }
            if location:
                keys.add(("location", location.id, "global"))
                keys.add(("location", location.id, closed_date.isoformat()))
            if room:
                keys.add(("room", room.id, "global"))
                keys.add(("room", room.id, closed_date.isoformat()))
            self.locks.acquire(db, keys)
            self._require_active_masters(
                db,
                organization_id=organization_id,
                location_id=location.id if location else None,
                room_id=room.id if room else None,
            )
            row = ClosureDay(
                organization_id=organization_id,
                location_id=location.id if location else None,
                room_id=room.id if room else None,
                closed_date=closed_date,
                reason=reason,
                status="ACTIVE",
                created_at=now,
                updated_at=now,
            )
            db.add(row)
            db.flush()
            self._audit(db, principal, "CLOSURE_DAY_CREATED", "ClosureDay", row.public_id, request_id)
        return row

    def create_block(
        self,
        db: DbSession,
        principal: Principal,
        *,
        practitioner_public_id: UUID | None,
        room_public_id: UUID | None,
        starts_at: datetime,
        ends_at: datetime,
        reason: str,
        timezone_name: str,
        request_id: str | None,
    ) -> ScheduleBlock:
        organization_id = self._scope(principal)
        if starts_at.tzinfo is None or ends_at.tzinfo is None or starts_at >= ends_at:
            raise InvalidStateError()
        if practitioner_public_id is None and room_public_id is None:
            raise InvalidStateError()
        if principal.location_id is not None and (room_public_id is None or practitioner_public_id is not None):
            # C07 (permission-matrix.md:108), RV02-01: occupancy and slot computation key a practitioner block on the
            # practitioner with no site, so any block naming a practitioner applies at every site, even with a room of
            # the own site. A site-bound principal may only block rooms of its own site.
            self._deny_site_scope(db, principal, "Practitioner", practitioner_public_id, request_id)
        now = self.clock.now()
        zone = ZoneInfo(timezone_name)
        try:
            with self._refusals(db, principal, "Room", room_public_id, request_id), db.begin():
                practitioner = self._practitioner_in_scope(db, practitioner_public_id, organization_id) if practitioner_public_id else None
                room = None
                if room_public_id:
                    room = db.scalar(select(Room).join(Location, Location.id == Room.location_id).where(Room.public_id == room_public_id, Location.organization_id == organization_id))
                    if room is None or (principal.location_id is not None and room.location_id != principal.location_id):
                        raise OutOfScope()
                    if room.status != "ACTIVE":
                        raise ResourceNotFoundError()
                if practitioner is None and room is None:
                    raise InvalidStateError()
                keys: set[tuple[object, ...]] = set()
                if practitioner:
                    keys |= self.locks.interval_keys("practitioner", practitioner.id, starts_at, ends_at, zone)
                if room:
                    keys |= self.locks.interval_keys("room", room.id, starts_at, ends_at, zone)
                    keys.add(("location", room.location_id, "global"))
                keys.add(("organization", organization_id, "global"))
                self.locks.acquire(db, keys)
                self._require_active_masters(
                    db,
                    organization_id=organization_id,
                    practitioner_id=practitioner.id if practitioner else None,
                    location_id=room.location_id if room else None,
                    room_id=room.id if room else None,
                )
                row = ScheduleBlock(
                    organization_id=organization_id,
                    practitioner_id=practitioner.id if practitioner else None,
                    room_id=room.id if room else None,
                    starts_at=starts_at.astimezone(UTC),
                    ends_at=ends_at.astimezone(UTC),
                    reason=reason,
                    status="ACTIVE",
                    created_at=now,
                    updated_at=now,
                )
                db.add(row)
                db.flush()
                self._audit(db, principal, "SCHEDULE_BLOCK_CREATED", "ScheduleBlock", row.public_id, request_id)
            return row
        except IntegrityError as exc:
            constraint = getattr(getattr(getattr(exc, "orig", None), "diag", None), "constraint_name", None)
            if constraint in {"ex_resource_occupancy_practitioner", "ex_resource_occupancy_room"}:
                raise SlotAlreadyBookedError() from exc
            raise

    # ------------------------------------------------------------------ C07 DEC-C07-05: rule deactivation with preview
    RULE_MODELS = {"template": AvailabilityTemplate, "exception": AvailabilityException, "closure": ClosureDay, "block": ScheduleBlock}
    RULE_TARGET = {"template": "INACTIVE", "exception": "INACTIVE", "closure": "REVOKED", "block": "CANCELLED"}
    RULE_EVENT = {"template": ("AVAILABILITY_TEMPLATE_DEACTIVATED", "AvailabilityTemplate"),
                  "exception": ("AVAILABILITY_EXCEPTION_DEACTIVATED", "AvailabilityException"),
                  "closure": ("CLOSURE_DAY_REVOKED", "ClosureDay"), "block": ("SCHEDULE_BLOCK_CANCELLED", "ScheduleBlock")}
    DEACTIVATION_REASONS = frozenset({"SCHEDULE_CHANGED", "RESOURCE_UNAVAILABLE", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION"})

    def _rule_row(self, db, kind, public_id, organization_id):
        model = self.RULE_MODELS[kind]
        if kind in ("template", "exception"):
            statement = select(model).join(Location, Location.id == model.location_id).where(Location.organization_id == organization_id)
        else:
            statement = select(model).where(model.organization_id == organization_id)
        return db.scalar(statement.where(model.public_id == public_id))

    @staticmethod
    def _rule_site(db, kind, row) -> tuple[int | None, bool]:
        """(site id, organization-level?) of a rule: a closure without site and a block naming a practitioner act beyond
        a single site (occupancy keys a practitioner block on the practitioner, RV02-01)."""
        if kind in ("template", "exception"):
            return row.location_id, False
        if kind == "closure":
            return row.location_id, row.location_id is None
        room_site = db.scalar(select(Room.location_id).where(Room.id == row.room_id)) if row.room_id else None
        return room_site, row.practitioner_id is not None

    def _visible_rule(self, db, principal, kind, public_id, request_id):
        """The rule, after the site perimeter: organization-level rules are refused to a site-bound principal (403 with
        ACCESS_DENIED, own transaction, before any business transaction); a rule of another site is 404."""
        organization_id = self._scope(principal)
        target_type = self.RULE_EVENT[kind][1]
        with self._refusals(db, principal, target_type, public_id, request_id), db.begin():
            row = self._rule_row(db, kind, public_id, organization_id)
            if row is None:
                raise OutOfScope()
            row_id = row.id
            site_id, organization_level = self._rule_site(db, kind, row)
        if principal.location_id is not None:
            if organization_level:
                self._deny_site_scope(db, principal, target_type, public_id, request_id)
            if site_id != principal.location_id:
                with self._refusals(db, principal, target_type, public_id, request_id):
                    raise OutOfScope()
        return row_id

    def _covered(self, db, principal, appointment, public_ids, timezone_name, exclude_rule) -> bool:
        service_id, location_id, practitioner_id = public_ids
        local_day = appointment.starts_at.astimezone(ZoneInfo(timezone_name)).date()
        try:
            slots = self.compute_slots(db, principal, service_public_id=service_id, location_public_id=location_id,
                                       date_from=local_day, date_to=local_day, practitioner_public_id=practitioner_id,
                                       timezone_name=timezone_name, limit=10000, exclude_appointment_id=appointment.id,
                                       exclude_rule=exclude_rule)
        except (InvalidStateError, ResourceNotFoundError):
            return False
        return any(slot.starts_at == appointment.starts_at for slot in slots)

    def _rule_conflicts(self, db, principal, kind, row, timezone_name) -> int:
        """Future appointments holding occupancy (BOOKED, CHECKED_IN) that the booking path's own slot computation covers
        with the rule and would not cover without it. Closures, blocks and REMOVE exceptions only reopen time: 0."""
        if kind in ("closure", "block") or (kind == "exception" and row.kind != "ADD"):
            return 0
        now = self.clock.now()
        zone = ZoneInfo(timezone_name)
        rows = db.execute(
            select(Appointment, HealthcareService.public_id, Location.public_id, Practitioner.public_id)
            .join(HealthcareService, HealthcareService.id == Appointment.healthcare_service_id)
            .join(Location, Location.id == Appointment.location_id)
            .join(Practitioner, Practitioner.id == Appointment.practitioner_id)
            .where(Appointment.practitioner_id == row.practitioner_id, Appointment.location_id == row.location_id,
                   Appointment.status.in_(("BOOKED", "CHECKED_IN")), Appointment.starts_at > now,
                   *((Appointment.healthcare_service_id == row.healthcare_service_id,) if row.healthcare_service_id else ()))
        ).all()
        count = 0
        for appointment, service_id, location_id, practitioner_id in rows:
            local_day = appointment.starts_at.astimezone(zone).date()
            if kind == "template" and (local_day.weekday() != row.weekday or not row.valid_from <= local_day <= row.valid_until):
                continue
            if kind == "exception" and local_day != row.local_date:
                continue
            ids = (service_id, location_id, practitioner_id)
            if self._covered(db, principal, appointment, ids, timezone_name, None) and not self._covered(db, principal, appointment, ids, timezone_name, (kind, row.id)):
                count += 1
        return count

    def _rule_lock_keys(self, db, kind, row, organization_id, timezone_name):
        keys = {("organization", organization_id, "global")}
        site_id, _ = self._rule_site(db, kind, row)
        if site_id is not None:
            keys.add(("location", site_id, "global"))
        if getattr(row, "practitioner_id", None):
            keys.add(("practitioner", row.practitioner_id, "global"))
        if kind == "block":
            zone = ZoneInfo(timezone_name)
            if row.practitioner_id:
                keys |= self.locks.interval_keys("practitioner", row.practitioner_id, row.starts_at, row.ends_at, zone)
            if row.room_id:
                keys |= self.locks.interval_keys("room", row.room_id, row.starts_at, row.ends_at, zone)
        return keys

    def rule_impact(self, db, principal, *, kind, public_id, timezone_name, request_id=None) -> "RuleImpact":
        row_id = self._visible_rule(db, principal, kind, public_id, request_id)
        with db.begin():
            row = db.get(self.RULE_MODELS[kind], row_id)
            conflicts = self._rule_conflicts(db, principal, kind, row, timezone_name) if row.status == "ACTIVE" else 0
            return RuleImpact(kind, row.public_id, row.status, row.version, conflicts)

    def deactivate_rule(self, db, principal, *, kind, public_id, expected_version, expected_conflicts, reason_code,
                        timezone_name, request_id) -> "RuleImpact":
        if reason_code not in self.DEACTIVATION_REASONS:
            raise ReasonNotAllowedError()                       # backstop: the API already answers 422
        row_id = self._visible_rule(db, principal, kind, public_id, request_id)
        model = self.RULE_MODELS[kind]
        with db.begin():
            unlocked = db.get(model, row_id)
            # The same exclusive scheduling locks the rule writers take; booking takes them shared, so a booking either
            # waits for this deactivation or is seen by the recount below.
            self.locks.acquire(db, self._rule_lock_keys(db, kind, unlocked, principal.organization_id, timezone_name))
            # populate_existing (C08 RV3-6): the row as it is after the wait, not the copy loaded above.
            row = db.scalar(select(model).where(model.id == row_id).with_for_update().execution_options(populate_existing=True))
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "ACTIVE":
                raise InvalidStateError()
            conflicts = self._rule_conflicts(db, principal, kind, row, timezone_name)
            if conflicts != expected_conflicts:
                raise AvailabilityRuleConflictsChangedError()
            row.status = self.RULE_TARGET[kind]
            row.version += 1
            row.updated_at = self.clock.now()
            db.flush()
            event_code, target_type = self.RULE_EVENT[kind]
            self._audit(db, principal, event_code, target_type, row.public_id, request_id,
                        metadata={"reason_code": reason_code})
            return RuleImpact(kind, row.public_id, row.status, row.version, conflicts)

    def _moment(self) -> Moment:
        return Moment.at(self.clock.now(), self.organization_timezone)

    def _deny_site_scope(self, db, principal, target_type, target_public_id, request_id) -> None:
        deny_outside_perimeter(self.audit, db, principal, permission_code="organization.manage", target_type=target_type,
                               target_public_id=target_public_id, request_id=request_id)

    def _refusals(self, db, principal, target_type, target_public_id, request_id):
        return audited_denials(self.audit, db, principal, permission_code="organization.manage", target_type=target_type,
                               target_public_id=target_public_id, request_id=request_id)

    def _audit(self, db, principal, event_code, target_type, target_public_id, request_id, metadata=None) -> None:
        self.audit.append(
            db,
            event_code=event_code,
            outcome="SUCCESS",
            actor_user_id=principal.user_id,
            actor_session_id=principal.session_id,
            active_role_code=principal.active_role_code,
            target_type=target_type,
            target_public_id=target_public_id,
            request_id=request_id,
            metadata=metadata,
        )

    @staticmethod
    def _practitioner_in_scope(db, public_id, organization_id) -> Practitioner:
        row = db.execute(
            select(Practitioner, StaffMember.status.label("staff_status"))
            .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
            .where(
                Practitioner.public_id == public_id,
                StaffMember.organization_id == organization_id,
            )
        ).one_or_none()
        if row is None:
            raise OutOfScope(target=("Practitioner", public_id))
        if row.Practitioner.status != "ACTIVE" or row.staff_status != "ACTIVE":
            raise ResourceNotFoundError()
        return row.Practitioner

    @staticmethod
    def _require_active_masters(
        db,
        *,
        organization_id,
        practitioner_id=None,
        location_id=None,
        service_id=None,
        room_id=None,
    ) -> None:
        # C08-F01: read after the wait for the locks, never from the copies loaded before it.
        organization = db.get(Organization, organization_id, populate_existing=True)
        if organization is None or organization.status != "ACTIVE":
            raise ResourceNotFoundError()
        if location_id is not None:
            location = db.get(Location, location_id, populate_existing=True)
            if location is None or location.status != "ACTIVE":
                raise ResourceNotFoundError()
        if service_id is not None:
            service = db.get(HealthcareService, service_id, populate_existing=True)
            if service is None or service.status != "ACTIVE":
                raise ResourceNotFoundError()
        if room_id is not None:
            room = db.get(Room, room_id, populate_existing=True)
            if room is None or room.status != "ACTIVE":
                raise ResourceNotFoundError()
        if practitioner_id is not None:
            practitioner = db.get(Practitioner, practitioner_id, populate_existing=True)
            staff = db.get(StaffMember, practitioner.staff_member_id, populate_existing=True) if practitioner else None
            if (
                practitioner is None
                or practitioner.status != "ACTIVE"
                or staff is None
                or staff.status != "ACTIVE"
            ):
                raise ResourceNotFoundError()

    @staticmethod
    def _location_in_scope(db, public_id, organization_id, principal) -> Location:
        row = db.scalar(select(Location).where(Location.public_id == public_id, Location.organization_id == organization_id))
        if row is None or (principal.location_id is not None and row.id != principal.location_id):
            raise OutOfScope(target=("Location", public_id))
        if row.status != "ACTIVE":
            raise ResourceNotFoundError()
        return row

    @staticmethod
    def _inside_civil_source(day: date, start: time, end: time, occupancy_start: datetime, occupancy_end: datetime, timezone_name: str) -> bool:
        starts = valid_local_instants(datetime.combine(day, start), timezone_name)
        ends = valid_local_instants(datetime.combine(day, end), timezone_name)
        return any(bound_start <= occupancy_start and occupancy_end <= bound_end for bound_start in starts for bound_end in ends if bound_start < bound_end)

    @staticmethod
    def _eligible(practitioner_id: int, starts_at: datetime, zone: ZoneInfo, roles, credentials) -> bool:
        has_role = any(
            row.practitioner_id == practitioner_id
            and (row.valid_from is None or row.valid_from <= starts_at)
            and (row.valid_until is None or starts_at < row.valid_until)
            for row in roles
        )
        local_day = starts_at.astimezone(zone).date()
        has_credential = any(
            row.practitioner_id == practitioner_id
            and credential_is_bookable(row, local_day)
            for row in credentials
        )
        return has_role and has_credential

    @staticmethod
    def _removed(practitioner_id: int, day: date, start: datetime, end: datetime, by_practitioner, timezone_name: str) -> bool:
        for row in by_practitioner.get(practitioner_id, []):
            if row.local_date != day or row.kind != "REMOVE":
                continue
            remove_starts = valid_local_instants(datetime.combine(day, row.local_start), timezone_name)
            remove_ends = valid_local_instants(datetime.combine(day, row.local_end), timezone_name)
            if any(_overlaps(start, end, a, b) for a in remove_starts for b in remove_ends if a < b):
                return True
        return False

    @staticmethod
    def _closed(organization_id: int, location_id: int, room_id: int, start: datetime, end: datetime, zone: ZoneInfo, closures) -> bool:
        first = start.astimezone(zone).date()
        last = (end - timedelta(microseconds=1)).astimezone(zone).date()
        return any(
            first <= row.closed_date <= last
            and row.organization_id == organization_id
            and (row.location_id is None or row.location_id == location_id)
            and (row.room_id is None or row.room_id == room_id)
            for row in closures
        )
