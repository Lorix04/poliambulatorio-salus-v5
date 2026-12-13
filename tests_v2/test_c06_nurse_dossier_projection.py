"""C06 C051-N-01 backend side: the Nurse task dossier returns, for the observations of the assigned access, the fields the
shared «current» projection needs (code, effective_at, status, correction links, encounter invalidation, is_current) and
no author or recording time (RV03 F4: task readers get no staff names). An older definitive value stays in the payload
as a non-invalidated row: the UI decides it is history (summaryObservations), the server modifies nothing."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from app.v2.organization.models import StaffMember
from tests_v2.test_clinical_record import NOW, start_context
from tests_v2.test_encounters import staff_principal

NEEDED = {"public_id", "code", "display", "value_type", "value_numeric", "unit_code", "effective_at", "status", "version",
          "encounter_public_id", "replaces_public_id", "superseded_by_public_id", "correction_reason_code", "encounter_invalidated", "is_current"}


def test_nurse_dossier_observation_shape_and_invalidated_latest_value(identity_database):
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.projection@example.com")
    with identity_database() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with identity_database() as db:
        clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    with identity_database() as db:
        older = clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY",
                                            value_numeric=Decimal("70"), unit_code="/min", effective_at=NOW - timedelta(minutes=30), status="FINAL", request_id=None)
    with identity_database() as db:
        latest = clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id, value_type="QUANTITY",
                                             value_numeric=Decimal("95"), unit_code="/min", effective_at=NOW, status="FINAL", request_id=None)
    with identity_database() as db:  # the Doctor invalidates the latest value (a VITAL_SIGNS Nurse cannot, BE-44)
        clinical.enter_observation_in_error(db, doctor, public_id=latest.public_id, expected_version=1, reason_code="DATA_ENTRY_ERROR", request_id=None)
    with identity_database() as db:
        patient_public_id = _patient(db, encounter)
    with identity_database() as db:
        rows = clinical.dossier(db, nurse, patient_public_id, request_id=None)["observations"]
    by_id = {row["public_id"]: row for row in rows}
    assert set(by_id) == {str(older.public_id), str(latest.public_id)}
    for row in rows:
        assert NEEDED <= set(row), NEEDED - set(row)
        assert "recorder" not in row and "recorded_at" not in row
    assert by_id[str(latest.public_id)]["status"] == "ENTERED_IN_ERROR" and by_id[str(latest.public_id)]["is_current"] is False
    assert by_id[str(older.public_id)]["status"] == "FINAL" and by_id[str(older.public_id)]["is_current"] is True
    assert rows[0]["public_id"] == str(latest.public_id)  # newest first, as the UI expects


def _patient(db, encounter):
    from app.v2.clinical.models import Encounter
    from app.v2.organization.models import Patient
    patient_id = db.scalar(select(Encounter.patient_id).where(Encounter.public_id == encounter.public_id))
    return db.scalar(select(Patient.public_id).where(Patient.id == patient_id))
