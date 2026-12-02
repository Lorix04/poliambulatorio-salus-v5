"""Lotto 4 B2 / NEW-01 — the API exposes enough to rebuild an observation correction chain (ADR-037).

Chain: original FINAL -> correction 1 (CORRECTED, replaces original) -> correction 2 (replaces correction 1) -> correction 2
entered in error. Every row carries both links (replaces / superseded_by); historical rows are never altered in value and an
invalidated correction never restores the value it replaced (ADR-037: no automatic restore).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from tests_v2.identity_support import NOW
from tests_v2.test_clinical_record import start_context


def test_three_step_chain_with_invalidated_last_correction_is_traceable_and_never_restored(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
    with identity_database() as db:
        original = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                               value_type="QUANTITY", value_numeric=Decimal("999"), unit_code="/min",
                                               effective_at=NOW - timedelta(minutes=10), status="FINAL", request_id=None)
    with identity_database() as db:
        first = clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                             value_type="QUANTITY", value_numeric=Decimal("99"), unit_code="/min", request_id=None)
    with identity_database() as db:
        second = clinical.correct_observation(db, doctor, public_id=first.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                              value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", request_id=None)
    with identity_database() as db:
        clinical.enter_observation_in_error(db, doctor, public_id=second.public_id, expected_version=1,
                                            reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        items = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]
    by_id = {item["public_id"]: item for item in items}
    o, c1, c2 = (by_id[str(x.public_id)] for x in (original, first, second))
    # links in both directions rebuild the chain original -> c1 -> c2
    assert (o["replaces_public_id"], o["superseded_by_public_id"]) == (None, str(first.public_id))
    assert (c1["replaces_public_id"], c1["superseded_by_public_id"]) == (str(original.public_id), str(second.public_id))
    assert (c2["replaces_public_id"], c2["superseded_by_public_id"]) == (str(first.public_id), None)
    # historical values untouched; the invalidated last correction does not resurrect c1 or the original
    assert o["status"] == "FINAL" and Decimal(str(o["value_numeric"])) == Decimal("999")
    assert c1["status"] == "CORRECTED" and Decimal(str(c1["value_numeric"])) == Decimal("99")
    assert c2["status"] == "ENTERED_IN_ERROR"
    assert [o["is_current"], c1["is_current"], c2["is_current"]] == [False, False, False]
