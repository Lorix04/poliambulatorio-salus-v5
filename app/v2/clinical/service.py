"""Transactional Encounter coordinator and relationship-aware access policy."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session as DbSession, aliased

from app.v2.appointments.models import Appointment
from app.v2.appointments.service import AppointmentService
from app.v2.authorization.service import Principal
from app.v2.clinical.care_relationships import CareRelationshipService, relationship_scope
from app.v2.clinical.catalogs import check_observation
from app.v2.clinical.models import (
    AssertionAssessment,
    Allergy,
    CareRelationship,
    Encounter,
    EncounterParticipant,
    MedicationStatement,
    Observation,
    Problem,
)
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ReasonNotAllowedError, ResourceNotFoundError
from app.v2.identity.models import Role, UserRole
from app.v2.organization.models import (
    ClinicalCode,
    HealthcareService,
    Location,
    Patient,
    Practitioner,
    PractitionerService,
    ProfessionalCredential,
    StaffMember,
)
from app.v2.shared.clock import Clock
from app.v2.shared.idempotency import IdempotencyGuard, IdempotencyRequest
from app.v2.shared.lock_wait import bounded_lock_waits, same_key_in_progress



def _audit_denied_read(audit, db: DbSession, principal: Principal, target_type: str, public_id: UUID, request_id: str | None) -> None:
    """Lotto 4 / L2-BL-03: a refused dossier or encounter read is audited (care-relationship-policy.md:55) in its own
    transaction, with constant metadata and the requested identifier only: no clinical content, and the same 404 and
    the same record whether the target exists elsewhere or not at all (no existence oracle)."""
    with db.begin():
        audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                     actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                     target_type=target_type, target_public_id=public_id, request_id=request_id,
                     metadata={"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})


class _NurseWriteOutOfScope(ResourceNotFoundError):
    """C06.1 BQ-08: a Nurse clinical write refused by authorization (no assignment, no valid relationship of the responsible
    Doctor, inactive practitioner, encounter or record not visible). Same public 404 as ResourceNotFoundError; raised only by
    the authorization checks, so an unknown clinical code, a replay or a state conflict is never audited as a denial."""


class _NurseWriteForbidden(ForbiddenError):
    """C06.1 BQ-08: a Nurse clinical write refused by role (PD-10 assertion creation, another author's observation).
    Same public 403 as ForbiddenError."""


def _audit_denied_write(audit, db: DbSession, principal: Principal, refusal: Exception, permission_code: str, target_type: str,
                        public_id: UUID, request_id: str | None) -> None:
    """C06.1 BQ-08 (audit-policy.md:38): a refused Nurse clinical write is ACCESS_DENIED, written in its own transaction
    after the write rolled back (so the event survives it), once per request, with constant metadata and the requested
    identifier only: no clinical value or body, the same record whether the target exists or not (no existence oracle)."""
    metadata = {"permission_code": permission_code}
    if isinstance(refusal, _NurseWriteOutOfScope):
        metadata["reason_code"] = "OUT_OF_SCOPE"
    with db.begin():
        audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                     actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                     target_type=target_type, target_public_id=public_id, request_id=request_id, metadata=metadata)

# ADR-044 D1: closed administrative reasons of a check-in rectification (never free text in history or audit).
# C05.2 ADR-048 §3: closed lists for the assertion lifecycle. QA/demo placeholders PENDING professional validation
# (C05_2_CLINICAL_VALIDATION_MATRIX.md M2, M3); the EIE reasons are those of ADR-047.
ASSERTION_VERIFICATION_METHODS = frozenset({"CLINICAL_HISTORY_REVIEW", "PATIENT_CONFIRMATION", "DOCUMENT_REVIEW"})
ASSERTION_CORRECTION_REASONS = frozenset({"TRANSCRIPTION_ERROR"})
ASSERTION_EIE_REASONS = frozenset({"WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD"})
# kind -> (model, assessment kind, status column, resolved status, resolution date column, start column, replaces column,
#          assessment target column, assessment replacement column, correctable content fields)
ASSERTION_KINDS = {
    "allergies": (Allergy, "ALLERGY", "clinical_status", "RESOLVED", None, None, "replaces_allergy_id", "allergy_id", "replacement_allergy_id", ("assertion", "note")),
    "problems": (Problem, "PROBLEM", "status", "RESOLVED", "resolved_at", "onset_at", "replaces_problem_id", "problem_id", "replacement_problem_id", ("onset_at", "note")),
    "medications": (MedicationStatement, "MEDICATION", "status", "COMPLETED", "ended_at", "started_at", "replaces_medication_statement_id",
                    "medication_statement_id", "replacement_medication_statement_id", ("dosage_text", "started_at")),
}
ASSERTION_AUDIT_CODES = {"CONFIRMED": "ASSERTION_VERIFIED", "REFUTED": "ASSERTION_REFUTED", "CORRECT": "ASSERTION_CORRECTED",
                         "ENTER_IN_ERROR": "ASSERTION_ENTERED_IN_ERROR", "RESOLVE": "ASSERTION_RESOLVED"}

RECTIFICATION_REASONS = frozenset({
    "WRONG_APPOINTMENT_SELECTED", "WRONG_PATIENT_IDENTIFIED", "PATIENT_NOT_PRESENT", "DUPLICATE_ARRIVAL_REGISTRATION",
})


def _lock_responsible_staff(db, practitioner_id) -> None:
    """C07 F42: the StaffMember of the responsible practitioner FOR SHARE, taken right after the practitioner row (lock order
    of a Nurse write: encounter, relationships, practitioner, staff member). A staff deactivation (lifecycle: advisory keys,
    then the staff row FOR UPDATE, never an encounter or a practitioner row) either waits for the write or is seen by the
    fresh re-check that follows. Locks only the staff_members row; nothing is changed on it."""
    db.execute(select(StaffMember.id).where(StaffMember.id == select(Practitioner.staff_member_id).where(
        Practitioner.id == practitioner_id).scalar_subquery()).with_for_update(read=True)).all()


class EncounterService:
    def __init__(self, clock: Clock, audit: AuditWriter, appointments: AppointmentService, relationships: CareRelationshipService) -> None:
        self.clock = clock; self.audit = audit; self.appointments = appointments; self.relationships = relationships

    def check_in(self, db: DbSession, principal: Principal, *, appointment_public_id: UUID, expected_version: int, request_id: str | None) -> tuple[Appointment, Encounter]:
        if principal.active_role_code != "RECEPTION" or principal.organization_id is None:
            raise ForbiddenError()
        with db.begin():
            appointment = db.scalar(select(Appointment).where(Appointment.public_id == appointment_public_id, Appointment.organization_id == principal.organization_id).with_for_update())
            if appointment is None or (principal.location_id is not None and appointment.location_id != principal.location_id):
                raise ResourceNotFoundError()
            if appointment.version != expected_version:
                raise PreconditionFailedError()
            if appointment.status != "BOOKED":
                raise InvalidStateError()
            # C03-F08/F09: arrival is registered only on the local visit day (ACTIVE_CARE "nasce al check-in",
            # care-relationship-policy.md:31; before the visit only PRE_VISIT applies) and only for an ACTIVE patient.
            zone = ZoneInfo("Europe/Rome")
            if appointment.starts_at.astimezone(zone).date() != self.clock.now().astimezone(zone).date():
                raise InvalidStateError()
            patient_status = db.scalar(
                select(Patient.status).where(Patient.id == appointment.patient_id).with_for_update(read=True)
            )
            if patient_status != "ACTIVE":
                raise InvalidStateError()
            practitioner = db.scalar(
                select(Practitioner)
                .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
                .where(
                    Practitioner.id == appointment.practitioner_id,
                    Practitioner.status == "ACTIVE",
                    StaffMember.organization_id == appointment.organization_id,
                    StaffMember.status == "ACTIVE",
                )
                .with_for_update()
            )
            service = db.get(HealthcareService, appointment.healthcare_service_id, with_for_update=True)
            now = self.clock.now()
            local_day = now.astimezone(ZoneInfo("Europe/Rome")).date()
            practitioner_service = db.scalar(
                select(PractitionerService.id).where(
                    PractitionerService.practitioner_id == appointment.practitioner_id,
                    PractitionerService.healthcare_service_id == appointment.healthcare_service_id,
                    or_(
                        PractitionerService.location_id.is_(None),
                        PractitionerService.location_id == appointment.location_id,
                    ),
                    PractitionerService.status == "ACTIVE",
                    or_(
                        PractitionerService.valid_from.is_(None),
                        PractitionerService.valid_from <= now,
                    ),
                    or_(
                        PractitionerService.valid_until.is_(None),
                        now < PractitionerService.valid_until,
                    ),
                )
            )
            credential = db.scalar(
                select(ProfessionalCredential.id).where(
                    ProfessionalCredential.practitioner_id == appointment.practitioner_id,
                    ProfessionalCredential.status == "VALID",
                    ProfessionalCredential.verified_at.is_not(None),
                    ProfessionalCredential.valid_from <= local_day,
                    local_day <= ProfessionalCredential.valid_until,
                )
            )
            if (
                practitioner is None
                or service is None
                or service.organization_id != appointment.organization_id
                or service.status != "ACTIVE"
                or practitioner_service is None
                or credential is None
            ):
                raise InvalidStateError()
            # ADR-044 D4: a CANCELLED encounter (rectified check-in) is history; any other encounter blocks a check-in.
            if db.scalar(select(Encounter.id).where(Encounter.appointment_id == appointment.id, Encounter.status != "CANCELLED")) is not None:
                raise InvalidStateError()
            before = self.appointments.snapshot(appointment)
            encounter = Encounter(organization_id=appointment.organization_id, location_id=appointment.location_id, appointment_id=appointment.id, patient_id=appointment.patient_id, responsible_practitioner_id=appointment.practitioner_id, status="PLANNED", version=1, created_at=now, updated_at=now)
            db.add(encounter); db.flush()
            db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=practitioner.staff_member_id, role_code="RESPONSIBLE_DOCTOR", task_scope="ENCOUNTER", status="ACTIVE", started_at=now, version=1))
            self.relationships.on_check_in(db, appointment, encounter.id, principal)
            appointment.status = "CHECKED_IN"; appointment.version += 1; appointment.updated_at = now
            db.flush()
            db.add(self.appointments._history(appointment, principal, "CHECKED_IN", None, before, self.appointments.snapshot(appointment)))
            self.appointments._audit(db, principal, "PATIENT_CHECKED_IN", appointment.public_id, request_id)
            self._audit(db, principal, "ENCOUNTER_CREATED", encounter.public_id, request_id)
        return appointment, encounter

    def list(self, db: DbSession, principal: Principal, *, page: int, page_size: int, local_date: date | None = None,
             statuses: tuple[str, ...] | None = None, location_public_id: UUID | None = None, order: str = "created",
             timezone_name: str = "Europe/Rome") -> tuple[list[Encounter], int]:
        """C05.1 FE-69: optional worklist filters applied in SQL AFTER the authorization filters of _visible_statement and
        BEFORE counting/paginating, so counts and pages never include (or reveal) encounters the caller cannot see.
        local_date is the organization's local day [00:00, 24:00) (DST-aware); location_public_id only narrows."""
        statement = self._visible_statement(db, principal)
        if local_date is not None or order != "created":
            statement = statement.join(Appointment, Appointment.id == Encounter.appointment_id)
        if local_date is not None:
            zone = ZoneInfo(timezone_name)
            day_start = datetime.combine(local_date, time.min, zone).astimezone(UTC)
            day_end = datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC)
            statement = statement.where(Appointment.starts_at >= day_start, Appointment.starts_at < day_end)
        if statuses:
            statement = statement.where(Encounter.status.in_(statuses))
        if location_public_id is not None:
            statement = statement.where(Encounter.location_id == select(Location.id).where(
                Location.public_id == location_public_id, Location.organization_id == principal.organization_id).scalar_subquery())
        total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        ordering = {
            "created": (Encounter.created_at, Encounter.public_id),
            "starts_at": (Appointment.starts_at, Encounter.public_id),
            "-starts_at": (Appointment.starts_at.desc(), Encounter.public_id.desc()),
        }[order]
        return list(db.scalars(statement.order_by(*ordering).offset((page - 1) * page_size).limit(page_size))), total

    def read(self, db: DbSession, principal: Principal, public_id: UUID, *, request_id: str | None) -> Encounter:
        try:
            return self._read(db, principal, public_id, request_id=request_id)
        except ResourceNotFoundError:
            _audit_denied_read(self.audit, db, principal, "Encounter", public_id, request_id)
            raise

    def _read(self, db: DbSession, principal: Principal, public_id: UUID, *, request_id: str | None) -> Encounter:
        with db.begin():
            row = db.scalar(self._visible_statement(db, principal).where(Encounter.public_id == public_id))
            if row is None:
                raise ResourceNotFoundError()
            self._audit(db, principal, "DOSSIER_READ", row.public_id, request_id)
        return row

    def start(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, request_id: str | None) -> Encounter:
        with db.begin():
            row = self._locked_visible(db, principal, public_id)
            if row.version != expected_version: raise PreconditionFailedError()
            if row.status != "PLANNED" or not self._can_manage(db, principal, row, allow_nurse=True): raise InvalidStateError()
            if principal.active_role_code == "NURSE":
                # C06.1 PD-06: the same lock order as a Nurse clinical write (encounter, relationships FOR SHARE, responsible
                # practitioner FOR SHARE) and a fresh re-check, so a concurrent revocation or deactivation either waits for
                # this start or is seen by it (masked 404). Narrows access only; nothing is changed on them.
                db.execute(select(CareRelationship.id).where(CareRelationship.encounter_id == row.id, CareRelationship.status == "ACTIVE")
                           .order_by(CareRelationship.id).with_for_update(read=True)).all()
                db.execute(select(Practitioner.id).where(Practitioner.id == row.responsible_practitioner_id).with_for_update(read=True)).all()
                _lock_responsible_staff(db, row.responsible_practitioner_id)
                if db.scalar(select(Encounter.id).where(Encounter.id == row.id, self.nurse_relationship_valid(principal))) is None: raise ResourceNotFoundError()
                # C06.1 review C061-SEC-01: the visibility of the locked row was evaluated on the snapshot taken before the lock
                # wait, and end_participation locks the encounter without updating it; the full visibility (own ACTIVE
                # assignment included, the explicit enabling of PD-06) is checked again in a new statement.
                if db.scalar(self._visible_statement(db, principal).where(Encounter.id == row.id).with_only_columns(Encounter.id)) is None: raise ResourceNotFoundError()
            if "encounter.manage" not in self.relationships.effective_capabilities(db, patient_id=row.patient_id, practitioner_id=row.responsible_practitioner_id): raise ResourceNotFoundError()
            row.status = "IN_PROGRESS"; row.started_at = self.clock.now(); row.updated_at = row.started_at; row.version += 1
            self._audit(db, principal, "ENCOUNTER_STARTED", row.public_id, request_id)
        return row

    def complete(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, request_id: str | None) -> tuple[Encounter, Appointment]:
        with db.begin():
            row = self._locked_visible(db, principal, public_id)
            if row.version != expected_version: raise PreconditionFailedError()
            if row.status != "IN_PROGRESS" or not self._can_manage(db, principal, row, allow_nurse=False): raise InvalidStateError()
            appointment = db.get(Appointment, row.appointment_id, with_for_update=True)
            if appointment is None or appointment.status != "CHECKED_IN": raise InvalidStateError()
            now = self.clock.now(); before = self.appointments.snapshot(appointment)
            row.status = "COMPLETED"; row.completed_at = now; row.updated_at = now; row.version += 1
            appointment.status = "FULFILLED"; appointment.updated_at = now; appointment.version += 1
            for participant in db.scalars(select(EncounterParticipant).where(EncounterParticipant.encounter_id == row.id, EncounterParticipant.status == "ACTIVE").with_for_update()):
                participant.status = "ENDED"; participant.ended_at = now; participant.version += 1
            self.relationships.on_complete(db, appointment, row.id, principal)
            db.add(self.appointments._history(appointment, principal, "FULFILLED", None, before, self.appointments.snapshot(appointment)))
            self._audit(db, principal, "ENCOUNTER_COMPLETED", row.public_id, request_id)
        return row, appointment

    def entered_in_error(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> tuple[Encounter, Appointment]:
        # ADR-037: ordinary invalidation is reserved to the responsible Doctor (no Nurse, no Health Manager).
        if principal.active_role_code != "DOCTOR": raise ForbiddenError()
        with db.begin():
            row = self._locked_visible(db, principal, public_id)
            if row.version != expected_version: raise PreconditionFailedError()
            if row.status not in {"PLANNED", "IN_PROGRESS"} or not self._can_manage(db, principal, row, allow_nurse=False): raise InvalidStateError()
            if "encounter.manage" not in self.relationships.effective_capabilities(db, patient_id=row.patient_id, practitioner_id=row.responsible_practitioner_id): raise ResourceNotFoundError()
            if self._has_finalized_report(db, row.id): raise InvalidStateError()
            appointment = db.get(Appointment, row.appointment_id, with_for_update=True)
            now = self.clock.now(); row.status = "ENTERED_IN_ERROR"; row.entered_in_error_at = now; row.error_reason_code = reason_code; row.updated_at = now; row.version += 1
            for participant in db.scalars(select(EncounterParticipant).where(EncounterParticipant.encounter_id == row.id, EncounterParticipant.status == "ACTIVE").with_for_update()):
                participant.status = "ENDED"; participant.ended_at = now; participant.version += 1
            self.relationships.revoke_for_appointment(db, appointment.id, principal, "ENCOUNTER_ENTERED_IN_ERROR")
            # ADR-037 (C01.2 final): a started visit is not an annulment; the appointment keeps CHECKED_IN, its occupancy
            # and history. Only a never-started encounter cancels it (pre-existing behaviour, CHECKED_IN->CANCELLED).
            if appointment.status == "CHECKED_IN" and row.started_at is None:
                before = self.appointments.snapshot(appointment); appointment.status = "CANCELLED"; appointment.cancelled_at = now; appointment.updated_at = now; appointment.version += 1
                db.add(self.appointments._history(appointment, principal, "CANCELLED", reason_code, before, self.appointments.snapshot(appointment)))
                # C05.1 ARC-15c (user decision §7): the same administrative trail as any cancellation, atomic with the
                # invalidation: audit APPOINTMENT_CANCELLED with an administrative reason (never the clinical one) and a
                # product event for the Patient only (the Doctor is the author). One logical event per appointment version
                # (uq_outbox_events_logical_event); a repeated command is refused (masked 404 / If-Match) before reaching this point.
                self.appointments._audit(db, principal, "APPOINTMENT_CANCELLED", appointment.public_id, request_id, "ENCOUNTER_ENTERED_IN_ERROR")
                if self.appointments.outbox is not None:
                    self.appointments.outbox.appointment_event(db, appointment, "APPOINTMENT_CANCELLED", request_id=request_id, recipient_scope="PATIENT")
            elif appointment.status == "CHECKED_IN" and self.appointments.outbox is not None:
                # C03.1 F26: the started visit now needs a Reception administrative closure (ADR-043 D3). The event
                # carries no clinical reason; the worker skips it if the closure happened before processing.
                self.appointments.outbox.appointment_event(db, appointment, "APPOINTMENT_CLOSURE_REQUIRED", request_id=request_id,
                                                           recipient_scope="RECEPTION")
            self._audit(db, principal, "ENCOUNTER_ENTERED_IN_ERROR", row.public_id, request_id, reason_code)
        return row, appointment

    def rectify_check_in(self, db: DbSession, principal: Principal, *, appointment_public_id: UUID, expected_version: int,
                         patient_public_id: UUID, reason_code: str, request_id: str | None) -> Appointment:
        """ADR-044: Reception rectifies a check-in registered by mistake before the visit starts. The PLANNED encounter
        becomes CANCELLED (never ENTERED_IN_ERROR, the Doctor's clinical invalidation), the relationships created by the
        check-in are revoked and the appointment returns to BOOKED with its slot. Not the clinical invalidation endpoint."""
        if principal.active_role_code != "RECEPTION" or principal.organization_id is None:
            raise ForbiddenError()
        if reason_code not in RECTIFICATION_REASONS:
            raise InvalidStateError()
        with db.begin():
            # Scope first (404 before any state answer), ids only without locks, then Encounter -> Appointment locks.
            target = db.execute(select(Appointment.id, Appointment.location_id).where(
                Appointment.public_id == appointment_public_id, Appointment.organization_id == principal.organization_id)).first()
            if target is None or (principal.location_id is not None and target.location_id != principal.location_id):
                raise ResourceNotFoundError()
            encounter_id = db.scalar(select(Encounter.id).where(Encounter.appointment_id == target.id, Encounter.status != "CANCELLED"))
            encounter = None if encounter_id is None else db.scalar(
                select(Encounter).where(Encounter.id == encounter_id).with_for_update().execution_options(populate_existing=True))
            appointment = db.scalar(select(Appointment).where(Appointment.id == target.id).with_for_update()
                                    .execution_options(populate_existing=True))
            if appointment.version != expected_version:
                raise PreconditionFailedError()
            bound_patient = db.scalar(select(Patient.public_id).where(Patient.id == appointment.patient_id))
            if appointment.status != "CHECKED_IN" or encounter is None or bound_patient != patient_public_id:
                raise InvalidStateError()
            if self._rectification_blockers(db, encounter, appointment):
                raise InvalidStateError()
            now = self.clock.now(); before = self.appointments.snapshot(appointment)
            encounter.status = "CANCELLED"; encounter.cancelled_at = now; encounter.cancellation_reason_code = reason_code
            encounter.updated_at = now; encounter.version += 1
            for participant in db.scalars(select(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id, EncounterParticipant.status == "ACTIVE").with_for_update()):
                participant.status = "ENDED"; participant.ended_at = now; participant.version += 1
            self.relationships.on_check_in_rectified(db, appointment, encounter.id, principal)
            appointment.status = "BOOKED"; appointment.version += 1; appointment.updated_at = now
            db.flush()
            db.add(self.appointments._history(appointment, principal, "CHECK_IN_RECTIFIED", reason_code, before, self.appointments.snapshot(appointment)))
            self.appointments._audit(db, principal, "APPOINTMENT_CHECK_IN_RECTIFIED", appointment.public_id, request_id, reason_code)
            self._audit(db, principal, "ENCOUNTER_CANCELLED", encounter.public_id, request_id, reason_code)
        return appointment

    def _rectification_blockers(self, db: DbSession, encounter: Encounter, appointment: Appointment) -> bool:
        """ADR-044 D2, evaluated under the Encounter and Appointment locks. True when the rectification must be refused."""
        from app.v2.documents.models import Document, DocumentLink  # local imports: reports and documents depend on clinical
        from app.v2.reports.models import Report, ReportVersion

        zone = ZoneInfo("Europe/Rome")
        if appointment.starts_at.astimezone(zone).date() != self.clock.now().astimezone(zone).date():
            return True
        if (encounter.appointment_id != appointment.id or encounter.status != "PLANNED" or encounter.started_at is not None
                or encounter.version != 1):
            return True
        if db.scalar(select(EncounterParticipant.id).where(EncounterParticipant.encounter_id == encounter.id,
                                                           EncounterParticipant.role_code == "NURSE").limit(1)) is not None:
            return True
        for model in (Observation, Allergy, MedicationStatement, Problem, Report, DocumentLink):
            if db.scalar(select(model.id).where(model.encounter_id == encounter.id).limit(1)) is not None:
                return True
        # Clinical review R2: a report of this patient written or changed since the check-in is clinical activity that the
        # ACTIVE_CARE of this check-in may have enabled (patient-level dossier.read): the Doctor's path stays (ADR-037).
        if db.scalar(select(Report.id).where(Report.patient_id == appointment.patient_id,
                                             Report.updated_at >= encounter.created_at).limit(1)) is not None:
            return True
        # Clinical review CS-F1: a clinical document attached since the check-in to any Encounter or ReportVersion of the
        # patient (an upload never changes Report.updated_at) is clinical activity of the same kind.
        patient_encounters = select(Encounter.id).where(Encounter.patient_id == appointment.patient_id)
        patient_versions = select(ReportVersion.id).join(Report, Report.id == ReportVersion.report_id).where(
            Report.patient_id == appointment.patient_id)
        attached = select(DocumentLink.id).join(Document, Document.id == DocumentLink.document_id).where(
            Document.created_at >= encounter.created_at,
            or_(DocumentLink.encounter_id.in_(patient_encounters), DocumentLink.report_version_id.in_(patient_versions)))
        if db.scalar(attached.limit(1)) is not None:
            return True
        # Precondition 7: only the relationships of this check-in may still be live for the appointment.
        foreign = select(CareRelationship.id).where(
            CareRelationship.appointment_id == appointment.id, CareRelationship.status == "ACTIVE",
            or_(CareRelationship.encounter_id.is_(None), CareRelationship.encounter_id != encounter.id,
                CareRelationship.source != "ENCOUNTER"))
        return db.scalar(foreign.limit(1)) is not None

    def _visible_statement(self, db: DbSession, principal: Principal, *, nurse_scopes: tuple[str, ...] | None = None):
        if principal.organization_id is None or principal.active_role_code not in {"DOCTOR", "NURSE"}: raise ForbiddenError()
        # ADR-044 D5: a CANCELLED encounter (rectified check-in) is never part of a clinical read.
        statement = select(Encounter).where(Encounter.organization_id == principal.organization_id, Encounter.status != "CANCELLED")
        if principal.location_id is not None: statement = statement.where(Encounter.location_id == principal.location_id)
        if principal.active_role_code == "DOCTOR":
            practitioner_id = self._practitioner_id(db, principal)
            relationship_is_valid = exists(
                select(CareRelationship.id).where(
                    CareRelationship.encounter_id == Encounter.id,
                    CareRelationship.status == "ACTIVE",
                    CareRelationship.scope.in_(("ACTIVE_CARE", "FOLLOW_UP", "LONGITUDINAL")),
                    CareRelationship.valid_from <= self.clock.now(),
                    CareRelationship.valid_until.is_(None)
                    | (self.clock.now() < CareRelationship.valid_until),
                )
            )
            statement = statement.where(
                Encounter.responsible_practitioner_id == practitioner_id,
                relationship_is_valid,
            )
        else:
            staff_id = self._staff_id(db, principal)
            assignment = select(EncounterParticipant.id).where(
                EncounterParticipant.encounter_id == Encounter.id,
                EncounterParticipant.staff_member_id == staff_id,
                EncounterParticipant.status == "ACTIVE",
            )
            if nurse_scopes is not None:  # Lotto 2 / MB-14: e.g. reports only through a CLINICAL_RECORD task
                assignment = assignment.where(EncounterParticipant.task_scope.in_(nurse_scopes))
            statement = statement.where(exists(assignment), Encounter.status.in_(("PLANNED", "IN_PROGRESS")),
                                        self.nurse_relationship_valid(principal))
        return statement

    def nurse_relationship_valid(self, principal: Principal):
        """C06-AUTH-01 (user decision PD-02): a Nurse operation derived from an assignment also needs a valid care
        relationship of the encounter's RESPONSIBLE Doctor bound to that encounter (the relationship kinds of the Doctor's
        own predicate above), resolved on the relationship's site snapshot (relationship_scope). Correlated on Encounter.
        A relationship of another encounter never counts; an assignment on another encounter keeps its own relationship."""
        now = self.clock.now()
        return exists(select(CareRelationship.id).where(
            CareRelationship.encounter_id == Encounter.id,
            CareRelationship.practitioner_id == Encounter.responsible_practitioner_id,
            CareRelationship.status == "ACTIVE",
            CareRelationship.scope.in_(("ACTIVE_CARE", "FOLLOW_UP", "LONGITUDINAL")),
            CareRelationship.valid_from <= now,
            CareRelationship.valid_until.is_(None) | (now < CareRelationship.valid_until),
            relationship_scope(principal.organization_id, principal.location_id),
            # C06 PD-02a (reviews R01 C06-SEC-01, R02-F6): valid only while the responsible practitioner is ACTIVE, as for
            # the Doctor (effective_capabilities). Narrows access only; deactivation does not revoke relationships.
            exists(select(Practitioner.id).where(Practitioner.id == CareRelationship.practitioner_id, Practitioner.status == "ACTIVE")),
            # C07 F42 (user approval 2026-12-14): and while the practitioner's StaffMember is ACTIVE (the relationship with
            # the organization, distinct from the professional state above). Narrows access only; nothing is revoked.
            exists(select(StaffMember.id).join(Practitioner, Practitioner.staff_member_id == StaffMember.id).where(
                Practitioner.id == CareRelationship.practitioner_id, StaffMember.status == "ACTIVE")),
        ))

    def _locked_visible(self, db, principal, public_id):
        row = db.scalar(self._visible_statement(db, principal).where(Encounter.public_id == public_id).with_for_update())
        if row is None: raise ResourceNotFoundError()
        return row

    @staticmethod
    def _has_finalized_report(db, encounter_id) -> bool:
        from app.v2.reports.models import Report  # local import: reports depends on clinical
        return db.scalar(select(Report.id).where(Report.encounter_id == encounter_id, Report.status.in_(("FINAL", "AMENDED"))).limit(1)) is not None

    def _can_manage(self, db, principal, row, *, allow_nurse):
        if principal.active_role_code == "DOCTOR": return row.responsible_practitioner_id == self._practitioner_id(db, principal)
        if allow_nurse and principal.active_role_code == "NURSE": return True
        return False

    @staticmethod
    def _staff_id(db, principal):
        value = db.scalar(select(StaffMember.id).where(StaffMember.user_id == principal.user_id, StaffMember.organization_id == principal.organization_id, StaffMember.status == "ACTIVE"))
        if value is None: raise ResourceNotFoundError()
        return value

    def _practitioner_id(self, db, principal):
        value = db.scalar(select(Practitioner.id).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(StaffMember.user_id == principal.user_id, StaffMember.organization_id == principal.organization_id, StaffMember.status == "ACTIVE", Practitioner.status == "ACTIVE"))
        if value is None: raise ResourceNotFoundError()
        return value

    def _audit(self, db, principal, code, public_id, request_id, reason=None):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="Encounter", target_public_id=public_id, request_id=request_id, metadata={"reason_code": reason} if reason else {})


