"""C01.2 Lot 1C (NEW-01/FE-41 backend): observation DTOs expose correction provenance and currency (ADR-037)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from tests_v2.identity_support import NOW
from tests_v2.test_clinical_record import start_context


def test_dossier_observations_expose_supersession_and_current_flag(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)

    def create(value, status="FINAL", minutes=0):
        with identity_database() as db:
            return clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                               value_type="QUANTITY", value_numeric=Decimal(value), unit_code="/min",
                                               effective_at=NOW - timedelta(minutes=minutes), status=status, request_id=None)

    old = create("70", minutes=30)
    wrong = create("999", minutes=10)
    with identity_database() as db:
        replacement = clinical.correct_observation(db, doctor, public_id=wrong.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                                   value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", request_id=None)
    invalid = create("555", minutes=5)
    with identity_database() as db:
        clinical.enter_observation_in_error(db, doctor, public_id=invalid.public_id, expected_version=1, reason_code="WRONG_PATIENT", request_id=None)
    preliminary = create("71", status="PRELIMINARY", minutes=1)

    with identity_database() as db:
        items = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]
    by_id = {item["public_id"]: item for item in items}
    assert by_id[str(wrong.public_id)]["status"] == "FINAL"  # storage keeps the original FINAL (BY DESIGN)
    assert by_id[str(wrong.public_id)]["superseded_by_public_id"] == str(replacement.public_id)
    assert by_id[str(wrong.public_id)]["is_current"] is False
    assert by_id[str(replacement.public_id)]["replaces_public_id"] == str(wrong.public_id)
    assert by_id[str(replacement.public_id)]["superseded_by_public_id"] is None
    assert by_id[str(replacement.public_id)]["is_current"] is True
    assert by_id[str(invalid.public_id)]["is_current"] is False
    assert by_id[str(preliminary.public_id)]["is_current"] is True and by_id[str(preliminary.public_id)]["status"] == "PRELIMINARY"
    assert by_id[str(old.public_id)]["is_current"] is True and by_id[str(old.public_id)]["replaces_public_id"] is None
    # deterministic order: effective_at desc, then the replacement before the superseded original
    order = [item["public_id"] for item in items]
    assert order == [str(preliminary.public_id), str(invalid.public_id), str(replacement.public_id), str(wrong.public_id), str(old.public_id)]
