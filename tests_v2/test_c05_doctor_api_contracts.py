"""C05 Doctor — API input contracts and masked denials.

D-C05-01 (user decision 2026-12-10): clinical invalidation, observation correction and report amendment take a reason
from a closed list (422 otherwise), so free text (possibly clinical or identifying) never reaches audit metadata,
Encounter.error_reason_code or provenance (SEC-F3, D-20). The Health Manager's administrative revocation of a
LONGITUDINAL relationship keeps its own free administrative code (unchanged).
SEC-F7: an assertion cannot be created already ENTERED_IN_ERROR (no reason, no workflow).
SEC-F5: ending another doctor's nurse participation is masked as 404 like an unknown id (permission-matrix 403/404).
Observation DTO carries encounter_public_id so the Doctor UI acts only on rows of the current encounter (FE-42).
"""

from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from pydantic import ValidationError
from sqlalchemy import select

from app.v2.clinical import api as clinical_api
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.organization.models import StaffMember
from app.v2.reports import api as reports_api
from tests_v2.l2_support import second_doctor
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal

INVALIDATION = ("WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD")
CORRECTION = ("TRANSCRIPTION_ERROR", "MEASUREMENT_ERROR", "UNIT_ERROR")
AMENDMENT = ("CLINICAL_CORRECTION", "ADDENDUM", "TRANSCRIPTION_ERROR")
FREE_TEXT = ("Mario Rossi wrong patient", "THERAPY_CLARIFICATION", "wrong_patient", "")


def _body_model(router, path: str, method: str):
    route = next(r for r in router.routes if isinstance(r, APIRoute) and r.path.endswith(path) and method in r.methods)
    assert route.body_field is not None, path
    return route.body_field.field_info.annotation


@pytest.mark.parametrize(("router", "path"), [
    (clinical_api.router, "/encounters/{public_id}/entered-in-error"),
    (clinical_api.router, "/observations/{public_id}/entered-in-error"),
    (reports_api.router, "/reports/{public_id}/entered-in-error"),
])
def test_invalidation_reason_is_a_closed_list(router, path) -> None:
    model = _body_model(router, path, "POST")
    for code in INVALIDATION:
        assert model(reason_code=code).reason_code == code
    for code in FREE_TEXT + CORRECTION[:1]:
        with pytest.raises(ValidationError):
            model(reason_code=code)


def test_observation_correction_reason_is_a_closed_list() -> None:
    model = _body_model(clinical_api.router, "/observations/{public_id}", "PATCH")
    for code in CORRECTION:
        assert model(reason_code=code, value_type="QUANTITY", value_numeric="1").reason_code == code
    for code in FREE_TEXT + ("WRONG_PATIENT",):
        with pytest.raises(ValidationError):
            model(reason_code=code, value_type="QUANTITY", value_numeric="1")


def test_report_amendment_reason_is_a_closed_list() -> None:
    model = _body_model(reports_api.router, "/reports/{public_id}/amendments", "POST")
    for code in AMENDMENT:
        assert model(reason_code=code, body="x", base_version=1).reason_code == code
    for code in FREE_TEXT + ("WRONG_PATIENT",):
        with pytest.raises(ValidationError):
            model(reason_code=code, body="x", base_version=1)


def test_longitudinal_revocation_keeps_its_administrative_reason() -> None:
    # C07 final closure (user approval 2026-12-14): the administrative reason is now a closed list (was free text until rc6);
    # it stays administrative (never clinical) and distinct from the clinical invalidation reasons.
    model = _body_model(clinical_api.router, "/care-relationships/{public_id}/revoke", "POST")
    assert model(reason_code="END_OF_CARE").reason_code == "END_OF_CARE"
    with pytest.raises(ValidationError):
        model(reason_code="CONTINUITY_ENDED")


@pytest.mark.parametrize(("model", "field"), [
    (clinical_api.AllergyInput, "clinical_status"),
    (clinical_api.MedicationInput, "status"),
    (clinical_api.ProblemInput, "status"),
])
def test_an_assertion_is_never_created_already_entered_in_error(model, field) -> None:
    with pytest.raises(ValidationError):
        model(**{field: "ENTERED_IN_ERROR", "clinical_code_public_id": uuid4(), "assertion": "PRESENT"})


def test_ending_another_doctors_participation_is_masked_as_not_found(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, _code_id, _allergy_id = start_context(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.c05@example.com")
    with identity_database() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with identity_database() as db:
        participant = clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    other, _practitioner = second_doctor(identity_database, fixture, email="other.c05@example.com", code="DOC-C05", location_id=fixture.location_id)
    for target in (participant.public_id, uuid4()):  # existing foreign participation and unknown id: same answer
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            clinical.end_participation(db, other, participant_public_id=target, expected_version=1, request_id=None)


def test_observation_dto_names_its_encounter(identity_database) -> None:
    _fixture, doctor, _encounters, clinical, encounter, code_id, _allergy_id = start_context(identity_database)
    with identity_database() as db:
        row = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                          value_type="BOOLEAN", value_boolean=True, status="FINAL", request_id=None)
    with identity_database() as db:
        assert clinical.observation_dict(row, db)["encounter_public_id"] == str(encounter.public_id)
