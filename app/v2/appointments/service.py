"""Transactional Phase 6 appointment commands and scoped queries."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment, AppointmentHistory, IdempotencyRecord, ResourceOccupancy
from app.v2.authorization.service import Principal
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    ReasonNotAllowedError,
    RescheduleReasonRequiredError,
    BookingWindowClosedError,
    ForbiddenError,
    IdempotencyConflictError,
    IdempotencyInProgressError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
    SlotAlreadyBookedError,
)
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    PractitionerService,
    ProfessionalCredential,
    Room,
)
from app.v2.patients.models import PatientAccountLink
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.scheduling.service import ComputedSlot, SchedulingService
from app.v2.scheduling.models import ScheduleBlock
from app.v2.shared.clock import Clock
from app.v2.shared.scope_denial import OutOfScope, audited_denials
from app.v2.shared.lock_wait import same_key_in_progress

if TYPE_CHECKING:
    from app.v2.clinical.care_relationships import CareRelationshipService


# C03.1 F15 (C03 missing-features alternative C): closed reasons for moving a BOOKED visit after its start time.
AFTER_START_RESCHEDULE_REASONS = frozenset({"LATE_ARRIVAL", "PATIENT_REQUEST_AFTER_START", "ORGANIZATIONAL_DELAY"})
# C04.1 F08: the only reason a Patient change (cancel, reschedule from the portal) may carry.
PATIENT_CHANGE_REASONS = frozenset({"PATIENT_REQUEST"})
# C10.2 A (D-C101-01 option B): the Patient may move or cancel a BOOKED visit online while at least 24 effective hours
# remain before it starts, measured on the server's injected clock (UTC instants, no rounding, exactly 24 h included).
PATIENT_CHANGE_NOTICE = timedelta(hours=24)


def patient_change_open(starts_at: datetime, now: datetime) -> bool:
    """The one rule for both the read model and the commands: open while starts_at - now >= 24 h. Compared as UTC instants:
    two datetimes sharing a named zone would otherwise subtract on the wall clock across a DST change (review F5)."""
    return starts_at.astimezone(UTC) - now.astimezone(UTC) >= PATIENT_CHANGE_NOTICE


def patient_change_closes_at(starts_at: datetime) -> datetime:
    """The last instant at which the Patient window is still open: 24 effective hours before the start, in UTC."""
    return starts_at.astimezone(UTC) - PATIENT_CHANGE_NOTICE


@dataclass(frozen=True, slots=True)
class BookingResult:
    appointment: Appointment
    replayed: bool


class AppointmentService:
    ENDPOINT = "/api/v2/appointments"

    def __init__(
        self,
        clock: Clock,
        audit_writer: AuditWriter,
        scheduling: SchedulingService,
        lock_manager: SchedulingLockManager | None = None,
        care_relationships: "CareRelationshipService | None" = None,
        outbox=None,
    ) -> None:
        self.clock = clock
        self.audit = audit_writer
        self.scheduling = scheduling
        self.locks = lock_manager or scheduling.locks
        self.care_relationships = care_relationships
        self.outbox = outbox

    @staticmethod
    def _organization(principal: Principal) -> int:
        if principal.organization_id is None:
            raise ForbiddenError()
        return principal.organization_id

    def _refusals(self, db: DbSession, principal: Principal, staff_grant: str, public_id: UUID, request_id: str | None):
        """C09.1 decision C09-Q09: an appointment outside the caller's perimeter (another site, another organization, another
        patient) is the audited 404 of the single refusal rule (audit-policy.md). ``permission_code`` is the grant the caller
        used: ``appointment.create`` for a Patient, the staff grant of the endpoint otherwise."""
        grant = "appointment.create" if principal.active_role_code == "PATIENT" else staff_grant
        return audited_denials(self.audit, db, principal, permission_code=grant, target_type="Appointment",
                               target_public_id=public_id, request_id=request_id)

    @staticmethod
    def _reception(principal: Principal) -> None:
        if principal.active_role_code != "RECEPTION":
            raise ForbiddenError()

    def _booking_patient(self, db: DbSession, principal: Principal, patient_public_id: UUID | None) -> Patient:
        organization_id = self._organization(principal)
        if principal.active_role_code == "RECEPTION":
            if patient_public_id is None:
                raise InvalidStateError()
            patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id, Patient.organization_id == organization_id, Patient.status == "ACTIVE"))
        elif principal.active_role_code == "PATIENT":
            patient = db.scalar(
                select(Patient)
                .join(PatientAccountLink, PatientAccountLink.patient_id == Patient.id)
                .where(
                    PatientAccountLink.user_id == principal.user_id,
                    PatientAccountLink.status == "ACTIVE",
                    Patient.organization_id == organization_id,
                    Patient.status == "ACTIVE",
                )
            )
            if patient is not None and patient_public_id is not None and patient.public_id != patient_public_id:
                raise ForbiddenError()
        else:
            raise ForbiddenError()
        if patient is None:
            raise ResourceNotFoundError()
        return patient

    def create(
        self,
        db: DbSession,
        principal: Principal,
        *,
        patient_public_id: UUID | None,
        service_public_id: UUID,
        location_public_id: UUID,
        starts_at: datetime,
        practitioner_public_id: UUID | None,
        slot_id: str | None,
        idempotency_key: str,
        request_fingerprint: bytes,
        timezone_name: str,
        request_id: str | None,
    ) -> BookingResult:
        organization_id = self._organization(principal)
        if starts_at.tzinfo is None:
            raise InvalidStateError()
        now = self.clock.now()
        try:
            with db.begin():
                db.connection()                      # begins here: a wait of the authorization guard is not a wait on the key
                with same_key_in_progress():         # C08 Q05: the holder may be this same booking, about to commit
                    self.locks.acquire(db, {("idempotency", principal.user_id, self.ENDPOINT, idempotency_key)})
                    record = db.scalar(
                        select(IdempotencyRecord)
                        .where(
                            IdempotencyRecord.user_id == principal.user_id,
                            IdempotencyRecord.endpoint == self.ENDPOINT,
                            IdempotencyRecord.idempotency_key == idempotency_key,
                        )
                        .with_for_update()
                    )
                if record is not None:
                    if record.request_fingerprint != request_fingerprint:
                        raise IdempotencyConflictError()
                    if record.status == "COMPLETED" and record.result_appointment_id is not None:
                        appointment = db.get(Appointment, record.result_appointment_id)
                        if appointment is None:
                            raise InvalidStateError()
                        return BookingResult(appointment, True)
                    raise IdempotencyInProgressError()
                patient = self._booking_patient(db, principal, patient_public_id)
                service = db.scalar(
                    select(HealthcareService)
                    .where(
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
                if service is None or location is None:
                    raise ResourceNotFoundError()
                if principal.site_scope is not None and location.id != principal.site_scope:
                    raise ResourceNotFoundError()
                requested_start = starts_at.astimezone(UTC)
                local_day = requested_start.astimezone(ZoneInfo(timezone_name)).date()
                provisional = self._candidate(
                    db,
                    principal,
                    service_public_id,
                    location_public_id,
                    local_day,
                    requested_start,
                    practitioner_public_id,
                    slot_id,
                    timezone_name,
                )
                keys = {
                    ("service", service.id, "global"),
                    ("location", location.id, "global"),
                    ("organization", organization_id, "global"),
                    ("organization", organization_id, local_day.isoformat()),
                    ("patient", patient.id, "global"),
                }
                practitioner = db.scalar(select(Practitioner).where(Practitioner.public_id == provisional.practitioner_public_id))
                room = db.scalar(select(Room).where(Room.public_id == provisional.room_public_id))
                if practitioner is None or room is None:
                    raise ResourceNotFoundError()
                keys |= self.locks.interval_keys("practitioner", practitioner.id, provisional.occupancy_starts_at, provisional.occupancy_ends_at, ZoneInfo(timezone_name))
                keys |= self.locks.interval_keys("room", room.id, provisional.occupancy_starts_at, provisional.occupancy_ends_at, ZoneInfo(timezone_name))
                # Booking reads and revalidates scheduling masters. Shared
                # advisory locks let independent bookings proceed together,
                # while lifecycle and scheduling writers keep exclusive locks.
                # PostgreSQL occupancy exclusions remain the final arbiter for
                # concurrent practitioner/room overlap.
                self.locks.acquire_shared(db, keys)
                organization = db.get(Organization, organization_id)
                patient = self._booking_patient(db, principal, patient_public_id)
                if organization is None or organization.status != "ACTIVE":
                    raise ResourceNotFoundError()
                self._lock_eligibility_rows(db, service.id, practitioner.id, location.id, requested_start)
                candidate = self._candidate(
                    db,
                    principal,
                    service_public_id,
                    location_public_id,
                    local_day,
                    requested_start,
                    practitioner_public_id,
                    slot_id or provisional.slot_id,
                    timezone_name,
                )
                record = IdempotencyRecord(
                    user_id=principal.user_id,
                    endpoint=self.ENDPOINT,
                    idempotency_key=idempotency_key,
                    request_fingerprint=request_fingerprint,
                    status="IN_PROGRESS",
                    created_at=now,
                    expires_at=now + timedelta(hours=24),
                )
                db.add(record)
                appointment = Appointment(
                    organization_id=organization_id,
                    patient_id=patient.id,
                    practitioner_id=practitioner.id,
                    room_id=room.id,
                    healthcare_service_id=service.id,
                    location_id=location.id,
                    starts_at=candidate.starts_at,
                    ends_at=candidate.ends_at,
                    occupancy_starts_at=candidate.occupancy_starts_at,
                    occupancy_ends_at=candidate.occupancy_ends_at,
                    service_code_snapshot=service.code,
                    service_name_snapshot=service.name,
                    duration_minutes=service.duration_minutes,
                    buffer_before_minutes=service.buffer_before_minutes,
                    buffer_after_minutes=service.buffer_after_minutes,
                    price_amount_snapshot=service.price_amount,
                    price_currency_snapshot=service.price_currency,
                    status="BOOKED",
                    version=1,
                    created_at=now,
                    updated_at=now,
                )
                db.add(appointment)
                db.flush()
                if self.care_relationships is not None:
                    self.care_relationships.on_booking(db, appointment, principal)
                db.add(self._history(appointment, principal, "BOOKED", None, {}, self.snapshot(appointment)))
                self._audit(db, principal, "APPOINTMENT_CREATED", appointment.public_id, request_id)
                self._product_events(db, principal, appointment, "APPOINTMENT_BOOKED", request_id)
                record.status = "COMPLETED"
                record.result_appointment_id = appointment.id
                record.response_status = 201
                record.completed_at = now
                db.flush()
            return BookingResult(appointment, False)
        except IntegrityError as exc:
            if self._is_overlap(exc):
                raise SlotAlreadyBookedError() from exc
            raise

    def reschedule(
        self,
        db: DbSession,
        principal: Principal,
        *,
        appointment_public_id: UUID,
        expected_version: int,
        starts_at: datetime,
        practitioner_public_id: UUID | None,
        slot_id: str | None,
        reason_code: str,
        timezone_name: str,
        request_id: str | None,
    ) -> Appointment:
        organization_id = self._organization(principal)
        try:
            with self._refusals(db, principal, "appointment.manage", appointment_public_id, request_id), db.begin():
                row = self._locked_appointment(db, principal, appointment_public_id)
                if row.version != expected_version:
                    raise PreconditionFailedError()
                if row.status != "BOOKED":
                    raise InvalidStateError()
                self._patient_reason(principal, reason_code)
                self._patient_change_window(principal, row)
                if self.clock.now() >= row.starts_at and reason_code not in AFTER_START_RESCHEDULE_REASONS:
                    raise RescheduleReasonRequiredError()  # C03.1 F15: dedicated reason once the start time has passed
                before = self.snapshot(row)
                service = db.get(HealthcareService, row.healthcare_service_id)
                location = db.get(Location, row.location_id)
                if service is None or location is None or service.status != "ACTIVE":
                    raise InvalidStateError()
                requested_start = starts_at.astimezone(UTC)
                local_day = requested_start.astimezone(ZoneInfo(timezone_name)).date()
                provisional = self._candidate(db, principal, service.public_id, location.public_id, local_day, requested_start, practitioner_public_id, slot_id, timezone_name, exclude_appointment_id=row.id)
                candidate = provisional
                practitioner = db.scalar(select(Practitioner).where(Practitioner.public_id == candidate.practitioner_public_id))
                room = db.scalar(select(Room).where(Room.public_id == candidate.room_public_id))
                keys = self.locks.interval_keys("practitioner", practitioner.id, candidate.occupancy_starts_at, candidate.occupancy_ends_at, ZoneInfo(timezone_name))
                keys |= self.locks.interval_keys("room", room.id, candidate.occupancy_starts_at, candidate.occupancy_ends_at, ZoneInfo(timezone_name))
                keys |= {
                    ("service", service.id, "global"),
                    ("location", location.id, "global"),
                    ("organization", organization_id, "global"),
                    ("patient", row.patient_id, "global"),
                }
                self.locks.acquire_shared(db, keys)
                organization = db.get(Organization, organization_id)
                patient = db.get(Patient, row.patient_id)
                if organization is None or organization.status != "ACTIVE" or patient is None or patient.status != "ACTIVE":
                    raise InvalidStateError()
                candidate = self._candidate(db, principal, service.public_id, location.public_id, local_day, requested_start, practitioner_public_id, slot_id or provisional.slot_id, timezone_name, exclude_appointment_id=row.id)
                row.practitioner_id = practitioner.id
                row.room_id = room.id
                row.starts_at = candidate.starts_at
                row.ends_at = candidate.ends_at
                row.occupancy_starts_at = candidate.occupancy_starts_at
                row.occupancy_ends_at = candidate.occupancy_ends_at
                row.duration_minutes = service.duration_minutes
                row.buffer_before_minutes = service.buffer_before_minutes
                row.buffer_after_minutes = service.buffer_after_minutes
                row.version += 1
                row.updated_at = self.clock.now()
                db.flush()
                if self.care_relationships is not None:
                    self.care_relationships.on_reschedule(
                        db,
                        row,
                        principal,
                        previous_practitioner_id=before["practitioner_id"],
                    )
                db.add(self._history(row, principal, "RESCHEDULED", reason_code, before, self.snapshot(row)))
                self._audit(db, principal, "APPOINTMENT_RESCHEDULED", row.public_id, request_id, reason_code)
                self._product_events(db, principal, row, "APPOINTMENT_RESCHEDULED", request_id)
            return row
        except IntegrityError as exc:
            if self._is_overlap(exc):
                raise SlotAlreadyBookedError() from exc
            raise

    def cancel(self, db: DbSession, principal: Principal, *, appointment_public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> Appointment:
        with self._refusals(db, principal, "appointment.manage", appointment_public_id, request_id), db.begin():
            row = self._locked_appointment(db, principal, appointment_public_id)
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "BOOKED":
                raise InvalidStateError()
            self._patient_reason(principal, reason_code)
            self._patient_change_window(principal, row)
            before = self.snapshot(row)
            row.status = "CANCELLED"
            row.cancelled_at = self.clock.now()
            row.updated_at = row.cancelled_at
            row.version += 1
            db.flush()
            if self.care_relationships is not None:
                self.care_relationships.revoke_for_appointment(
                    db, row.id, principal, "APPOINTMENT_CANCELLED"
                )
            db.add(self._history(row, principal, "CANCELLED", reason_code, before, self.snapshot(row)))
            self._audit(db, principal, "APPOINTMENT_CANCELLED", row.public_id, request_id, reason_code)
            self._product_events(db, principal, row, "APPOINTMENT_CANCELLED", request_id)
        return row

    def mark_no_show(self, db: DbSession, principal: Principal, *, appointment_public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> Appointment:
        self._reception(principal)
        with self._refusals(db, principal, "appointment.check_in", appointment_public_id, request_id), db.begin():
            row = self._locked_appointment(db, principal, appointment_public_id)
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "BOOKED" or self.clock.now() < row.starts_at + timedelta(minutes=15):
                raise InvalidStateError()
            before = self.snapshot(row)
            row.status = "NO_SHOW"
            row.updated_at = self.clock.now()
            row.version += 1
            db.flush()
            if self.care_relationships is not None:
                self.care_relationships.revoke_for_appointment(
                    db, row.id, principal, "NO_SHOW"
                )
            db.add(self._history(row, principal, "NO_SHOW", reason_code, before, self.snapshot(row)))
            self._audit(db, principal, "NO_SHOW_MARKED", row.public_id, request_id, reason_code)
        return row

    def close_administratively(self, db: DbSession, principal: Principal, *, appointment_public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> Appointment:
        """MB-03 / ADR-043: Reception records the administrative end of a visit whose clinical access was invalidated
        after it started (ADR-037). The visit happened: the status stays CHECKED_IN, the occupancy stays active (no
        slot is reopened) and nothing is cancelled. Only an immutable history event and an audit event are added."""
        from app.v2.clinical.models import Encounter  # local import: clinical depends on appointments

        self._reception(principal)
        with self._refusals(db, principal, "appointment.manage", appointment_public_id, request_id), db.begin():
            row = self._locked_appointment(db, principal, appointment_public_id)
            if row.version != expected_version:
                raise PreconditionFailedError()
            invalidated = db.scalar(select(Encounter.id).where(Encounter.appointment_id == row.id, Encounter.status == "ENTERED_IN_ERROR"))
            if row.status != "CHECKED_IN" or invalidated is None or self.administrative_closures(db, [row.id]):
                raise InvalidStateError()
            before = self.snapshot(row)
            row.updated_at = self.clock.now()
            row.version += 1
            db.flush()
            db.add(self._history(row, principal, "ADMINISTRATIVELY_CLOSED", reason_code, before, self.snapshot(row)))
            self._audit(db, principal, "APPOINTMENT_ADMINISTRATIVELY_CLOSED", row.public_id, request_id, reason_code)
        return row

    @staticmethod
    def administrative_closures(db: DbSession, appointment_ids: list[int]) -> dict[int, datetime]:
        """Closure instants of the given appointments (one query, derived from history; never persisted as status)."""
        if not appointment_ids:
            return {}
        return dict(db.execute(
            select(AppointmentHistory.appointment_id, AppointmentHistory.occurred_at).where(
                AppointmentHistory.appointment_id.in_(appointment_ids),
                AppointmentHistory.event_code == "ADMINISTRATIVELY_CLOSED",
            )
        ).all())

    def list(
        self,
        db: DbSession,
        principal: Principal,
        *,
        page: int,
        page_size: int,
        local_date: date | None = None,
        status: str | None = None,
        patient_public_id: UUID | None = None,
        timezone_name: str = "Europe/Rome",
        closure_state: str | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        location_public_id: UUID | None = None,
    ) -> tuple[list[Appointment], int]:
        organization_id = self._organization(principal)
        if principal.active_role_code not in {"RECEPTION", "HEALTH_MANAGER", "PATIENT"}:
            raise ForbiddenError()
        if closure_state is not None and principal.active_role_code != "RECEPTION":
            raise ForbiddenError()  # C03.1 S6 / review S1: the closure state is a Reception-only administrative view
        statement = select(Appointment).where(Appointment.organization_id == organization_id)
        if principal.site_scope is not None:
            statement = statement.where(Appointment.location_id == principal.site_scope)
        if location_public_id is not None:
            # S1: a site filter narrows the authorized scope applied above; it never widens it.
            location_id = db.scalar(select(Location.id).where(Location.public_id == location_public_id,
                                                              Location.organization_id == organization_id))
            if location_id is None:
                raise ResourceNotFoundError()
            statement = statement.where(Appointment.location_id == location_id)
        if date_from is not None and date_to is not None:
            zone = ZoneInfo(timezone_name)
            statement = statement.where(
                Appointment.starts_at >= datetime.combine(date_from, time.min, zone).astimezone(UTC),
                Appointment.starts_at < datetime.combine(date_to + timedelta(days=1), time.min, zone).astimezone(UTC),
            )
        if closure_state == "TO_CLOSE":
            from app.v2.clinical.models import Encounter  # local import: clinical depends on appointments

            # ADR-043 D3: a started visit kept CHECKED_IN after a clinical invalidation and not yet closed. EXISTS, so
            # other (cancelled, rectified) encounters of the same appointment never duplicate or hide a row.
            statement = statement.where(
                Appointment.status == "CHECKED_IN",
                exists().where(Encounter.appointment_id == Appointment.id, Encounter.status == "ENTERED_IN_ERROR"),
                ~exists().where(AppointmentHistory.appointment_id == Appointment.id,
                                AppointmentHistory.event_code == "ADMINISTRATIVELY_CLOSED"),
            )
        if principal.active_role_code == "PATIENT":
            statement = statement.join(PatientAccountLink, PatientAccountLink.patient_id == Appointment.patient_id).where(
                PatientAccountLink.user_id == principal.user_id,
                PatientAccountLink.status == "ACTIVE",
            )
        if local_date is not None:
            zone = ZoneInfo(timezone_name)
            day_start = datetime.combine(local_date, time.min, zone).astimezone(UTC)
            day_end = datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC)
            statement = statement.where(
                Appointment.starts_at >= day_start,
                Appointment.starts_at < day_end,
            )
        if status is not None:
            statement = statement.where(Appointment.status == status)
        if patient_public_id is not None:
            statement = statement.join(Patient, Patient.id == Appointment.patient_id).where(
                Patient.public_id == patient_public_id,
                Patient.organization_id == organization_id,
            )
        total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        rows = list(db.scalars(statement.order_by(Appointment.starts_at, Appointment.public_id).offset((page - 1) * page_size).limit(page_size)))
        return rows, total

    APPOINTMENT_STATUSES = ("BOOKED", "CHECKED_IN", "FULFILLED", "CANCELLED", "NO_SHOW")

    def status_counts(self, db: DbSession, principal: Principal, *, local_date: date, timezone_name: str = "Europe/Rome",
                      location_id: int | None = None) -> dict[str, int]:
        """C07 DEC-C07-17: per-status totals of one local day, with the scope of ``list`` for staff (organization and site
        of the active assignment). Counts only: no row, patient or practitioner data leaves the query.
        ``location_id`` (DEC-C07-10) only narrows: the caller has already checked it lies inside the principal's scope."""
        organization_id = self._organization(principal)
        if principal.active_role_code not in {"RECEPTION", "HEALTH_MANAGER"}:
            raise ForbiddenError()
        zone = ZoneInfo(timezone_name)
        statement = select(Appointment.status, func.count()).where(
            Appointment.organization_id == organization_id,
            Appointment.starts_at >= datetime.combine(local_date, time.min, zone).astimezone(UTC),
            Appointment.starts_at < datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC),
        )
        if principal.site_scope is not None:
            statement = statement.where(Appointment.location_id == principal.site_scope)
        if location_id is not None:
            statement = statement.where(Appointment.location_id == location_id)
        found = dict(db.execute(statement.group_by(Appointment.status)).all())
        return {status: int(found.get(status, 0)) for status in self.APPOINTMENT_STATUSES}

    def read(self, db: DbSession, principal: Principal, public_id: UUID, *, request_id: str | None = None) -> Appointment:
        organization_id = self._organization(principal)
        if principal.active_role_code not in {"RECEPTION", "HEALTH_MANAGER", "PATIENT"}:
            raise ForbiddenError()
        with self._refusals(db, principal, "appointment.manage", public_id, request_id):
            return self._read_visible(db, principal, organization_id, public_id)

    def _read_visible(self, db: DbSession, principal: Principal, organization_id: int, public_id: UUID) -> Appointment:
        statement = select(Appointment).where(Appointment.public_id == public_id, Appointment.organization_id == organization_id)
        if principal.site_scope is not None:
            statement = statement.where(Appointment.location_id == principal.site_scope)
        if principal.active_role_code == "PATIENT":
            statement = statement.join(PatientAccountLink, PatientAccountLink.patient_id == Appointment.patient_id).where(
                PatientAccountLink.user_id == principal.user_id,
                PatientAccountLink.status == "ACTIVE",
            )
        row = db.scalar(statement)
        if row is None:
            raise OutOfScope()      # C09.1 Q09: the requested identifier is the target, unknown or foreign alike
        return row

    @staticmethod
    def reconciliation_issues(db: DbSession) -> list[str]:
        """Report projection drift without repairing or mutating it."""

        issues: list[str] = []
        occupancies = list(db.scalars(select(ResourceOccupancy)))
        by_appointment = {row.appointment_id: row for row in occupancies if row.appointment_id is not None}
        by_block = {row.schedule_block_id: row for row in occupancies if row.schedule_block_id is not None}
        for row in db.scalars(select(Appointment)):
            occupancy = by_appointment.get(row.id)
            expected_active = row.status in {"BOOKED", "CHECKED_IN", "FULFILLED"}
            if occupancy is None or (
                occupancy.practitioner_id,
                occupancy.room_id,
                occupancy.starts_at,
                occupancy.ends_at,
                occupancy.active,
            ) != (
                row.practitioner_id,
                row.room_id,
                row.occupancy_starts_at,
                row.occupancy_ends_at,
                expected_active,
            ):
                issues.append(f"appointment:{row.public_id}")
        for row in db.scalars(select(ScheduleBlock)):
            occupancy = by_block.get(row.id)
            if occupancy is None or (
                occupancy.practitioner_id,
                occupancy.room_id,
                occupancy.starts_at,
                occupancy.ends_at,
                occupancy.active,
            ) != (row.practitioner_id, row.room_id, row.starts_at, row.ends_at, row.status == "ACTIVE"):
                issues.append(f"schedule-block:{row.public_id}")
        return sorted(issues)

    def _locked_appointment(self, db, principal, public_id) -> Appointment:
        organization_id = self._organization(principal)
        statement = select(Appointment).where(Appointment.public_id == public_id, Appointment.organization_id == organization_id).with_for_update()
        if principal.site_scope is not None:
            statement = statement.where(Appointment.location_id == principal.site_scope)
        if principal.active_role_code == "PATIENT":
            statement = statement.join(PatientAccountLink, PatientAccountLink.patient_id == Appointment.patient_id).where(
                PatientAccountLink.user_id == principal.user_id,
                PatientAccountLink.status == "ACTIVE",
            )
        row = db.scalar(statement)
        if row is None:
            raise OutOfScope()      # C09.1 Q09: audited by the caller's _refusals wrapper
        return row

    def _product_events(self, db: DbSession, principal: Principal, row: Appointment, event_type: str, request_id: str | None) -> None:
        """Patient and practitioner events as before; C03.1 F26: a change made by the Patient from the portal also
        informs the site Reception (RECEPTION scope). Reception's own actions never notify Reception (the author)."""
        if self.outbox is None:
            return
        self.outbox.appointment_event(db, row, event_type, request_id=request_id)
        if principal.active_role_code == "PATIENT":
            self.outbox.appointment_event(db, row, event_type, request_id=request_id, recipient_scope="RECEPTION")

    @staticmethod
    def _patient_reason(principal: Principal, reason_code: str) -> None:
        """C04.1 F08: a closed reason for a Patient change; staff reasons follow their own rules."""
        if principal.active_role_code == "PATIENT" and reason_code not in PATIENT_CHANGE_REASONS:
            raise ReasonNotAllowedError()

    def patient_change_window(self, row: Appointment) -> dict[str, object] | None:
        """C10.2 A: what the Patient read model reports for a BOOKED visit, evaluated now on the injected clock (the same
        predicate as the commands). `closes_at` is the last instant at which the window is still open; `evaluated_at` is
        the server instant of this answer, so a client can derive the remaining time without reading its own clock."""
        if row.status != "BOOKED":
            return None
        now = self.clock.now()
        return {"open": patient_change_open(row.starts_at, now), "closes_at": patient_change_closes_at(row.starts_at).isoformat(),
                "evaluated_at": now.isoformat()}

    def _patient_change_window(self, principal: Principal, row: Appointment) -> None:
        if principal.active_role_code == "PATIENT":
            if not patient_change_open(row.starts_at, self.clock.now()):
                raise BookingWindowClosedError()
        elif principal.active_role_code != "RECEPTION":
            raise ForbiddenError()

    def _candidate(self, db, principal, service_public_id, location_public_id, local_day, starts_at, practitioner_public_id, slot_id, timezone_name, exclude_appointment_id=None) -> ComputedSlot:
        slots = self.scheduling.compute_slots(
            db,
            principal,
            service_public_id=service_public_id,
            location_public_id=location_public_id,
            date_from=local_day,
            date_to=local_day,
            practitioner_public_id=practitioner_public_id,
            timezone_name=timezone_name,
            limit=10000,
            exclude_appointment_id=exclude_appointment_id,
        )
        matches = [row for row in slots if row.starts_at == starts_at and (slot_id is None or row.slot_id == slot_id)]
        if not matches:
            raise SlotAlreadyBookedError()
        return matches[0]

    @staticmethod
    def _lock_eligibility_rows(db, service_id, practitioner_id, location_id, starts_at) -> None:
        db.execute(select(PractitionerService.id).where(PractitionerService.practitioner_id == practitioner_id, PractitionerService.healthcare_service_id == service_id, or_(PractitionerService.location_id.is_(None), PractitionerService.location_id == location_id)).with_for_update(read=True)).all()
        db.execute(select(ProfessionalCredential.id).where(ProfessionalCredential.practitioner_id == practitioner_id).with_for_update(read=True)).all()

    def _history(self, row, principal, event_code, reason_code, before, after) -> AppointmentHistory:
        return AppointmentHistory(
            appointment_id=row.id,
            sequence=row.version,
            event_code=event_code,
            actor_user_id=principal.user_id,
            occurred_at=self.clock.now(),
            reason_code=reason_code,
            before_json=before,
            after_json=after,
        )

    @staticmethod
    def late_status(db: DbSession, row: Appointment) -> bool | None:
        """Derive lateness from the immutable check-in history; never persist it as state."""
        if row.status not in {"CHECKED_IN", "FULFILLED"}:
            return None
        checked_in_at = db.scalar(
            select(AppointmentHistory.occurred_at).where(
                AppointmentHistory.appointment_id == row.id,
                AppointmentHistory.event_code == "CHECKED_IN",
            ).order_by(AppointmentHistory.sequence.desc()).limit(1)  # ADR-044 D4: the latest check-in
        )
        if checked_in_at is None:
            return None
        return checked_in_at > row.starts_at + timedelta(minutes=10)

    def _audit(self, db, principal, event_code, target_public_id, request_id, reason_code=None) -> None:
        metadata = {"reason_code": reason_code} if reason_code else {}
        self.audit.append(db, event_code=event_code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="Appointment", target_public_id=target_public_id, request_id=request_id, metadata=metadata)

    @staticmethod
    def snapshot(row: Appointment) -> dict[str, object]:
        return {
            "public_id": str(row.public_id),
            "status": row.status,
            "starts_at": row.starts_at.isoformat(),
            "ends_at": row.ends_at.isoformat(),
            "practitioner_id": row.practitioner_id,
            "room_id": row.room_id,
            "version": row.version,
        }

    @staticmethod
    def _is_overlap(exc: IntegrityError) -> bool:
        constraint = getattr(getattr(exc, "orig", None), "diag", None)
        return getattr(constraint, "constraint_name", None) in {
            "ex_resource_occupancy_practitioner",
            "ex_resource_occupancy_room",
        }
