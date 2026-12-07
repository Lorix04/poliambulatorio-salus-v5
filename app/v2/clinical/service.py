"""Transactional Encounter coordinator and relationship-aware access policy."""

from __future__ import annotations

from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment
from app.v2.appointments.service import AppointmentService
from app.v2.authorization.service import Principal
from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.models import (
    Allergy,
    CareRelationship,
    Encounter,
    EncounterParticipant,
    MedicationStatement,
    Observation,
    Problem,
)
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.identity.models import Role, UserRole
from app.v2.organization.models import (
    ClinicalCode,
    HealthcareService,
    Patient,
    Practitioner,
    PractitionerService,
    ProfessionalCredential,
    StaffMember,
)
from app.v2.shared.clock import Clock



def _audit_denied_read(audit, db: DbSession, principal: Principal, target_type: str, public_id: UUID, request_id: str | None) -> None:
    """Lotto 4 / L2-BL-03: a refused dossier or encounter read is audited (care-relationship-policy.md:55) in its own
    transaction, with constant metadata and the requested identifier only: no clinical content, and the same 404 and
    the same record whether the target exists elsewhere or not at all (no existence oracle)."""
    with db.begin():
        audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                     actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                     target_type=target_type, target_public_id=public_id, request_id=request_id,
                     metadata={"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})

# ADR-044 D1: closed administrative reasons of a check-in rectification (never free text in history or audit).
RECTIFICATION_REASONS = frozenset({
    "WRONG_APPOINTMENT_SELECTED", "WRONG_PATIENT_IDENTIFIED", "PATIENT_NOT_PRESENT", "DUPLICATE_ARRIVAL_REGISTRATION",
})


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

    def list(self, db: DbSession, principal: Principal, *, page: int, page_size: int) -> tuple[list[Encounter], int]:
        statement = self._visible_statement(db, principal)
        total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
        return list(db.scalars(statement.order_by(Encounter.created_at, Encounter.public_id).offset((page - 1) * page_size).limit(page_size))), total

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
            statement = statement.where(exists(assignment), Encounter.status.in_(("PLANNED", "IN_PROGRESS")))
        return statement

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
            # CLINICAL_RECORD task (needed to record assertions without duplicates).
            task_encounters = self._nurse_task_encounters(db, principal, patient.id) if principal.active_role_code == "NURSE" else None
            observation_query = select(Observation).where(Observation.patient_id == patient.id)
            if task_encounters is not None:
                observation_query = observation_query.where(Observation.encounter_id.in_(task_encounters))
            show_observations = full_dossier or "task.observations.read" in capabilities
            show_assertions = full_dossier or "task.assertions.read" in capabilities
            result = {
                "patient": {"public_id": str(patient.public_id), "first_name": patient.first_name, "last_name": patient.last_name, "date_of_birth": patient.date_of_birth.isoformat()},
                "observations": [self.observation_dict(row, db) for row in db.scalars(observation_query.order_by(Observation.effective_at.desc(), Observation.recorded_at.desc(), Observation.id.desc()))] if show_observations else [],
                "allergies": [self.assertion_dict(row, db) for row in db.scalars(select(Allergy).where(Allergy.patient_id == patient.id).order_by(Allergy.recorded_at.desc()))] if full_dossier or "alerts.read" in capabilities else [],
                "medications": [self.assertion_dict(row, db) for row in db.scalars(self._assertions(MedicationStatement, patient.id, current_only=not full_dossier))] if show_assertions else [],
                "problems": [self.assertion_dict(row, db) for row in db.scalars(self._assertions(Problem, patient.id, current_only=not full_dossier))] if show_assertions else [],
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

    def assign_nurse(self, db: DbSession, principal: Principal, *, encounter_public_id: UUID, staff_public_id: UUID, task_scope: str, request_id: str | None) -> EncounterParticipant:
        if task_scope not in {"VITAL_SIGNS", "CLINICAL_RECORD"}:
            raise InvalidStateError()
        with db.begin():
            encounter = self.encounters._locked_visible(db, principal, encounter_public_id)
            if principal.active_role_code != "DOCTOR" or not self.encounters._can_manage(db, principal, encounter, allow_nurse=False) or encounter.status not in {"PLANNED", "IN_PROGRESS"}:
                raise ForbiddenError()
            staff = db.scalar(select(StaffMember).where(
                StaffMember.public_id == staff_public_id,
                StaffMember.organization_id == encounter.organization_id,
                StaffMember.status == "ACTIVE",
                self._eligible_nurse(encounter),
            ))
            if staff is None:
                raise ResourceNotFoundError()
            now = self.clock.now()
            row = EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff.id, role_code="NURSE", task_scope=task_scope, status="ACTIVE", started_at=now, version=1)
            db.add(row); db.flush()
            self._audit(db, principal, "ENCOUNTER_PARTICIPANT_ASSIGNED", encounter.public_id, request_id, "Encounter")
        return row

    def end_participation(self, db: DbSession, principal: Principal, *, participant_public_id: UUID, expected_version: int, request_id: str | None) -> EncounterParticipant:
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
            if principal.active_role_code != "DOCTOR" or not self.encounters._can_manage(db, principal, encounter, allow_nurse=False):
                raise ForbiddenError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "ACTIVE" or row.role_code != "NURSE":
                raise InvalidStateError()
            row.status = "ENDED"; row.ended_at = self.clock.now(); row.version += 1
            self._audit(db, principal, "ENCOUNTER_PARTICIPANT_ENDED", encounter.public_id, request_id, "Encounter")
        return row

    def create_observation(self, db: DbSession, principal: Principal, *, encounter_public_id: UUID, clinical_code_public_id: UUID, value_type: str, value_numeric=None, value_text=None, value_boolean=None, unit_code=None, reference_low=None, reference_high=None, effective_at=None, status="FINAL", request_id=None) -> Observation:
        with db.begin():
            encounter, staff = self._write_context(db, principal, encounter_public_id, action="OBSERVATION")
            code = self._code(db, clinical_code_public_id, principal.organization_id)
            now = self.clock.now()
            row = Observation(encounter_id=encounter.id, patient_id=encounter.patient_id, author_staff_member_id=staff.id, clinical_code_id=code.id, value_type=value_type, value_numeric=value_numeric, value_text=value_text, value_boolean=value_boolean, unit_code=unit_code, reference_low=reference_low, reference_high=reference_high, effective_at=effective_at or now, recorded_at=now, status=status, version=1, updated_at=now)
            db.add(row); db.flush()
            self._audit(db, principal, "OBSERVATION_CREATED", row.public_id, request_id, "Observation")
        return row

    def correct_observation(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, reason_code: str, value_type: str, value_numeric=None, value_text=None, value_boolean=None, unit_code=None, reference_low=None, reference_high=None, request_id=None) -> Observation:
        with db.begin():
            current = db.scalar(select(Observation).where(Observation.public_id == public_id).with_for_update())
            if current is None:
                raise ResourceNotFoundError()
            encounter = db.get(Encounter, current.encounter_id)
            _encounter, staff = self._write_context(db, principal, encounter.public_id, action="CORRECTION")
            if current.version != expected_version:
                raise PreconditionFailedError()
            if current.status not in {"FINAL", "CORRECTED"}:
                raise InvalidStateError()
            if db.scalar(select(Observation.id).where(Observation.replaces_observation_id == current.id)) is not None:
                raise InvalidStateError()  # already superseded: correct the current member of the chain instead
            if principal.active_role_code == "NURSE" and current.author_staff_member_id != staff.id:
                raise ForbiddenError()
            now = self.clock.now()
            current.version += 1
            current.updated_at = now
            replacement = Observation(encounter_id=current.encounter_id, patient_id=current.patient_id, author_staff_member_id=staff.id, clinical_code_id=current.clinical_code_id, value_type=value_type, value_numeric=value_numeric, value_text=value_text, value_boolean=value_boolean, unit_code=unit_code, reference_low=reference_low, reference_high=reference_high, effective_at=current.effective_at, recorded_at=now, status="CORRECTED", replaces_observation_id=current.id, correction_reason_code=reason_code, version=1, updated_at=now)
            db.add(replacement); db.flush()
            self._audit(db, principal, "OBSERVATION_CORRECTED", replacement.public_id, request_id, "Observation")
        return replacement

    def enter_observation_in_error(self, db: DbSession, principal: Principal, *, public_id: UUID, expected_version: int, reason_code: str, request_id: str | None) -> Observation:
        with db.begin():
            row = db.scalar(select(Observation).where(Observation.public_id == public_id).with_for_update())
            if row is None:
                raise ResourceNotFoundError()
            encounter = db.get(Encounter, row.encounter_id)
            _encounter, staff = self._write_context(db, principal, encounter.public_id, action="CORRECTION")
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status == "ENTERED_IN_ERROR":
                raise InvalidStateError()
            if principal.active_role_code == "NURSE" and row.author_staff_member_id != staff.id:
                raise ForbiddenError()
            row.status = "ENTERED_IN_ERROR"
            row.correction_reason_code = reason_code
            row.version += 1
            row.updated_at = self.clock.now()
            self._audit(db, principal, "OBSERVATION_ENTERED_IN_ERROR", row.public_id, request_id, "Observation")
        return row

    def create_assertion(self, db: DbSession, principal: Principal, *, kind: str, encounter_public_id: UUID, clinical_code_public_id: UUID | None, payload: dict[str, object], request_id: str | None):
        models = {"allergy": Allergy, "medication": MedicationStatement, "problem": Problem}
        model = models[kind]
        with db.begin():
            encounter, staff = self._write_context(db, principal, encounter_public_id, action="CLINICAL_RECORD")
            code = self._code(db, clinical_code_public_id, principal.organization_id) if clinical_code_public_id else None
            now = self.clock.now()
            row = model(encounter_id=encounter.id, patient_id=encounter.patient_id, recorder_staff_member_id=staff.id, clinical_code_id=code.id if code else None, recorded_at=now, version=1, **payload)
            db.add(row); db.flush()
            self._audit(db, principal, "CLINICAL_ASSERTION_CREATED", row.public_id, request_id, model.__name__)
        return row

    def _write_context(self, db: DbSession, principal: Principal, encounter_public_id: UUID, *, action: str) -> tuple[Encounter, StaffMember]:
        encounter = db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.public_id == encounter_public_id).with_for_update())
        if encounter is None:
            raise ResourceNotFoundError()
        allowed_status = encounter.status == "IN_PROGRESS" or (
            action == "CORRECTION" and principal.active_role_code == "DOCTOR" and encounter.status == "COMPLETED"
        )
        if not allowed_status or not self.encounters._can_manage(db, principal, encounter, allow_nurse=True):
            raise InvalidStateError()
        if principal.active_role_code == "DOCTOR":
            capabilities = self.relationships.effective_capabilities(db, patient_id=encounter.patient_id, practitioner_id=encounter.responsible_practitioner_id)
            needed = "follow_up.act" if action == "CORRECTION" and encounter.status == "COMPLETED" else "observation.create"
            if needed not in capabilities:
                raise ResourceNotFoundError()
        staff = db.scalar(select(StaffMember).where(StaffMember.user_id == principal.user_id, StaffMember.organization_id == principal.organization_id, StaffMember.status == "ACTIVE"))
        if staff is None:
            raise ResourceNotFoundError()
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
                raise ResourceNotFoundError()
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
        )
        if principal.location_id is not None:
            statement = statement.where(Encounter.location_id == principal.location_id)
        return [(row.encounter_id, row.task_scope) for row in db.execute(statement)]

    @staticmethod
    def _assertions(model, patient_id: int, *, current_only: bool):
        """Lotto 2 review S-F1: a NURSE task gets the CURRENT (ACTIVE) problems/medications only; the Doctor keeps history."""
        statement = select(model).where(model.patient_id == patient_id)
        if current_only:
            statement = statement.where(model.status == "ACTIVE")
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
    def observation_dict(row: Observation, db: DbSession) -> dict[str, object]:
        code = db.get(ClinicalCode, row.clinical_code_id)
        return {"public_id": str(row.public_id), "code": code.code, "display": code.display, "value_type": row.value_type, "value_numeric": str(row.value_numeric) if row.value_numeric is not None else None, "value_text": row.value_text, "value_boolean": row.value_boolean, "unit_code": row.unit_code, "effective_at": row.effective_at.isoformat(), "status": row.status, "version": row.version, **ClinicalRecordService._provenance(row, db)}

    @staticmethod
    def _provenance(row: Observation, db: DbSession) -> dict[str, object]:
        # ADR-037: correction provenance and currency for current clinical projections (originals stay FINAL in storage).
        replaces = db.scalar(select(Observation.public_id).where(Observation.id == row.replaces_observation_id)) if row.replaces_observation_id else None
        superseded_by = db.scalar(select(Observation.public_id).where(Observation.replaces_observation_id == row.id))
        encounter_invalidated = db.scalar(select(Encounter.status).where(Encounter.id == row.encounter_id)) == "ENTERED_IN_ERROR"
        return {
            "replaces_public_id": str(replaces) if replaces else None,
            "superseded_by_public_id": str(superseded_by) if superseded_by else None,
            "correction_reason_code": row.correction_reason_code,
            "encounter_invalidated": encounter_invalidated,
            "is_current": row.status != "ENTERED_IN_ERROR" and superseded_by is None and not encounter_invalidated,
        }

    @staticmethod
    def assertion_dict(row, db: DbSession) -> dict[str, object]:
        code = db.get(ClinicalCode, row.clinical_code_id) if row.clinical_code_id else None
        status = row.clinical_status if hasattr(row, "clinical_status") else row.status
        invalid_source = row.encounter_id is not None and db.scalar(select(Encounter.status).where(Encounter.id == row.encounter_id)) == "ENTERED_IN_ERROR"
        result = {"public_id": str(row.public_id), "code": code.code if code else None, "display": code.display if code else None, "status": status, "assertion": getattr(row, "assertion", None), "recorded_at": row.recorded_at.isoformat(), "version": row.version, "source_encounter_invalidated": invalid_source}
        if isinstance(row, Allergy):
            # ADR-037: an allergy statement (presence or absence) known only from an invalidated encounter stays visible but
            # requires authorized clinical verification. The schema allows one active coded allergy per patient
            # (uq_allergies_active_coded_item) and offers no verify API yet, so no automatic confirmation is inferred.
            result["verification_required"] = bool(invalid_source and status == "ACTIVE")
        return result

    def _audit(self, db, principal, code, public_id, request_id, target_type):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type=target_type, target_public_id=public_id, request_id=request_id, metadata={})
