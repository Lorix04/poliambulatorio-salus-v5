"""Phase 10 structured clinical record and Nurse task-scope tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.v2.clinical.models import Allergy, Observation
from app.v2.clinical.api import ParticipantInput, router as clinical_router
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import ClinicalCode, Organization, StaffMember
from tests_v2.identity_support import NOW
from tests_v2.test_encounters import checked_in, staff_principal


def start_context(factory):
    fixture, doctor, _appointments, relationships, encounters, _appointment, encounter = checked_in(factory)
    with factory() as db:
        encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    clinical = ClinicalRecordService(encounters.clock, encounters.audit, encounters, relationships)
    with factory.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category="OBSERVATION", system="urn:salus:demo", code="HR", version_label="1", display="Heart rate", status="ACTIVE", created_at=NOW, updated_at=NOW)
        allergy_code = ClinicalCode(organization_id=fixture.organization_id, category="ALLERGY", system="urn:salus:demo", code="PEN", version_label="1", display="Penicillin", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([code, allergy_code]); db.flush()
        code_id, allergy_id = code.public_id, allergy_code.public_id
    return fixture, doctor, encounters, clinical, encounter, code_id, allergy_id


def test_structured_observation_and_correction_preserve_provenance(identity_database) -> None:
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        original = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", effective_at=NOW, status="FINAL", request_id="obs")
    with identity_database() as db:
        encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, request_id=None)
    with identity_database() as db, pytest.raises(InvalidStateError):
        clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY", value_numeric=Decimal("73"), status="FINAL", request_id=None)
    with identity_database() as db:
        corrected = clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="TRANSCRIPTION", value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", request_id="corr")
    assert corrected.status == "CORRECTED" and corrected.replaces_observation_id == original.id
    with identity_database() as db:
        persisted = db.get(Observation, original.id)
        assert persisted.status == "FINAL" and persisted.value_numeric == Decimal("72") and persisted.version == 2
    with identity_database() as db:
        dossier = clinical.dossier(db, doctor, fixture.patient_public_id, request_id="read")
        assert len(dossier["observations"]) == 2
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.event_code.in_(("OBSERVATION_CREATED", "OBSERVATION_CORRECTED")))))
        assert len(events) == 2 and all(event.metadata_json == {} for event in events)


def test_observation_typed_value_constraint_rejects_mixed_payload(identity_database) -> None:
    _fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db, pytest.raises(IntegrityError):
        clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY", value_numeric=Decimal("1"), value_text="not allowed", status="FINAL", request_id=None)


def test_allergy_tri_state_and_present_code_constraint(identity_database) -> None:
    _fixture, doctor, _encounters, clinical, encounter, _code_id, allergy_id = start_context(identity_database)
    with identity_database() as db:
        unknown = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=None, payload={"assertion":"UNKNOWN", "clinical_status":"ACTIVE", "note":None}, request_id=None)
    assert unknown.assertion == "UNKNOWN"
    with identity_database() as db:
        present = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=allergy_id, payload={"assertion":"PRESENT", "clinical_status":"ACTIVE", "note":"rash"}, request_id=None)
    assert present.assertion == "PRESENT"
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(Allergy(encounter_id=encounter.id, patient_id=encounter.patient_id, recorder_staff_member_id=present.recorder_staff_member_id, clinical_code_id=None, assertion="PRESENT", clinical_status="ACTIVE", recorded_at=NOW, version=1))
        db.commit()


def test_nurse_task_scope_allows_vitals_but_not_other_clinical_assertions(identity_database) -> None:
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.clinical@example.com")
    with identity_database() as db:
        staff = db.scalar(select(StaffMember).where(StaffMember.user_id == nurse.user_id))
        staff_public_id = staff.public_id
    with identity_database() as db:
        participant = clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    with identity_database() as db:
        observation = clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="BOOLEAN", value_boolean=True, status="FINAL", request_id=None)
    assert observation.author_staff_member_id == participant.staff_member_id
    # C06.1 PD-10 (user decision 2026-12-12): refused by role (403) before any scope check; it was the masked 404 of the scope.
    with identity_database() as db, pytest.raises(ForbiddenError):
        clinical.create_assertion(db, nurse, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=allergy_id, payload={"assertion":"PRESENT", "clinical_status":"ACTIVE", "note":None}, request_id=None)
    with identity_database() as db:
        clinical.end_participation(db, doctor, participant_public_id=participant.public_id, expected_version=1, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="BOOLEAN", value_boolean=False, status="FINAL", request_id=None)


def test_nurse_assignment_requires_active_nurse_role_and_known_task_scope(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, _code_id, _allergy_id = start_context(identity_database)
    non_nurse = staff_principal(identity_database, fixture, "RECEPTION", "not-a-nurse@example.com")
    nurse = staff_principal(identity_database, fixture, "NURSE", "valid-nurse@example.com")
    with identity_database() as db:
        non_nurse_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == non_nurse.user_id))
        nurse_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=non_nurse_id, task_scope="VITAL_SIGNS", request_id=None)
    with identity_database() as db, pytest.raises(InvalidStateError):
        clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=nurse_id, task_scope="ALL_CLINICAL_DATA", request_id=None)


def test_cross_organization_clinical_code_is_masked(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, _code_id, _allergy_id = start_context(identity_database)
    with identity_database.begin() as db:
        other_org = Organization(code="OTHER-CLINICAL", name="Other clinical org", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other_org)
        db.flush()
        other_code = ClinicalCode(organization_id=other_org.id, category="OBSERVATION", system="urn:salus:other", code="FOREIGN", version_label="1", display="Foreign code", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other_code)
        db.flush()
        other_code_id = other_code.public_id
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=other_code_id, value_type="BOOLEAN", value_boolean=True, status="FINAL", request_id=None)


def test_clinical_http_contract_restricts_task_scope_and_correction_is_200() -> None:
    with pytest.raises(ValidationError):
        ParticipantInput(staff_public_id="00000000-0000-4000-8000-000000000001", task_scope="ALL_CLINICAL_DATA")
    correction = next(
        route
        for route in clinical_router.routes
        if route.path == "/api/v2/observations/{public_id}" and "PATCH" in route.methods
    )
    assert correction.status_code == 200


@pytest.mark.parametrize("role", ["PATIENT", "RECEPTION", "SYSADMIN", "AUDITOR", "HEALTH_MANAGER"])
def test_non_clinical_roles_cannot_read_clinical_dossier(identity_database, role) -> None:
    fixture, doctor, _encounters, clinical, _encounter, _code_id, _allergy_id = start_context(identity_database)
    patient = doctor.__class__(doctor.user_id, doctor.user_public_id, None, doctor.active_user_role_id, role, frozenset(), fixture.organization_id, fixture.location_id)
    with identity_database() as db, pytest.raises(ForbiddenError):
        clinical.dossier(db, patient, fixture.patient_public_id, request_id=None)


def test_known_patient_uuid_without_current_relationship_is_masked(identity_database) -> None:
    fixture, doctor, _encounters, clinical, _encounter, _code_id, _allergy_id = start_context(identity_database)
    from datetime import date
    from app.v2.organization.models import Patient
    with identity_database.begin() as db:
        other = Patient(organization_id=fixture.organization_id, first_name="Other", last_name="Patient", date_of_birth=date(1990, 1, 1), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other); db.flush(); other_id = other.public_id
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, doctor, other_id, request_id=None)


def test_pre_visit_dossier_exposes_only_minimal_demographics_and_alerts(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, allergy_id = start_context(identity_database)
    with identity_database() as db:
        clinical.create_observation(
            db,
            doctor,
            encounter_public_id=encounter.public_id,
            clinical_code_public_id=code_id,
            value_type="QUANTITY",
            value_numeric=Decimal("72"),
            status="FINAL",
            request_id=None,
        )
    with identity_database() as db:
        clinical.create_assertion(
            db,
            doctor,
            kind="allergy",
            encounter_public_id=encounter.public_id,
            clinical_code_public_id=allergy_id,
            payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": "rash"},
            request_id=None,
        )
    from app.v2.clinical.models import CareRelationship
    with identity_database.begin() as db:
        relationship = db.scalar(
            select(CareRelationship).where(CareRelationship.status == "ACTIVE")
        )
        relationship.scope = "PRE_VISIT"

    with identity_database() as db:
        dossier = clinical.dossier(db, doctor, fixture.patient_public_id, request_id="pre-visit")

    assert dossier["patient"]["public_id"] == str(fixture.patient_public_id)
    assert len(dossier["allergies"]) == 1
    assert dossier["observations"] == []
    assert dossier["medications"] == []
    assert dossier["problems"] == []


def test_expired_relationship_removes_doctor_dossier_access(identity_database) -> None:
    fixture, doctor, _encounters, clinical, _encounter, _code_id, _allergy_id = start_context(identity_database)
    from app.v2.clinical.models import CareRelationship
    with identity_database.begin() as db:
        relationship = db.scalar(select(CareRelationship).where(CareRelationship.status == "ACTIVE"))
        relationship.valid_until = clinical.clock.now()
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)


def test_two_simultaneous_final_corrections_have_one_winner(identity_database) -> None:
    _fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        original = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY", value_numeric=Decimal("72"), status="FINAL", request_id=None)

    def correct(value):
        with identity_database() as db:
            try:
                clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="RACE", value_type="QUANTITY", value_numeric=Decimal(value), request_id=None)
                return "won"
            except (IntegrityError, PreconditionFailedError):
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(correct, ("70", "71")))
    assert outcomes.count("won") == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Observation).where(Observation.replaces_observation_id == original.id)) == 1


def test_entered_in_error_preserves_observation_and_audit_is_atomic(identity_database, monkeypatch) -> None:
    _fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        original = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="TEXT", value_text="initial assertion", status="FINAL", request_id=None)
    original_append = clinical.audit.append
    def fail_audit(db, **kwargs):
        if kwargs["event_code"] == "OBSERVATION_ENTERED_IN_ERROR":
            raise RuntimeError("audit unavailable")
        return original_append(db, **kwargs)
    monkeypatch.setattr(clinical.audit, "append", fail_audit)
    with identity_database() as db, pytest.raises(RuntimeError):
        clinical.enter_observation_in_error(db, doctor, public_id=original.public_id, expected_version=1, reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        row = db.get(Observation, original.id)
        assert (row.status, row.value_text, row.version) == ("FINAL", "initial assertion", 1)