class ClinicalRecordService:
    """Encounter-scoped structured clinical writes; no generic JSON document store."""

    def __init__(self, clock: Clock, audit: AuditWriter, encounters: EncounterService, relationships: CareRelationshipService) -> None:
        self.clock = clock
        self.audit = audit
        self.encounters = encounters
        self.relationships = relationships
        self.idempotency = IdempotencyGuard(clock)  # C05.1 FE-50

    def _replayed(self, db: DbSession, principal: Principal, model, public_id: UUID, encounter_public_id: UUID):
        """C05.1 FE-50: a replay is re-authorized like a read of the encounter; a result the caller can no longer see,
        or that does not belong to this encounter, is answered like an unknown id (masked 404)."""
        encounter = db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.public_id == encounter_public_id))
        row = None if encounter is None else db.scalar(select(model).where(model.public_id == public_id, model.encounter_id == encounter.id))
        if row is None:
            raise ResourceNotFoundError()
        return row

    def dossier(self, db: DbSession, principal: Principal, patient_public_id: UUID, *, request_id: str | None) -> dict[str, object]:
        if principal.organization_id is None or principal.active_role_code not in {"DOCTOR", "NURSE"}:
            raise ForbiddenError()
        try:
            return self._dossier(db, principal, patient_public_id, request_id=request_id)
        except ResourceNotFoundError:
            _audit_denied_read(self.audit, db, principal, "Patient", patient_public_id, request_id)
            raise

    def _dossier(self, db: DbSession, principal: Principal, patient_public_id: UUID, *, request_id: str | None) -> dict[str, object]:
        with db.begin():
            patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id, Patient.organization_id == principal.organization_id))
            capabilities = (
                frozenset()
                if patient is None
                else self._patient_read_capabilities(db, principal, patient.id)
            )
            if patient is None or not capabilities:
                raise ResourceNotFoundError()
            full_dossier = "dossier.read" in capabilities
            # Lotto 2 / SEC-04 (ADR-038): a NURSE task never opens the longitudinal dossier. Observations are limited to
            # the assigned encounters; allergies stay visible as clinical alerts; problems and medications only for a
            # CLINICAL_RECORD task (context of the task; since C06.1 PD-10 only the Doctor creates assertions).
            task_encounters = self._nurse_task_encounters(db, principal, patient.id) if principal.active_role_code == "NURSE" else None
            observation_query = select(Observation).where(Observation.patient_id == patient.id)
            if task_encounters is not None:
                observation_query = observation_query.where(Observation.encounter_id.in_(task_encounters))
            show_observations = full_dossier or "task.observations.read" in capabilities
            show_assertions = full_dossier or "task.assertions.read" in capabilities
            observations = [self.observation_dict(row, db, detail=full_dossier) for row in db.scalars(observation_query.order_by(Observation.effective_at.desc(), Observation.recorded_at.desc(), Observation.id.desc()))] if show_observations else []
            if principal.active_role_code == "DOCTOR" and observations:
                # C05 RV-SEC C05-S1: the encounter is named only when this doctor can see it (other sites, other doctors'
                # episodes stay anonymous); the Doctor UI only needs it for the encounter on screen.
                visible = {str(value) for value in db.scalars(self.encounters._visible_statement(db, principal)
                           .where(Encounter.patient_id == patient.id).with_only_columns(Encounter.public_id))}
                for item in observations:
                    if item["encounter_public_id"] not in visible:
                        item["encounter_public_id"] = None
            result = {
                "patient": {"public_id": str(patient.public_id), "first_name": patient.first_name, "last_name": patient.last_name, "date_of_birth": patient.date_of_birth.isoformat()},
                "observations": observations,
                "allergies": [self.assertion_dict(row, db, detail=full_dossier, viewer_user_id=principal.user_id) for row in db.scalars(select(Allergy).where(Allergy.patient_id == patient.id).order_by(Allergy.recorded_at.desc()))] if full_dossier or "alerts.read" in capabilities else [],
                "medications": [self.assertion_dict(row, db, detail=full_dossier, viewer_user_id=principal.user_id) for row in db.scalars(self._assertions(MedicationStatement, patient.id, current_only=not full_dossier))] if show_assertions else [],
                "problems": [self.assertion_dict(row, db, detail=full_dossier, viewer_user_id=principal.user_id) for row in db.scalars(self._assertions(Problem, patient.id, current_only=not full_dossier))] if show_assertions else [],
            }
            self._audit(db, principal, "DOSSIER_READ", patient.public_id, request_id, "Patient")
        return result

    def _assignment_encounter(self, db, principal, public_id):
        if principal.active_role_code != "DOCTOR":
            raise ForbiddenError()
        encounter = db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.public_id == public_id))
        if encounter is None:
            raise ResourceNotFoundError()
        if encounter.status not in {"PLANNED", "IN_PROGRESS"}:
            raise ForbiddenError()
        return encounter

    def _eligible_nurse(self, encounter):
        now = self.clock.now()
        return exists(
            select(UserRole.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                UserRole.user_id == StaffMember.user_id,
                UserRole.is_current.is_(True),
                UserRole.active.is_(True),
                Role.code == "NURSE",
                Role.active.is_(True),
                UserRole.organization_id == encounter.organization_id,
                or_(UserRole.location_id.is_(None), UserRole.location_id == encounter.location_id),
                or_(UserRole.valid_from.is_(None), UserRole.valid_from <= now),
                or_(UserRole.valid_until.is_(None), now < UserRole.valid_until),
            )
        )

    @staticmethod
    def _participant_page(db, statement, page, page_size):
        total = db.scalar(select(func.count()).select_from(statement.order_by(None).subquery()))
        rows = db.execute(statement.offset((page - 1) * page_size).limit(page_size)).all()
        return rows, total

    def nurse_options(self, db, principal, *, public_id, page, page_size):
        encounter = self._assignment_encounter(db, principal, public_id)
        already_assigned = exists(select(EncounterParticipant.id).where(
            EncounterParticipant.encounter_id == encounter.id,
            EncounterParticipant.staff_member_id == StaffMember.id,
            EncounterParticipant.status == "ACTIVE",
        ))
        statement = (
            select(StaffMember.public_id, StaffMember.first_name, StaffMember.last_name)
            .where(StaffMember.organization_id == encounter.organization_id,
                   StaffMember.status == "ACTIVE", self._eligible_nurse(encounter), ~already_assigned)
            .order_by(StaffMember.last_name, StaffMember.first_name, StaffMember.public_id)
        )
        rows, total = self._participant_page(db, statement, page, page_size)
        return [{"staff_public_id": str(row.public_id), "display_name": f"{row.first_name} {row.last_name}"} for row in rows], total

    def nurse_assignments(self, db, principal, *, public_id, page, page_size):
        encounter = self._assignment_encounter(db, principal, public_id)
        statement = (
            select(EncounterParticipant.public_id, EncounterParticipant.task_scope, EncounterParticipant.version,
                   StaffMember.first_name, StaffMember.last_name)
            .select_from(EncounterParticipant)
            .join(StaffMember, StaffMember.id == EncounterParticipant.staff_member_id)
            .where(EncounterParticipant.encounter_id == encounter.id,
                   EncounterParticipant.role_code == "NURSE", EncounterParticipant.status == "ACTIVE",
                   StaffMember.organization_id == encounter.organization_id)
            .order_by(StaffMember.last_name, StaffMember.first_name, EncounterParticipant.public_id)
        )
        rows, total = self._participant_page(db, statement, page, page_size)
        return [{"public_id": str(row.public_id), "display_name": f"{row.first_name} {row.last_name}",
                 "task_scope": row.task_scope, "version": row.version} for row in rows], total

    def assign_nurse(self, db: DbSession, principal: Principal, *, encounter_public_id: UUID, staff_public_id: UUID, task_scope: str, request_id: str | None, idempotency: IdempotencyRequest | None = None) -> EncounterParticipant:
        if task_scope not in {"VITAL_SIGNS", "CLINICAL_RECORD"}:
            raise InvalidStateError()
        with bounded_lock_waits(db), db.begin():
            db.connection()                          # begins here: a wait of the authorization guard is not a wait on the key
            with same_key_in_progress():
                stored = self.idempotency.claim(db, principal, idempotency, resource_type="EncounterParticipant")
            if stored is not None:
                return self._replayed(db, principal, EncounterParticipant, stored, encounter_public_id)
            encounter = self.encounters._locked_visible(db, principal, encounter_public_id)
            if principal.active_role_code != "DOCTOR" or not self.encounters._can_manage(db, principal, encounter, allow_nurse=False) or encounter.status not in {"PLANNED", "IN_PROGRESS"}:
                raise ForbiddenError()
            def eligible():   # built at every use: the role window is compared with the current clock
                return select(StaffMember).where(
                    StaffMember.public_id == staff_public_id,
                    StaffMember.organization_id == encounter.organization_id,
                    StaffMember.status == "ACTIVE",
                    self._eligible_nurse(encounter),
                )
            nurse = db.scalar(eligible())
            if nurse is None:
                raise ResourceNotFoundError()
            # R01-C (Nurse window): same lock order as a Nurse clinical write (encounter, practitioner, staff members by id), then
            # the current role of the Nurse, then the same checks again in new statements. A deactivation of the responsible
            # Doctor or of the Nurse, or a change of the Nurse's role, either waits for this assignment or is seen here (masked
            # 404). No new clinical rule: the checks are the ones above.
            db.execute(select(Practitioner.id).where(Practitioner.id == encounter.responsible_practitioner_id).with_for_update(read=True)).all()
            db.execute(select(StaffMember.id).where(or_(
                StaffMember.public_id == staff_public_id,
                StaffMember.id == select(Practitioner.staff_member_id).where(Practitioner.id == encounter.responsible_practitioner_id).scalar_subquery(),
            )).order_by(StaffMember.id).with_for_update(read=True)).all()
            db.execute(select(UserRole.id).where(UserRole.user_id == nurse.user_id, UserRole.is_current.is_(True)).with_for_update(read=True)).all()
            if db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.id == encounter.id).with_only_columns(Encounter.id)) is None:
                raise ResourceNotFoundError()
            staff = db.scalar(eligible().execution_options(populate_existing=True))
            if staff is None:
                raise ResourceNotFoundError()
            now = self.clock.now()
            row = EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff.id, role_code="NURSE", task_scope=task_scope, status="ACTIVE", started_at=now, version=1)
            db.add(row); db.flush()
            self._audit(db, principal, "ENCOUNTER_PARTICIPANT_ASSIGNED", encounter.public_id, request_id, "Encounter")
            self.idempotency.complete(db, principal, idempotency, resource_type="EncounterParticipant", public_id=row.public_id)
        return row

    def end_participation(self, db: DbSession, principal: Principal, *, participant_public_id: UUID, expected_version: int, request_id: str | None) -> EncounterParticipant:
        # C05 RV-SEC C05-S3: a DOCTOR command; any other role is refused before the lookup (no existence oracle).
        if principal.active_role_code != "DOCTOR":
            raise ForbiddenError()
        with db.begin():
            statement = select(EncounterParticipant.encounter_id).join(Encounter, Encounter.id == EncounterParticipant.encounter_id).where(
                EncounterParticipant.public_id == participant_public_id, Encounter.organization_id == principal.organization_id,
            )
            if principal.location_id is not None:
                statement = statement.where(Encounter.location_id == principal.location_id)
            encounter_id = db.scalar(statement)
            if encounter_id is None:
                raise ResourceNotFoundError()
            # Lock order encounter -> participant, as in entered_in_error/complete (C01.2: deadlock reproduced otherwise).
            encounter = db.scalar(select(Encounter).where(Encounter.id == encounter_id).with_for_update())
            row = db.scalar(select(EncounterParticipant).where(EncounterParticipant.public_id == participant_public_id).with_for_update())
            if encounter is None or row is None:
                raise ResourceNotFoundError()
            # C05 SEC-F5 (permission-matrix 403/404): an encounter this doctor cannot see is answered like an unknown id,
            # with the same relationship re-check as assign_nurse (the participant UUID is no existence oracle).
            if principal.active_role_code == "DOCTOR" and db.scalar(
                    self.encounters._visible_statement(db, principal).where(Encounter.id == encounter.id).with_only_columns(Encounter.id)) is None:
                raise ResourceNotFoundError()
            if principal.active_role_code != "DOCTOR" or not self.encounters._can_manage(db, principal, encounter, allow_nurse=False):
                raise ForbiddenError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "ACTIVE" or row.role_code != "NURSE":
                raise InvalidStateError()
            row.status = "ENDED"; row.ended_at = self.clock.now(); row.version += 1
            self._audit(db, principal, "ENCOUNTER_PARTICIPANT_ENDED", encounter.public_id, request_id, "Encounter")
        return row

    def create_observation(self, db: DbSession, principal: Principal, *, encounter_public_id: UUID, request_id=None, **values) -> Observation:
        try:
            return self._create_observation(db, principal, encounter_public_id=encounter_public_id, request_id=request_id, **values)
        except (_NurseWriteOutOfScope, _NurseWriteForbidden) as refusal:
            _audit_denied_write(self.audit, db, principal, refusal, "clinical.observation.create", "Encounter", encounter_public_id, request_id)
            raise

    def _create_observation(self, db: DbSession, principal: Principal, *, encounter_public_id: UUID, clinical_code_public_id: UUID, value_type: str, value_numeric=None, value_text=None, value_boolean=None, unit_code=None, reference_low=None, reference_high=None, effective_at=None, status="FINAL", request_id=None, idempotency: IdempotencyRequest | None = None) -> Observation:
        with db.begin():
            stored = self.idempotency.claim(db, principal, idempotency, resource_type="Observation")
            if stored is not None:
                return self._replayed(db, principal, Observation, stored, encounter_public_id)
            encounter, staff = self._write_context(db, principal, encounter_public_id, action="OBSERVATION")
            code = self._code(db, clinical_code_public_id, principal.organization_id)
            check_observation(db, organization_id=encounter.organization_id, clinical_code_id=code.id, value_type=value_type, unit_code=unit_code)
            now = self.clock.now()
            row = Observation(encounter_id=encounter.id, patient_id=encounter.patient_id, author_staff_member_id=staff.id, clinical_code_id=code.id, value_type=value_type, value_numeric=value_numeric, value_text=value_text, value_boolean=value_boolean, unit_code=unit_code, reference_low=reference_low, reference_high=reference_high, effective_at=effective_at or now, recorded_at=now, status=status, version=1, updated_at=now)
            db.add(row); db.flush()
            self._audit(db, principal, "OBSERVATION_CREATED", row.public_id, request_id, "Observation")
            self.idempotency.complete(db, principal, idempotency, resource_type="Observation", public_id=row.public_id)
        return row

    def correct_observation(self, db: DbSession, principal: Principal, *, public_id: UUID, request_id=None, **values) -> Observation:
        try:
            return self._correct_observation(db, principal, public_id=public_id, request_id=request_id, **values)
        except (_NurseWriteOutOfScope, _NurseWriteForbidden) as refusal:
            _audit_denied_write(self.audit, db, principal, refusal, "clinical.observation.correct", "Observation", public_id, request_id)
            raise

    def _correct_observation(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, reason_code: str, value_type: str, value_numeric=None, value_text=None, value_boolean=None, unit_code=None, reference_low=None, reference_high=None, request_id=None) -> Observation:
        with db.begin():
            current = db.scalar(select(Observation).where(Observation.public_id == public_id).with_for_update())
            if current is None:
                raise _NurseWriteOutOfScope() if principal.active_role_code == "NURSE" else ResourceNotFoundError()
            encounter = db.get(Encounter, current.encounter_id)
            _encounter, staff = self._write_context(db, principal, encounter.public_id, action="CORRECTION")
            # C06.1 review C061-SEC-02: the role refusal comes before the version and state checks (BQ-08 audit).
            if principal.active_role_code == "NURSE" and current.author_staff_member_id != staff.id:
                raise _NurseWriteForbidden()
            if current.version != expected_version:
                raise PreconditionFailedError()
            if current.status not in {"FINAL", "CORRECTED"}:
                raise InvalidStateError()
            if db.scalar(select(Observation.id).where(Observation.replaces_observation_id == current.id)) is not None:
                raise InvalidStateError()  # already superseded: correct the current member of the chain instead
            if value_type != current.value_type:
                # C05 RV-SEC C05-S4 / AD-C05-06: a correction replaces the value of the same observation (same clinical
                # code), so a TEXT or BOOLEAN observation is never turned into a number; invalidate it instead.
                raise InvalidStateError()
            check_observation(db, organization_id=encounter.organization_id, clinical_code_id=current.clinical_code_id, value_type=value_type, unit_code=unit_code)
            now = self.clock.now()
            current.version += 1
            current.updated_at = now
            replacement = Observation(encounter_id=current.encounter_id, patient_id=current.patient_id, author_staff_member_id=staff.id, clinical_code_id=current.clinical_code_id, value_type=value_type, value_numeric=value_numeric, value_text=value_text, value_boolean=value_boolean, unit_code=unit_code, reference_low=reference_low, reference_high=reference_high, effective_at=current.effective_at, recorded_at=now, status="CORRECTED", replaces_observation_id=current.id, correction_reason_code=reason_code, version=1, updated_at=now)
            db.add(replacement); db.flush()
            self._audit(db, principal, "OBSERVATION_CORRECTED", replacement.public_id, request_id, "Observation")
        return replacement

    def enter_observation_in_error(self, db: DbSession, principal: Principal, *, public_id: UUID, request_id: str | None, **values) -> Observation:
        try:
            return self._enter_observation_in_error(db, principal, public_id=public_id, request_id=request_id, **values)
        except (_NurseWriteOutOfScope, _NurseWriteForbidden) as refusal:
            _audit_denied_write(self.audit, db, principal, refusal, "clinical.observation.enter_in_error", "Observation", public_id, request_id)
            raise

    def _enter_observation_in_error(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> Observation:
        with db.begin():
            row = db.scalar(select(Observation).where(Observation.public_id == public_id).with_for_update())
            if row is None:
                raise _NurseWriteOutOfScope() if principal.active_role_code == "NURSE" else ResourceNotFoundError()
            encounter = db.get(Encounter, row.encounter_id)
            _encounter, staff = self._write_context(db, principal, encounter.public_id, action="CORRECTION")
            # C06.1 review C061-SEC-02: the role refusal comes before the version and state checks (BQ-08 audit).
            if principal.active_role_code == "NURSE" and row.author_staff_member_id != staff.id:
                raise _NurseWriteForbidden()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status == "ENTERED_IN_ERROR":
                raise InvalidStateError()
            row.status = "ENTERED_IN_ERROR"
            row.correction_reason_code = reason_code
            row.version += 1
            row.updated_at = self.clock.now()
            self._audit(db, principal, "OBSERVATION_ENTERED_IN_ERROR", row.public_id, request_id, "Observation")
        return row

    def create_assertion(self, db: DbSession, principal: Principal, *, kind: str, encounter_public_id: UUID, clinical_code_public_id: UUID | None, payload: dict[str, object], request_id: str | None, idempotency: IdempotencyRequest | None = None):
        # C06.1 EXT-C06-02 / PD-10 (user decision 2026-12-12): allergies, problems and medications are created by the DOCTOR
        # only, pending an explicitly validated clinical policy (no RBAC change: the Nurse keeps observation.create for vital
        # signs). Checked before any key or token is resolved, so a misused token is never consumed and the answer is the
        # same constant 403 for any encounter (no existence oracle). Nothing earlier is invalidated.
        if principal.active_role_code != "DOCTOR":
            refusal = _NurseWriteForbidden() if principal.active_role_code == "NURSE" else ForbiddenError()
            if isinstance(refusal, _NurseWriteForbidden):
                _audit_denied_write(self.audit, db, principal, refusal, "clinical.assertion.create", "Encounter", encounter_public_id, request_id)
            raise refusal
        models = {"allergy": Allergy, "medication": MedicationStatement, "problem": Problem}
        model = models[kind]
        with db.begin():
            stored = self.idempotency.claim(db, principal, idempotency, resource_type=model.__name__)
            if stored is not None:
                return self._replayed(db, principal, model, stored, encounter_public_id)
            encounter, staff = self._write_context(db, principal, encounter_public_id, action="CLINICAL_RECORD")
            code = self._code(db, clinical_code_public_id, principal.organization_id) if clinical_code_public_id else None
            now = self.clock.now()
            row = model(encounter_id=encounter.id, patient_id=encounter.patient_id, recorder_staff_member_id=staff.id, clinical_code_id=code.id if code else None, recorded_at=now, version=1, **payload)
            db.add(row); db.flush()
            self._audit(db, principal, "CLINICAL_ASSERTION_CREATED", row.public_id, request_id, model.__name__)
            self.idempotency.complete(db, principal, idempotency, resource_type=model.__name__, public_id=row.public_id)
        return row

    def assess_assertion(self, db: DbSession, principal: Principal, *, acting_encounter_public_id: UUID, kind: str, public_id: UUID,
                         operation: str, expected_version: int, method_code: str | None = None, outcome: str | None = None,
                         reason_code: str | None = None, effective_at: datetime | None = None,
                         clinical_code_public_id: UUID | None = None, content: dict[str, object] | None = None,
                         request_id: str | None = None):
        """C05.2 ADR-048: verify (A), correct (B), invalidate (C) or resolve (D) an allergy, problem or medication from the
        acting IN_PROGRESS encounter of the same patient. DOCTOR only (no RBAC change: active role + observation.create
        from ACTIVE_CARE). The target may come from any encounter of the patient, including an invalidated one, which is
        never written or locked. Returns (target, replacement-or-None)."""
        if kind not in ASSERTION_KINDS:
            raise ResourceNotFoundError()
        model, assessment_kind, status_col, resolved, date_col, start_col, replaces_col, target_col, replacement_col, fields = ASSERTION_KINDS[kind]
        with db.begin():
            if principal.active_role_code != "DOCTOR":
                raise ForbiddenError()
            encounter, staff = self._write_context(db, principal, acting_encounter_public_id, action="ASSESSMENT")
            # Lock order (ADR-048 §5): acting encounter -> live relationships (FOR SHARE) -> target. The target is resolved
            # through the acting encounter's patient (same organization), so another patient's row is an unknown id.
            target = db.scalar(select(model).where(model.public_id == public_id, model.patient_id == encounter.patient_id)
                               .with_for_update().execution_options(populate_existing=True))
            if target is None:
                raise ResourceNotFoundError()
            if target.version != expected_version:
                raise PreconditionFailedError()
            status, verification = getattr(target, status_col), target.verification_status
            invalid_origin = target.encounter_id is not None and db.scalar(
                select(Encounter.status).where(Encounter.id == target.encounter_id)) == "ENTERED_IN_ERROR"
            needs_verification = invalid_origin and status == "ACTIVE" and verification == "UNCONFIRMED"
            now = self.clock.now()
            new_status, new_verification, replacement = status, verification, None
            if operation == "VERIFY":
                if method_code not in ASSERTION_VERIFICATION_METHODS or outcome not in ("CONFIRMED", "REFUTED"):
                    raise ReasonNotAllowedError()
                if status != "ACTIVE" or verification != "UNCONFIRMED" or (model is Allergy and target.assertion != "PRESENT"):
                    raise InvalidStateError()
                new_verification = outcome
            elif operation == "CORRECT":
                if reason_code not in ASSERTION_CORRECTION_REASONS:
                    raise ReasonNotAllowedError()
                if model is Allergy:
                    # RV04 CS-A2 / M16 (open clinical question): a transcription correction never flips polarity
                    # (PRESENT <-> KNOWN_ABSENT/UNKNOWN); that goes through VERIFY->REFUTED or ENTER_IN_ERROR.
                    # CS-A8: PRESENT needs a coded allergen (422 here instead of a 409 from the CHECK at flush).
                    corrected = (content or {}).get("assertion")
                    if corrected != target.assertion or (corrected == "PRESENT" and clinical_code_public_id is None):
                        raise ReasonNotAllowedError()
                if status != "ACTIVE" or verification not in ("UNCONFIRMED", "CONFIRMED") or needs_verification:
                    raise InvalidStateError()
                new_status = "SUPERSEDED"
            elif operation == "ENTER_IN_ERROR":
                if reason_code not in ASSERTION_EIE_REASONS:
                    raise ReasonNotAllowedError()
                if status in ("ENTERED_IN_ERROR", "SUPERSEDED"):
                    raise InvalidStateError()
                new_status = "ENTERED_IN_ERROR"
            elif operation == "RESOLVE":
                if status != "ACTIVE" or verification not in ("UNCONFIRMED", "CONFIRMED") or needs_verification or (
                        model is Allergy and target.assertion != "PRESENT"):
                    raise InvalidStateError()
                start = getattr(target, start_col) if start_col else None
                if effective_at is None or effective_at > now or (start is not None and effective_at < start):
                    raise ReasonNotAllowedError()
                new_status = resolved
            else:
                raise ReasonNotAllowedError()
            if operation != "VERIFY" and method_code is not None:
                raise ReasonNotAllowedError()
            setattr(target, status_col, new_status)
            target.verification_status = new_verification
            if operation == "RESOLVE" and date_col:
                setattr(target, date_col, effective_at)
            target.version += 1
            db.flush()
            if operation == "CORRECT":
                code = self._code(db, clinical_code_public_id, principal.organization_id) if clinical_code_public_id else None
                values = {name: (content or {}).get(name) for name in fields}
                if model is Allergy:
                    values["clinical_status"] = "ACTIVE"
                    if values.get("assertion") not in ("UNKNOWN", "KNOWN_ABSENT", "PRESENT"):
                        raise ReasonNotAllowedError()
                else:
                    values["status"] = "ACTIVE"
                    if code is None:
                        raise ReasonNotAllowedError()
                replacement = model(encounter_id=encounter.id, patient_id=target.patient_id, recorder_staff_member_id=staff.id,
                                    clinical_code_id=code.id if code else None, recorded_at=now, version=1, **{replaces_col: target.id}, **values)
                db.add(replacement); db.flush()
            db.add(AssertionAssessment(
                assertion_kind=assessment_kind, **{target_col: target.id}, acting_encounter_id=encounter.id, actor_staff_member_id=staff.id,
                operation=operation, method_code=method_code if operation == "VERIFY" else None,
                reason_code=reason_code if operation in ("CORRECT", "ENTER_IN_ERROR") else None,
                from_status=status, to_status=new_status, from_verification=verification, to_verification=new_verification,
                target_version=target.version, **({replacement_col: replacement.id} if replacement is not None else {}),
                effective_at=effective_at if operation == "RESOLVE" else now, recorded_at=now))
            db.flush()
            code_name = ASSERTION_AUDIT_CODES[new_verification if operation == "VERIFY" else operation]
            # Audit metadata stays inside the ADR-039 allowlist; the full detail lives in the append-only assertion_assessments row.
            metadata = {"reason_code": reason_code} if operation in ("CORRECT", "ENTER_IN_ERROR") else {}
            self.audit.append(db, event_code=code_name, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id,
                              active_role_code=principal.active_role_code, target_type=model.__name__, target_public_id=target.public_id,
                              request_id=request_id, metadata=metadata)
            if replacement is not None:
                # C05.2 AUD01-R1: the replacement is a new assertion row; audit its creation (empty metadata) so the Auditor of
                # the acting encounter's site sees it come into existence, as every other assertion does.
                self._audit(db, principal, "CLINICAL_ASSERTION_CREATED", replacement.public_id, request_id, model.__name__)
        return target, replacement

    def _write_context(self, db: DbSession, principal: Principal, encounter_public_id: UUID, *, action: str) -> tuple[Encounter, StaffMember]:
        # C06.1 BQ-08: the Nurse's authorization refusals below raise the audited marker (same public 404).
        out_of_scope = _NurseWriteOutOfScope if principal.active_role_code == "NURSE" else ResourceNotFoundError
        encounter = db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.public_id == encounter_public_id).with_for_update())
        if encounter is None:
            raise out_of_scope()
        allowed_status = encounter.status == "IN_PROGRESS" or (
            action == "CORRECTION" and principal.active_role_code == "DOCTOR" and encounter.status == "COMPLETED"
        )
        if not allowed_status or not self.encounters._can_manage(db, principal, encounter, allow_nurse=True):
            raise InvalidStateError()
        if principal.active_role_code == "DOCTOR":
            if action == "ASSESSMENT":
                # C05.2 ADR-048 §5 (RV01 F10): the target may come from another (possibly just invalidated) encounter, so the
                # acting encounter lock alone does not serialize with a revocation: lock the live relationships FOR SHARE
                # (every revoker takes FOR UPDATE on them) before the capabilities are read.
                db.execute(select(CareRelationship.id).where(
                    CareRelationship.patient_id == encounter.patient_id,
                    CareRelationship.practitioner_id == encounter.responsible_practitioner_id,
                    CareRelationship.status == "ACTIVE").order_by(CareRelationship.id).with_for_update(read=True)).all()
            capabilities = self.relationships.effective_capabilities(db, patient_id=encounter.patient_id, practitioner_id=encounter.responsible_practitioner_id)
            needed = "follow_up.act" if action == "CORRECTION" and encounter.status == "COMPLETED" else "observation.create"
            if needed not in capabilities:
                raise ResourceNotFoundError()
        staff = db.scalar(select(StaffMember).where(StaffMember.user_id == principal.user_id, StaffMember.organization_id == principal.organization_id, StaffMember.status == "ACTIVE"))
        if staff is None:
            raise out_of_scope()
        if principal.active_role_code == "NURSE":
            allowed_scopes = ("VITAL_SIGNS", "CLINICAL_RECORD") if action == "OBSERVATION" else ("CLINICAL_RECORD",)
            assignment = db.scalar(
                select(EncounterParticipant.id).where(
                    EncounterParticipant.encounter_id == encounter.id,
                    EncounterParticipant.staff_member_id == staff.id,
                    EncounterParticipant.status == "ACTIVE",
                    EncounterParticipant.task_scope.in_(allowed_scopes),
                )
            )
            if assignment is None:
                raise out_of_scope()
            # C06-AUTH-01: the responsible Doctor's relationship bound to this encounter is read in THIS transaction, after
            # the encounter lock (same order as entered_in_error: encounter, then relationships), FOR SHARE: every revoker
            # takes FOR UPDATE, so a concurrent revocation either waits for this write or is seen by the fresh re-check.
            db.execute(select(CareRelationship.id).where(CareRelationship.encounter_id == encounter.id, CareRelationship.status == "ACTIVE")
                       .order_by(CareRelationship.id).with_for_update(read=True)).all()
            # C06 PD-02a: the responsible practitioner row FOR SHARE too (lock order: encounter, relationships, practitioner),
            # so a concurrent deactivation (an UPDATE of practitioners.status) either waits for this write or is seen by the
            # fresh re-check below. Narrows access only; nothing is changed on the practitioner.
            db.execute(select(Practitioner.id).where(Practitioner.id == encounter.responsible_practitioner_id).with_for_update(read=True)).all()
            _lock_responsible_staff(db, encounter.responsible_practitioner_id)
            if db.scalar(select(Encounter.id).where(Encounter.id == encounter.id, self.encounters.nurse_relationship_valid(principal))) is None:
                raise out_of_scope()
        return encounter, staff

    def _patient_read_capabilities(self, db: DbSession, principal: Principal, patient_id: int) -> frozenset[str]:
        if principal.active_role_code == "DOCTOR":
            practitioner_id = self.encounters._practitioner_id(db, principal)
            capabilities = self.relationships.effective_capabilities(
                db, patient_id=patient_id, practitioner_id=practitioner_id,
                organization_id=principal.organization_id, location_id=principal.location_id,
            )
            if "dossier.read" in capabilities or {
                "demographics.minimal",
                "alerts.read",
            }.issubset(capabilities):
                return capabilities
            return frozenset()
        scopes = {scope for _encounter_id, scope in self._nurse_assignments(db, principal, patient_id)}
        if not scopes:
            return frozenset()
        capabilities = {"alerts.read", "task.observations.read"}  # Lotto 2 / SEC-04: task capabilities, never dossier.read
        if "CLINICAL_RECORD" in scopes:
            capabilities.add("task.assertions.read")
        return frozenset(capabilities)

    def _nurse_assignments(self, db: DbSession, principal: Principal, patient_id: int) -> list[tuple[int, str]]:
        """Live NURSE assignments on this patient's encounters: ACTIVE participation, encounter PLANNED/IN_PROGRESS,
        same organization and (for a single-site assignment) same site."""
        staff_id = self.encounters._staff_id(db, principal)
        statement = select(EncounterParticipant.encounter_id, EncounterParticipant.task_scope).join(
            Encounter, Encounter.id == EncounterParticipant.encounter_id).where(
            Encounter.patient_id == patient_id, Encounter.organization_id == principal.organization_id,
            EncounterParticipant.staff_member_id == staff_id, EncounterParticipant.status == "ACTIVE",
            EncounterParticipant.role_code == "NURSE", Encounter.status.in_(("PLANNED", "IN_PROGRESS")),
            self.encounters.nurse_relationship_valid(principal),  # C06-AUTH-01
        )
        if principal.location_id is not None:
            statement = statement.where(Encounter.location_id == principal.location_id)
        return [(row.encounter_id, row.task_scope) for row in db.execute(statement)]

    @staticmethod
    def _assertions(model, patient_id: int, *, current_only: bool):
        """Lotto 2 review S-F1: a NURSE task gets the CURRENT (ACTIVE) problems/medications only; the Doctor keeps history."""
        statement = select(model).where(model.patient_id == patient_id)
        if current_only:
            # C05.2 ADR-048 §4 (RV01 F5): a refuted assertion is history, never current (Nurse task view included).
            status_column = model.clinical_status if model is Allergy else model.status
            statement = statement.where(status_column == "ACTIVE", model.verification_status != "REFUTED")
        return statement.order_by(model.recorded_at.desc())

    def _nurse_task_encounters(self, db: DbSession, principal: Principal, patient_id: int) -> list[int]:
        return sorted({encounter_id for encounter_id, _scope in self._nurse_assignments(db, principal, patient_id)})

    @staticmethod
    def _code(db: DbSession, public_id: UUID, organization_id: int | None) -> ClinicalCode:
        row = db.scalar(
            select(ClinicalCode).where(
                ClinicalCode.public_id == public_id,
                ClinicalCode.status == "ACTIVE",
                or_(
                    ClinicalCode.organization_id.is_(None),
                    ClinicalCode.organization_id == organization_id,
                ),
            )
        )
        if row is None:
            raise ResourceNotFoundError()
        return row

    @staticmethod
    def observation_dict(row: Observation, db: DbSession, *, detail: bool = False) -> dict[str, object]:
        code = db.get(ClinicalCode, row.clinical_code_id)
        result = {"public_id": str(row.public_id), "code": code.code, "display": code.display, "value_type": row.value_type, "value_numeric": str(row.value_numeric) if row.value_numeric is not None else None, "value_text": row.value_text, "value_boolean": row.value_boolean, "unit_code": row.unit_code, "effective_at": row.effective_at.isoformat(), "status": row.status, "version": row.version, **ClinicalRecordService._provenance(row, db)}
        if detail:
            # C05.2 §12 / Q-F05: author and recording time for full-dossier readers only (RV03 F4: no staff names for
            # task or alert-only readers), so the history block can state date, author and provenance.
            author = db.get(StaffMember, row.author_staff_member_id)
            result["recorder"] = {"display_name": f"{author.first_name} {author.last_name}"} if author else None
            result["recorded_at"] = row.recorded_at.isoformat()
        return result

    @staticmethod
    def _provenance(row: Observation, db: DbSession) -> dict[str, object]:
        # ADR-037: correction provenance and currency for current clinical projections (originals stay FINAL in storage).
        replaces = db.scalar(select(Observation.public_id).where(Observation.id == row.replaces_observation_id)) if row.replaces_observation_id else None
        superseded_by = db.scalar(select(Observation.public_id).where(Observation.replaces_observation_id == row.id))
        encounter_status, encounter_public_id = db.execute(select(Encounter.status, Encounter.public_id).where(Encounter.id == row.encounter_id)).one()
        encounter_invalidated = encounter_status == "ENTERED_IN_ERROR"
        return {
            # C05 FE-42: the Doctor UI offers correction only on rows recorded in the encounter on screen.
            "encounter_public_id": str(encounter_public_id),
            "replaces_public_id": str(replaces) if replaces else None,
            "superseded_by_public_id": str(superseded_by) if superseded_by else None,
            "correction_reason_code": row.correction_reason_code,
            "encounter_invalidated": encounter_invalidated,
            "is_current": row.status != "ENTERED_IN_ERROR" and superseded_by is None and not encounter_invalidated,
        }

    @staticmethod
    def assertion_dict(row, db: DbSession, *, detail: bool = True, viewer_user_id: int | None = None) -> dict[str, object]:
        code = db.get(ClinicalCode, row.clinical_code_id) if row.clinical_code_id else None
        status = row.clinical_status if hasattr(row, "clinical_status") else row.status
        invalid_source = row.encounter_id is not None and db.scalar(select(Encounter.status).where(Encounter.id == row.encounter_id)) == "ENTERED_IN_ERROR"
        result = {"public_id": str(row.public_id), "code": code.code if code else None, "display": code.display if code else None, "status": status, "assertion": getattr(row, "assertion", None), "recorded_at": row.recorded_at.isoformat(), "version": row.version, "source_encounter_invalidated": invalid_source}
        # ADR-037: an allergy statement (presence or absence) known only from an invalidated encounter stays visible but
        # requires authorized clinical verification; never inferred automatically (C05.2 ADR-048 §4: a doctor's
        # verification, confirmed or refuted, settles it). RV04 CS-A6: exposed for every kind (B and D are refused
        # until a verification settles it).
        result["verification_required"] = bool(invalid_source and status == "ACTIVE" and row.verification_status == "UNCONFIRMED")
        # C05.2 ADR-048 §4: verification state (distinct from provenance), current flag and correction chain.
        result["verification_status"] = row.verification_status
        # C05.2-final EXT-C052-01: catalogue id of the coded concept (as the create forms already use), so a CORRECT can be
        # compared with the replacement it produced.
        result["clinical_code_public_id"] = str(code.public_id) if code else None
        result["is_current"] = status == "ACTIVE" and row.verification_status != "REFUTED"
        replaces_column = next(spec[6] for spec in ASSERTION_KINDS.values() if spec[0] is type(row))
        replaces_id = getattr(row, replaces_column)
        result["replaces_public_id"] = str(db.scalar(select(type(row).public_id).where(type(row).id == replaces_id))) if replaces_id else None
        model = type(row)
        superseded_by = db.scalar(select(model.public_id).where(getattr(model, replaces_column) == row.id))
        result["superseded_by_public_id"] = str(superseded_by) if superseded_by else None
        # Decisions 4-5: provenance (who recorded it) stays distinct from the assessment history (who verified, corrected,
        # invalidated or resolved it, when, how and why). Staff names only: the dossier is a staff projection.
        recorder = db.get(StaffMember, row.recorder_staff_member_id)
        target_column = next(spec[7] for spec in ASSERTION_KINDS.values() if spec[0] is model)
        replacement_column = next(spec[8] for spec in ASSERTION_KINDS.values() if spec[0] is model)
        replacement_model = aliased(model)
        rows = db.execute(
            select(AssertionAssessment, StaffMember.first_name, StaffMember.last_name, replacement_model.public_id, Encounter.status, StaffMember.user_id)
            .join(StaffMember, StaffMember.id == AssertionAssessment.actor_staff_member_id)
            .join(Encounter, Encounter.id == AssertionAssessment.acting_encounter_id)
            .outerjoin(replacement_model, replacement_model.id == getattr(AssertionAssessment, replacement_column))
            .where(getattr(AssertionAssessment, target_column) == row.id)
            .order_by(AssertionAssessment.recorded_at, AssertionAssessment.id)).all()
        history = [{
            "operation": item.operation, "method_code": item.method_code, "reason_code": item.reason_code,
            "from_status": item.from_status, "to_status": item.to_status,
            "from_verification": item.from_verification, "to_verification": item.to_verification,
            "effective_at": item.effective_at.isoformat(), "recorded_at": item.recorded_at.isoformat(),
            # C05.2-final EXT-C052-01: the version this entry produced (an If-Match command can only produce expected+1) and
            # whether the reader is its author; neither tells the reader anything new.
            "target_version": item.target_version,
            "actor": {"display_name": f"{first} {last}", "is_self": viewer_user_id is not None and actor_user_id == viewer_user_id},
            "replacement_public_id": str(replacement) if replacement else None,
            "acting_encounter_invalidated": acting_status == "ENTERED_IN_ERROR",
        } for item, first, last, replacement, acting_status, actor_user_id in rows]
        # RV04 CS-A1 / M15 (open clinical question): the state set by an assessment whose acting encounter was later
        # invalidated is kept (never reverted automatically) but flagged for clinical review.
        result["assessment_encounter_invalidated"] = bool(history and history[-1]["acting_encounter_invalidated"])
        if detail:
            # RV03 F4 / RV04 CS-A4: staff names and the assessment history only for full dossier readers (not alert-only).
            result["recorder"] = {"display_name": f"{recorder.first_name} {recorder.last_name}"} if recorder else None
            result["history"] = history
        return result

    def _audit(self, db, principal, code, public_id, request_id, target_type):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type=target_type, target_public_id=public_id, request_id=request_id, metadata={})
