"""C05.2-final M3c / M3b: contract pin for the prudential allergy chain review (frontend `allergyChainReview`).

The review is computed by the Doctor and Nurse pages from fields every allergy reader already receives. These tests pin
that both readers (Doctor full dossier, Nurse alert-only task) get, for every member of a correction chain, the links
(`replaces_public_id`, `superseded_by_public_id`), the status, the invalidation flags and the member's own allergen, on
real PostgreSQL, in the two reproduced scenarios. No staff names or history reach the alert-only reader (RV03 F4).
They are contract pins (expected GREEN before and after the frontend change), not RED tests of a server change.
"""

from __future__ import annotations

from sqlalchemy import select

from app.v2.organization.models import ClinicalCode, Patient
from tests_v2.identity_support import NOW
from tests_v2.l2_support import nurse
from tests_v2.test_c012_final import _eie, _second_encounter
from tests_v2.test_c052_assertion_lifecycle_service import _allergy, _assess, _world


def _second_allergen(factory, fixture):
    with factory.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category="ALLERGY", system="urn:salus:demo", code="AMX-C052F",
                            version_label="1", display="Amoxicillin", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(code); db.flush()
        return code.public_id


def _readers(factory, fixture, clinical, doctor, nurse_encounter, email):
    vitals = nurse(factory, fixture, nurse_encounter, "VITAL_SIGNS", email=email, code=email[:10])
    with factory() as db:
        patient_public_id = db.scalar(select(Patient.public_id).where(Patient.id == fixture.patient_id))
    out = {}
    for name, principal in (("doctor", doctor), ("nurse", vitals)):
        with factory() as db:
            out[name] = {row["public_id"]: row for row in clinical.dossier(db, principal, patient_public_id, request_id=None)["allergies"]}
    return out


def test_m3c_both_readers_receive_the_chain_with_the_invalidated_correction(identity_database) -> None:
    fixture, doctor, appointments, encounters, clinical, first, pen = _world(identity_database)
    amx = _second_allergen(identity_database, fixture)
    original = _allergy(identity_database, clinical, doctor, first, pen)
    acting = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    _target, replacement = _assess(identity_database, clinical, doctor, acting, "allergies", original.public_id, "CORRECT", 1,
                                   reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=amx, content={"assertion": "PRESENT", "note": None})
    _eie(identity_database, encounters, doctor, acting)  # the correcting encounter is invalidated afterwards
    readers = _readers(identity_database, fixture, clinical, doctor, first, "nurse.m3c.c052f@example.com")
    x, y = str(original.public_id), str(replacement.public_id)
    for name, rows in readers.items():
        assert {x, y} <= set(rows), name
        assert (rows[x]["status"], rows[x]["display"], rows[x]["superseded_by_public_id"], rows[x]["assessment_encounter_invalidated"]) == \
            ("SUPERSEDED", "Penicillin", y, True), name
        assert (rows[y]["status"], rows[y]["display"], rows[y]["replaces_public_id"], rows[y]["source_encounter_invalidated"],
                rows[y]["verification_required"]) == ("ACTIVE", "Amoxicillin", x, True, True), name
    assert "history" not in readers["nurse"][x] and "recorder" not in readers["nurse"][y]  # alert-only: no staff names


def test_m3b_both_readers_receive_the_chain_with_the_invalidated_head(identity_database) -> None:
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    amx = _second_allergen(identity_database, fixture)
    original = _allergy(identity_database, clinical, doctor, encounter, pen)
    _target, replacement = _assess(identity_database, clinical, doctor, encounter, "allergies", original.public_id, "CORRECT", 1,
                                   reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=amx, content={"assertion": "PRESENT", "note": None})
    _assess(identity_database, clinical, doctor, encounter, "allergies", replacement.public_id, "ENTER_IN_ERROR", 1, reason_code="DATA_ENTRY_ERROR")
    readers = _readers(identity_database, fixture, clinical, doctor, encounter, "nurse.m3b.c052f@example.com")
    x, y = str(original.public_id), str(replacement.public_id)
    for name, rows in readers.items():
        assert (rows[x]["status"], rows[x]["superseded_by_public_id"], rows[x]["display"]) == ("SUPERSEDED", y, "Penicillin"), name
        assert (rows[y]["status"], rows[y]["replaces_public_id"], rows[y]["is_current"]) == ("ENTERED_IN_ERROR", x, False), name
