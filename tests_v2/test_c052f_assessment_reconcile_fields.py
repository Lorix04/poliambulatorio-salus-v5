"""C05.2-final EXT-C052-01: the data the Doctor page needs to reconcile an uncertain / 412 A-D command exactly.

An A-D command carries If-Match on the version read (expected_version), so the only history entry it can ever produce is
the one with ``target_version == expected_version + 1``. The history therefore exposes, for full-dossier readers only:
- ``target_version`` (already stored in assertion_assessments, not new information);
- ``actor.is_self`` (whether the reader is the author: the reader already knows who they are);
and every assertion row exposes ``clinical_code_public_id`` (a catalogue id, as already used by the create forms), so a
CORRECT can be compared with the replacement it produced. Two distinct authorized doctors, real PostgreSQL, concurrent.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from app.v2.identity.errors import PreconditionFailedError
from app.v2.organization.models import Patient
from tests_v2.l2_support import nurse
from tests_v2.test_c051_ext03_revocation_races import _wait_for_lock_wait
from tests_v2.test_c052_races import _pause_assessment, _second_doctor_on, _world


def _dossier_row(factory, clinical, principal, fixture, public_id):
    with factory() as db:
        patient = db.scalar(select(Patient.public_id).where(Patient.id == fixture.patient_id))
    with factory() as db:
        rows = clinical.dossier(db, principal, patient, request_id=None)["allergies"]
    return {row["public_id"]: row for row in rows}, next(row for row in rows if row["public_id"] == str(public_id))


def _assess(factory, clinical, principal, acting, allergy, version, **values):
    with factory() as db:
        return clinical.assess_assertion(db, principal, acting_encounter_public_id=acting.public_id, kind="allergies", public_id=allergy.public_id,
                                         expected_version=version, request_id=None, **values)


def test_two_doctors_concurrently_each_reader_sees_who_produced_the_version(identity_database, monkeypatch) -> None:
    fixture, doctor, appointments, _r, encounters, clinical, encounter, allergy = _world(identity_database)
    doctor_b, acting_b = _second_doctor_on(identity_database, fixture, doctor, appointments, encounters)
    paused, go, pid = _pause_assessment(clinical, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_assess, identity_database, clinical, doctor, encounter, allergy, 1, operation="VERIFY",
                            method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
        assert paused.wait(10)
        second = pool.submit(_assess, identity_database, clinical, doctor_b, acting_b, allergy, 1, operation="VERIFY",
                             method_code="PATIENT_CONFIRMATION", outcome="CONFIRMED")
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"])
        finally:
            go.set()
        first.result(timeout=15)
        with pytest.raises(PreconditionFailedError):
            second.result(timeout=15)
    _all, as_a = _dossier_row(identity_database, clinical, doctor, fixture, allergy.public_id)
    _all, as_b = _dossier_row(identity_database, clinical, doctor_b, fixture, allergy.public_id)
    assert [(e["operation"], e["method_code"], e["target_version"], e["actor"]["is_self"]) for e in as_a["history"]] == \
        [("VERIFY", "DOCUMENT_REVIEW", 2, True)]
    assert [(e["target_version"], e["actor"]["is_self"]) for e in as_b["history"]] == [(2, False)]  # B's request was not applied
    assert as_a["history"][0]["actor"]["display_name"] == as_b["history"][0]["actor"]["display_name"]  # names unchanged


def test_a_correction_exposes_the_replacement_code_for_comparison(identity_database) -> None:
    fixture, doctor, _appointments, _r, _encounters, clinical, encounter, allergy = _world(identity_database)
    with identity_database() as db:
        from app.v2.clinical.models import Allergy
        from app.v2.organization.models import ClinicalCode
        code = db.scalar(select(ClinicalCode.public_id).join(Allergy, Allergy.clinical_code_id == ClinicalCode.id).where(Allergy.id == allergy.id))
    _target, replacement = _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="CORRECT", reason_code="TRANSCRIPTION_ERROR",
                                   clinical_code_public_id=code, content={"assertion": "PRESENT", "note": None})
    rows, original = _dossier_row(identity_database, clinical, doctor, fixture, allergy.public_id)
    entry = original["history"][-1]
    assert (entry["operation"], entry["reason_code"], entry["target_version"], entry["actor"]["is_self"]) == ("CORRECT", "TRANSCRIPTION_ERROR", 2, True)
    assert rows[entry["replacement_public_id"]]["clinical_code_public_id"] == str(code) == original["clinical_code_public_id"]


def test_alert_only_readers_still_get_no_history_and_no_self_flag(identity_database) -> None:
    fixture, doctor, _appointments, _r, _encounters, clinical, encounter, allergy = _world(identity_database)
    _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="VERIFY", method_code="DOCUMENT_REVIEW", outcome="CONFIRMED")
    vitals = nurse(identity_database, fixture, encounter, "VITAL_SIGNS", email="nurse.rec.c052f@example.com", code="C052FR")
    _all, row = _dossier_row(identity_database, clinical, vitals, fixture, allergy.public_id)
    assert "history" not in row and "recorder" not in row
