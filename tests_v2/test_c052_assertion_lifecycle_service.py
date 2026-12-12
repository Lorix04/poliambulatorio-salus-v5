"""C05.2 ADR-048 §2-§5 — verify (A), correct (B), invalidate (C), resolve (D) clinical assertions, DOCTOR only, from an
acting IN_PROGRESS encounter of the same patient (cross-episode assessment EXT-C051-04), on real PostgreSQL.

Clinical content (methods, reasons, transitions, wording) is a QA/demo placeholder PENDING professional validation
(C05_2_CLINICAL_VALIDATION_MATRIX.md); these tests pin the technical contract only.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.v2.clinical.models import Allergy, AssertionAssessment, CareRelationship, Encounter, MedicationStatement, Problem
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ReasonNotAllowedError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import ClinicalCode, Patient, StaffMember
from tests_v2.identity_support import NOW
from tests_v2.l2_support import nurse, other_organization
from tests_v2.test_c012_final import _codes, _eie, _second_encounter, _started


def _world(factory):
    fixture, doctor, appointments, _relationships, encounters, clinical, _appointment, encounter = _started(factory)
    _hr, pen = _codes(factory, fixture)
    return fixture, doctor, appointments, encounters, clinical, encounter, pen


def _allergy(factory, clinical, doctor, encounter, code, assertion="PRESENT"):
    with factory() as db:
        return clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=code,
                                         payload={"assertion": assertion, "clinical_status": "ACTIVE"}, request_id=None)


def _problem(factory, clinical, doctor, encounter, fixture, onset=None):
    with factory.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category="PROBLEM", system="urn:salus:demo", code=f"PB-{uuid4().hex[:6]}",
                            version_label="1", display="Problema sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(code); db.flush(); code_id = code.public_id
    with factory() as db:
        return clinical.create_assertion(db, doctor, kind="problem", encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                         payload={"status": "ACTIVE", "onset_at": onset}, request_id=None)


def _assess(factory, clinical, principal, acting, kind, public_id, operation, version, **values):
    with factory() as db:
        return clinical.assess_assertion(db, principal, acting_encounter_public_id=acting.public_id, kind=kind, public_id=public_id,
                                         operation=operation, expected_version=version, request_id=None, **values)


def _row(factory, model, public_id):
    with factory() as db:
        return db.scalar(select(model).where(model.public_id == public_id))


def _count(factory, model, **filters):
    with factory() as db:
        statement = select(func.count()).select_from(model)
        for name, value in filters.items():
            statement = statement.where(getattr(model, name) == value)
        return db.scalar(statement)


# ---------------------------------------------------------------- A verify
@pytest.mark.parametrize("outcome", ["CONFIRMED", "REFUTED"])
def test_doctor_verifies_an_allergy_with_a_method_and_history(identity_database, outcome) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    target, replacement = _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1,
                                  method_code="CLINICAL_HISTORY_REVIEW", outcome=outcome)
    assert replacement is None and target.verification_status == outcome and target.version == 2
    stored = _row(identity_database, Allergy, allergy.public_id)
    assert (stored.clinical_status, stored.verification_status, stored.recorder_staff_member_id, stored.encounter_id) == \
        ("ACTIVE", outcome, allergy.recorder_staff_member_id, allergy.encounter_id)  # provenance unchanged
    with identity_database() as db:
        history = list(db.scalars(select(AssertionAssessment).where(AssertionAssessment.allergy_id == stored.id)))
        assert [(h.operation, h.method_code, h.from_verification, h.to_verification, h.target_version) for h in history] == \
            [("VERIFY", "CLINICAL_HISTORY_REVIEW", "UNCONFIRMED", outcome, 2)]
        events = list(db.scalars(select(AuditEvent).where(AuditEvent.event_code == ("ASSERTION_VERIFIED" if outcome == "CONFIRMED" else "ASSERTION_REFUTED"))))
        assert len(events) == 1 and events[0].target_public_id == allergy.public_id
        assert set(events[0].metadata_json) <= {"kind", "operation", "method_code", "reason_code", "acting_encounter_public_id", "replacement_public_id"}
        dto = clinical.assertion_dict(db.get(Allergy, stored.id), db)
    assert dto["verification_status"] == outcome and dto["is_current"] is (outcome == "CONFIRMED") and dto["verification_required"] is False


def test_verify_needs_a_known_method_an_unconfirmed_present_allergy_and_the_current_version(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    with pytest.raises(ReasonNotAllowedError):
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="FREE TEXT", outcome="CONFIRMED")
    with pytest.raises(PreconditionFailedError):
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 7, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    with pytest.raises(InvalidStateError):  # matrix M1: no re-assessment of a confirmed item
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 2, method_code="DOCUMENT_REVIEW", outcome="REFUTED")
    absent = _allergy(identity_database, clinical, doctor, encounter, None, assertion="KNOWN_ABSENT")
    with pytest.raises(InvalidStateError):  # matrix M9
        _assess(identity_database, clinical, doctor, encounter, "allergies", absent.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    assert _count(identity_database, AssertionAssessment) == 1


def test_a_refuted_allergy_leaves_current_views_and_can_be_recorded_again(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="PATIENT_CONFIRMATION", outcome="REFUTED")
    with identity_database() as db:
        current = list(db.scalars(clinical._assertions(Allergy, allergy.patient_id, current_only=True)))
    assert current == []
    again = _allergy(identity_database, clinical, doctor, encounter, pen)
    assert again.public_id != allergy.public_id


# ---------------------------------------------------------------- authorization and masking
def test_only_the_doctor_can_assess(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    assigned = nurse(identity_database, fixture, encounter, "CLINICAL_RECORD", email="nurse.c052@example.com", code="N-C052")
    with pytest.raises(ForbiddenError):
        _assess(identity_database, clinical, assigned, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    assert _row(identity_database, Allergy, allergy.public_id).version == 1


def test_targets_of_another_patient_or_organization_or_unknown_are_the_same_404(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    other_org_id, _loc = other_organization(identity_database, "C052X")
    with identity_database.begin() as db:
        staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == doctor.user_id))
        code_id = db.scalar(select(ClinicalCode.id).where(ClinicalCode.public_id == pen))
        rows = []
        for organization_id in (fixture.organization_id, other_org_id):
            patient = Patient(organization_id=organization_id, first_name="Altro", last_name="Paziente", email=None,
                              date_of_birth=date(1970, 1, 1), status="ACTIVE", created_at=NOW, updated_at=NOW)
            db.add(patient); db.flush()
            row = Allergy(encounter_id=None, patient_id=patient.id, recorder_staff_member_id=staff_id, clinical_code_id=code_id,
                          assertion="PRESENT", clinical_status="ACTIVE", recorded_at=NOW, version=1)
            db.add(row); db.flush(); rows.append(row.public_id)
    for public_id in (*rows, uuid4()):
        with pytest.raises(ResourceNotFoundError):
            _assess(identity_database, clinical, doctor, encounter, "allergies", public_id, "VERIFY", 99, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    assert _count(identity_database, AssertionAssessment) == 0


@pytest.mark.parametrize("relationship_change", ["revoked", "expired"])
def test_a_revoked_or_expired_relationship_masks_the_assessment(identity_database, relationship_change) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    with identity_database.begin() as db:
        values = {"status": "REVOKED", "revoked_at": NOW} if relationship_change == "revoked" else {"valid_until": NOW - timedelta(minutes=1)}
        if relationship_change == "expired":
            db.execute(update(CareRelationship).where(CareRelationship.patient_id == allergy.patient_id).values(valid_from=NOW - timedelta(hours=2)))
        db.execute(update(CareRelationship).where(CareRelationship.patient_id == allergy.patient_id).values(**values))
    with pytest.raises(ResourceNotFoundError):
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    assert _row(identity_database, Allergy, allergy.public_id).verification_status == "UNCONFIRMED"


# ---------------------------------------------------------------- cross-episode (EXT-C051-04)
def test_an_allergy_from_an_invalidated_encounter_is_verified_from_a_new_encounter_without_touching_the_old_one(identity_database) -> None:
    fixture, doctor, appointments, encounters, clinical, first, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, first, pen)
    second = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    _eie(identity_database, encounters, doctor, first)
    with identity_database() as db:
        before = db.get(Encounter, first.id); before_state = (before.status, before.version)
        assert clinical.assertion_dict(db.get(Allergy, allergy.id), db)["verification_required"] is True
    with pytest.raises((InvalidStateError, ResourceNotFoundError)):  # the invalidated encounter is never an acting encounter
        _assess(identity_database, clinical, doctor, first, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    _assess(identity_database, clinical, doctor, second, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    with identity_database() as db:
        after = db.get(Encounter, first.id)
        assert (after.status, after.version) == before_state
        stored = db.get(Allergy, allergy.id)
        assert stored.encounter_id == first.id and stored.verification_status == "CONFIRMED"
        assessment = db.scalar(select(AssertionAssessment).where(AssertionAssessment.allergy_id == allergy.id))
        assert assessment.acting_encounter_id == second.id
        dto = clinical.assertion_dict(stored, db)
    assert dto["verification_required"] is False and dto["source_encounter_invalidated"] is True and dto["is_current"] is True


# ---------------------------------------------------------------- B correct, C invalidate, D resolve
def test_correction_supersedes_the_original_and_requires_verification_of_an_invalidated_origin(identity_database) -> None:
    fixture, doctor, appointments, encounters, clinical, first, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, first, pen)
    second = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    _eie(identity_database, encounters, doctor, first)
    content = {"assertion": "PRESENT", "note": None}
    with pytest.raises(InvalidStateError):  # matrix M10: verify first
        _assess(identity_database, clinical, doctor, second, "allergies", allergy.public_id, "CORRECT", 1, reason_code="TRANSCRIPTION_ERROR",
                clinical_code_public_id=pen, content=content)
    _assess(identity_database, clinical, doctor, second, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    target, replacement = _assess(identity_database, clinical, doctor, second, "allergies", allergy.public_id, "CORRECT", 2,
                                  reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=pen, content=content)
    assert target.clinical_status == "SUPERSEDED" and target.verification_status == "CONFIRMED"
    assert (replacement.clinical_status, replacement.verification_status, replacement.replaces_allergy_id, replacement.encounter_id) == \
        ("ACTIVE", "UNCONFIRMED", allergy.id, second.id)  # matrix M4
    with pytest.raises(ReasonNotAllowedError):
        _assess(identity_database, clinical, doctor, second, "allergies", replacement.public_id, "CORRECT", 1, reason_code="OTHER",
                clinical_code_public_id=pen, content=content)


def test_entered_in_error_needs_an_adr_047_reason_and_is_final(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    with pytest.raises(ReasonNotAllowedError):
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "ENTER_IN_ERROR", 1, reason_code="TRANSCRIPTION_ERROR")
    target, _ = _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "ENTER_IN_ERROR", 1, reason_code="DATA_ENTRY_ERROR")
    assert target.clinical_status == "ENTERED_IN_ERROR" and target.verification_status == "UNCONFIRMED"
    with pytest.raises(InvalidStateError):
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "ENTER_IN_ERROR", 2, reason_code="DATA_ENTRY_ERROR")


def test_resolution_sets_the_date_and_refuses_future_or_pre_onset_dates(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, _pen = _world(identity_database)
    problem = _problem(identity_database, clinical, doctor, encounter, fixture, onset=NOW - timedelta(days=10))
    for bad in (NOW + timedelta(days=400), NOW - timedelta(days=20)):
        with pytest.raises(ReasonNotAllowedError):
            _assess(identity_database, clinical, doctor, encounter, "problems", problem.public_id, "RESOLVE", 1, effective_at=bad)
    target, _ = _assess(identity_database, clinical, doctor, encounter, "problems", problem.public_id, "RESOLVE", 1, effective_at=NOW - timedelta(days=1))
    assert target.status == "RESOLVED" and target.resolved_at == NOW - timedelta(days=1)
    with identity_database() as db:
        assert list(db.scalars(clinical._assertions(Problem, problem.patient_id, current_only=True))) == []


def test_medication_resolution_completes_it(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, _pen = _world(identity_database)
    with identity_database.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category="MEDICATION", system="urn:salus:demo", code="MED-C052",
                            version_label="1", display="Farmaco sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(code); db.flush(); code_id = code.public_id
    with identity_database() as db:
        medication = clinical.create_assertion(db, doctor, kind="medication", encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                               payload={"status": "ACTIVE", "dosage_text": None}, request_id=None)
    target, _ = _assess(identity_database, clinical, doctor, encounter, "medications", medication.public_id, "RESOLVE", 1, effective_at=NOW - timedelta(hours=1))
    assert target.status == "COMPLETED" and target.ended_at == NOW - timedelta(hours=1)
    assert _row(identity_database, MedicationStatement, medication.public_id).status == "COMPLETED"



# ---------------------------------------------------------------- RV04 (clinical safety) and RV03 follow-ups
def test_a_correction_never_changes_allergy_polarity(identity_database) -> None:
    """CS-A2 / M16 (open clinical question): PRESENT -> KNOWN_ABSENT/UNKNOWN is not a transcription correction; until a
    clinician decides, it must go through VERIFY->REFUTED or ENTER_IN_ERROR."""
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    for polarity in ("KNOWN_ABSENT", "UNKNOWN"):
        with pytest.raises(ReasonNotAllowedError):
            _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "CORRECT", 1,
                    reason_code="TRANSCRIPTION_ERROR", content={"assertion": polarity, "note": None})
    with pytest.raises(ReasonNotAllowedError):  # CS-A8 / F6: PRESENT without a code is a 422, not a 409 at flush
        _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "CORRECT", 1,
                reason_code="TRANSCRIPTION_ERROR", content={"assertion": "PRESENT", "note": "x"})
    assert _count(identity_database, AssertionAssessment) == 0
    target, replacement = _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "CORRECT", 1,
                                  reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=pen, content={"assertion": "PRESENT", "note": "nota"})
    assert target.clinical_status == "SUPERSEDED" and replacement.assertion == "PRESENT"


def test_verification_required_is_exposed_for_every_kind(identity_database) -> None:
    """CS-A6: a problem from an invalidated encounter needs verification before B/D, and the DTO says so."""
    fixture, doctor, appointments, encounters, clinical, encounter, _pen = _world(identity_database)
    problem = _problem(identity_database, clinical, doctor, encounter, fixture)
    acting = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    _eie(identity_database, encounters, doctor, encounter)
    with identity_database() as db:
        dto = clinical.assertion_dict(db.scalar(select(Problem).where(Problem.public_id == problem.public_id)), db)
    assert dto["verification_required"] is True
    with pytest.raises(InvalidStateError):
        _assess(identity_database, clinical, doctor, acting, "problems", problem.public_id, "RESOLVE", 1, effective_at=NOW - timedelta(hours=1))


def test_an_assessment_from_a_later_invalidated_encounter_is_flagged_never_reverted(identity_database) -> None:
    """CS-A1 / M15 (open clinical question): the assessment keeps its recorded effect (no automatic revert), but the
    history marks its acting encounter as invalidated and the assertion is flagged for clinical review."""
    fixture, doctor, appointments, encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    acting = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    _assess(identity_database, clinical, doctor, acting, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="REFUTED")
    _eie(identity_database, encounters, doctor, acting)
    with identity_database() as db:
        row = db.scalar(select(Allergy).where(Allergy.public_id == allergy.public_id))
        dto = clinical.assertion_dict(row, db)
    assert row.verification_status == "REFUTED" and row.version == 2  # nothing reverted automatically
    assert dto["history"][0]["acting_encounter_invalidated"] is True
    assert dto["assessment_encounter_invalidated"] is True


def test_alert_only_readers_get_no_staff_history(identity_database) -> None:
    """RV03 F4 / CS-A4: a Nurse reading allergies for alerts gets the lifecycle flags, not staff names or history."""
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1, method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    vitals = nurse(identity_database, fixture, encounter, "VITAL_SIGNS", email="nurse.alerts.c052@example.com", code="C052V")
    with identity_database() as db:
        patient_public_id = db.scalar(select(Patient.public_id).where(Patient.id == fixture.patient_id))
    with identity_database() as db:
        dossier = clinical.dossier(db, vitals, patient_public_id, request_id=None)
    row = next(item for item in dossier["allergies"] if item["public_id"] == str(allergy.public_id))
    assert row["verification_status"] == "CONFIRMED" and row["is_current"] is True
    assert "history" not in row and "recorder" not in row


def test_observation_author_is_shown_to_full_dossier_readers_only(identity_database) -> None:
    """C05.2 §12 / Q-F05: the observation author and recording time reach full-dossier readers (Doctor) so the history
    block can show date, author and provenance; a Nurse task reader gets the values without staff names (RV03 F4)."""
    from decimal import Decimal
    fixture, doctor, _appointments, _encounters, clinical, encounter, _pen = _world(identity_database)
    with identity_database() as db:
        hr = db.scalar(select(ClinicalCode.public_id).where(ClinicalCode.organization_id == fixture.organization_id, ClinicalCode.code == "HR-C012"))
    with identity_database() as db:
        created = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=hr,
                                              value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", status="FINAL", request_id=None)
    vitals = nurse(identity_database, fixture, encounter, "VITAL_SIGNS", email="nurse.obsauthor.c052@example.com", code="C052O")
    with identity_database() as db:
        patient_public_id = db.scalar(select(Patient.public_id).where(Patient.id == fixture.patient_id))
        staff = db.get(StaffMember, created.author_staff_member_id)
        expected = f"{staff.first_name} {staff.last_name}"
    with identity_database() as db:
        full = clinical.dossier(db, doctor, patient_public_id, request_id=None)
    with identity_database() as db:
        task = clinical.dossier(db, vitals, patient_public_id, request_id=None)
    row = next(item for item in full["observations"] if item["public_id"] == str(created.public_id))
    assert row["recorder"] == {"display_name": expected}
    assert row["recorded_at"] == created.recorded_at.isoformat()
    task_row = next(item for item in task["observations"] if item["public_id"] == str(created.public_id))
    assert "recorder" not in task_row
