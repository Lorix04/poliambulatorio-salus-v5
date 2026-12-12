"""C05 independent-review fixes (RV-SEC, 2026-12-11) on the Doctor clinical record.

C05-S4 (Medium, clinical integrity): a correction replaces the value of the same observation, so it keeps its value
type; a TEXT or BOOLEAN observation is never turned into a number (409 INVALID_STATE, nothing written).
C05-S3 (Low): ending a nurse participation is a DOCTOR command; any other role gets the same 403 whether or not the
participant id exists (no existence oracle).
C05-S1 (Low): the dossier names an observation's encounter only to a doctor who can see that encounter; for any
other encounter the field is null (the Doctor UI only needs it for the encounter on screen).
"""

from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.v2.clinical.models import CareRelationship, Observation
from app.v2.identity.errors import ForbiddenError, InvalidStateError
from app.v2.organization.models import StaffMember
from tests_v2.l2_support import second_doctor
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import VISIT_NOW, staff_principal


def test_a_correction_never_changes_the_value_type(identity_database) -> None:
    _fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        note = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                           value_type="TEXT", value_text="Paziente collaborante", status="FINAL", request_id=None)
    with identity_database() as db, pytest.raises(InvalidStateError):
        clinical.correct_observation(db, doctor, public_id=note.public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
                                     value_type="QUANTITY", value_numeric=125, request_id=None)
    with identity_database() as db:
        persisted = db.get(Observation, note.id)
        assert persisted.version == 1 and persisted.value_text == "Paziente collaborante"
        assert db.scalar(select(Observation.id).where(Observation.replaces_observation_id == note.id)) is None
    with identity_database() as db:  # control: same type is still a valid correction
        corrected = clinical.correct_observation(db, doctor, public_id=note.public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
                                                 value_type="TEXT", value_text="Paziente collaborante e orientato", request_id=None)
    assert corrected.status == "CORRECTED"


def test_a_nurse_cannot_probe_participations(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, _code_id, _allergy_id = start_context(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.c05rv@example.com")
    with identity_database() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with identity_database() as db:
        participant = clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    for target in (participant.public_id, uuid4()):  # existing participation and unknown id: same answer
        with identity_database() as db, pytest.raises(ForbiddenError):
            clinical.end_participation(db, nurse, participant_public_id=target, expected_version=1, request_id=None)


def test_dossier_names_only_encounters_the_doctor_can_see(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                    value_type="QUANTITY", value_numeric=72, status="FINAL", request_id=None)
    other, other_practitioner_id = second_doctor(identity_database, fixture, email="other.c05rv@example.com", code="DOC-C05RV", location_id=fixture.location_id)
    with identity_database.begin() as db:  # continuity access for another doctor, without any episode of their own
        db.add(CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id,
                                practitioner_id=other_practitioner_id, location_id=fixture.location_id,
                                scope_level="LOCATION", source="MANUAL", scope="LONGITUDINAL", status="ACTIVE",
                                valid_from=VISIT_NOW - timedelta(days=1), valid_until=VISIT_NOW + timedelta(days=200),
                                created_by=fixture.principal.user_id, version=1, created_at=VISIT_NOW, updated_at=VISIT_NOW))
    with identity_database() as db:
        foreign = clinical.dossier(db, other, fixture.patient_public_id, request_id=None)["observations"]
    assert foreign and all(row["encounter_public_id"] is None for row in foreign)
    with identity_database() as db:
        own = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]
    assert own and all(row["encounter_public_id"] == str(encounter.public_id) for row in own)
