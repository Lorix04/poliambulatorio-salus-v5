"""C05.2 C051-BL-TEST-KEYISO (C051-S5): key isolation between two users who BOTH may write on the same encounter.

The C05.1 test used a second doctor without visibility, so it passed for visibility reasons. Here the Doctor and a Nurse
assigned with VITAL_SIGNS scope can both create observations on the same IN_PROGRESS encounter. The same
Idempotency-Key with the same body from the second user must never return the first user's result: the record is per
user (unique user, endpoint, key), so the Nurse's command is a new, independent write.
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select

from app.v2.appointments.models import IdempotencyRecord
from app.v2.clinical.models import Observation
from app.v2.shared.idempotency import idempotency_request
from tests_v2.l2_support import nurse
from tests_v2.test_clinical_record import start_context

KEY = "c052-keyiso-0000000001"


def _create(factory, clinical, principal, encounter, code_id):
    payload = {"clinical_code_public_id": str(code_id), "value_type": "QUANTITY", "value_numeric": "72", "unit_code": "/min", "status": "FINAL"}
    request = idempotency_request("clinical.observation.create", principal, KEY, scope=(encounter.public_id,), payload=payload)
    with factory() as db:
        return clinical.create_observation(db, principal, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                           value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", status="FINAL",
                                           request_id=None, idempotency=request), request


def test_the_same_key_from_two_authorized_users_never_shares_a_result(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
    vitals_nurse = nurse(identity_database, fixture, encounter, "VITAL_SIGNS", email="nurse.keyiso.c052@example.com", code="C052N")
    by_doctor, doctor_request = _create(identity_database, clinical, doctor, encounter, code_id)
    by_nurse, nurse_request = _create(identity_database, clinical, vitals_nurse, encounter, code_id)
    assert doctor_request.replayed is False and nurse_request.replayed is False
    assert by_nurse.public_id != by_doctor.public_id  # same visibility, same key, same body: still two independent writes
    replay, replay_request = _create(identity_database, clinical, vitals_nurse, encounter, code_id)
    assert replay_request.replayed is True and replay.public_id == by_nurse.public_id  # each user replays only their own
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Observation).where(Observation.encounter_id == encounter.id)) == 2
        owners = db.scalars(select(IdempotencyRecord.user_id).where(IdempotencyRecord.idempotency_key == KEY)).all()
        assert sorted(owners) == sorted({doctor.user_id, vitals_nurse.user_id})
