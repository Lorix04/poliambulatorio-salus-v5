"""Authorized read contract exported by Clinical to Reports/Documents."""
from dataclasses import dataclass
from zoneinfo import ZoneInfo
from sqlalchemy import select
from app.v2.clinical.models import Encounter, EncounterParticipant
from app.v2.identity.errors import ResourceNotFoundError, InvalidStateError
from app.v2.organization.models import Practitioner, StaffMember, ProfessionalCredential


@dataclass(frozen=True)
class ReportContext:
    encounter_id: int
    patient_id: int
    organization_id: int
    practitioner_id: int
    status: str


class ClinicalReportContext:
    def __init__(self, encounters, relationships):
        self.encounters = encounters
        self.relationships = relationships

    def resolve(self, db, principal, *, public_id=None, encounter_id=None, write=False):
        target = Encounter.public_id == public_id if public_id is not None else Encounter.id == encounter_id
        # ADR-044 D5: a CANCELLED encounter (rectified check-in) never resolves, whatever the relationship.
        query = select(Encounter).where(target, Encounter.organization_id == principal.organization_id, Encounter.status != "CANCELLED")
        if principal.location_id is not None:
            query = query.where(Encounter.location_id == principal.location_id)
        row = db.scalar(query.with_for_update() if write else query)
        if row is None:
            raise ResourceNotFoundError()
        if principal.active_role_code == "DOCTOR":
            practitioner = self.encounters._practitioner_id(db, principal)
            # Lotto 2 / F-A: the relationship's site snapshot applies here exactly as in the dossier.
            capabilities = self.relationships.effective_capabilities(
                db, patient_id=row.patient_id, practitioner_id=practitioner,
                organization_id=principal.organization_id, location_id=principal.location_id,
            )
            if "dossier.read" not in capabilities or (write and practitioner != row.responsible_practitioner_id):
                raise ResourceNotFoundError()
            # C05 SEC-F1 (care-relationship-policy.md, user decision D-C05-02): a report or document write needs a valid
            # relationship bound to THIS encounter (ACTIVE_CARE, or FOLLOW_UP inside its window). Another relationship
            # with the patient (e.g. LONGITUDINAL, or a later visit) keeps continuity reads but never reopens writes.
            if write and db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.id == row.id)
                                   .with_only_columns(Encounter.id)) is None:
                raise ResourceNotFoundError()
        elif principal.active_role_code == "NURSE" and not write:
            staff_id = self.encounters._staff_id(db, principal)
            if row.status not in {"PLANNED", "IN_PROGRESS"}:
                raise ResourceNotFoundError()  # ADR-037: nurse access ends with the encounter (stale ACTIVE rows included)
            assignment = db.scalar(select(EncounterParticipant.id).where(
                EncounterParticipant.encounter_id == row.id,
                EncounterParticipant.staff_member_id == staff_id,
                EncounterParticipant.status == "ACTIVE",
                EncounterParticipant.task_scope == "CLINICAL_RECORD",
            ))
            if assignment is None:
                raise ResourceNotFoundError()
            # C06-AUTH-01: the report read derives from the assignment, so the responsible Doctor's relationship applies too.
            if db.scalar(select(Encounter.id).where(Encounter.id == row.id, self.encounters.nurse_relationship_valid(principal))) is None:
                raise ResourceNotFoundError()
        else:
            raise ResourceNotFoundError()
        if write and row.status not in {"IN_PROGRESS", "COMPLETED"}:
            raise InvalidStateError()
        if write:
            day = self.encounters.clock.now().astimezone(ZoneInfo("Europe/Rome")).date()
            credential = db.scalar(select(ProfessionalCredential.id).where(ProfessionalCredential.practitioner_id == row.responsible_practitioner_id, ProfessionalCredential.status == "VALID", ProfessionalCredential.verified_at.is_not(None), ProfessionalCredential.valid_from <= day, ProfessionalCredential.valid_until >= day).with_for_update())
            if credential is None:
                raise InvalidStateError()
        return ReportContext(row.id, row.patient_id, row.organization_id, row.responsible_practitioner_id, row.status)
