"""C06.1 EXT-C06-04 / BQ-08 (audit-policy.md:38): a Nurse clinical write refused by AUTHORIZATION produces exactly one
ACCESS_DENIED/DENIED event, written in its own transaction (it survives the rollback of the refused write), with constant
metadata (permission_code, reason_code OUT_OF_SCOPE for the masked 404), the requested identifier only and no clinical value
or body; the same record for an existing out-of-scope target and a nonexistent one (no existence oracle).

Validation errors (unknown code), state conflicts (encounter not IN_PROGRESS), stale versions (412), operation conflicts
(OPERATION_PENDING) and unauthenticated requests (401) are NOT authorization denials: no ACCESS_DENIED. No clinical row is
written by a refused write, and a refused token stays ISSUED. The Doctor's denials are unchanged (global audit review: C09).
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.v2.appointments.models import OperationToken
from app.v2.clinical.models import EncounterParticipant, Observation
from app.v2.identity.errors import (ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError)
from app.v2.identity.models import AuditEvent, User
from app.v2.organization.models import StaffMember
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs
from tests_v2.test_c06_nurse_participation_races import _context, _state, _writes
from tests_v2.test_c06_operation_tokens_rev2 import _nurse_setup
from tests_v2.l2_support import second_doctor


def _denials(factory):
    with factory() as db:
        return db.execute(select(AuditEvent.metadata_json, AuditEvent.target_type, AuditEvent.target_public_id,
                                 AuditEvent.active_role_code, AuditEvent.outcome)
                          .where(AuditEvent.event_code == "ACCESS_DENIED").order_by(AuditEvent.id)).all()


def _end_assignment(factory, c):
    with factory.begin() as db:
        db.execute(update(EncounterParticipant).where(EncounterParticipant.public_id == c["participant"].public_id).values(status="ENDED"))


def _save(c, encounter_public_id, code_id=None, value="80"):
    return lambda db: c["clinical"].create_observation(
        db, c["nurse"], encounter_public_id=encounter_public_id, clinical_code_public_id=code_id or c["code_id"], value_type="QUANTITY",
        value_numeric=Decimal(value), unit_code="/min", status="FINAL", request_id=None)


@pytest.mark.parametrize("write,target_type,permission", [
    ("observation_save", "Encounter", "clinical.observation.create"),
    ("observation_correction", "Observation", "clinical.observation.correct"),
    ("observation_entered_in_error", "Observation", "clinical.observation.enter_in_error"),
])
def test_refused_write_after_the_assignment_ended_is_audited_once_without_clinical_content(identity_database, write, target_type, permission):
    c = _context(identity_database)
    _end_assignment(identity_database, c)
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)[write](db)
    assert _state(identity_database, c) == before                                   # nothing written
    rows = _denials(identity_database)
    assert len(rows) == 1, rows
    row = rows[0]
    target = c["encounter"].public_id if target_type == "Encounter" else c["own"].public_id
    assert (row.target_type, row.target_public_id, row.active_role_code, row.outcome) == (target_type, target, "NURSE", "DENIED")
    assert row.metadata_json == {"permission_code": permission, "reason_code": "OUT_OF_SCOPE"}   # no value, no body


def test_nonexistent_and_out_of_scope_targets_give_the_same_record(identity_database):
    c = _context(identity_database)
    _end_assignment(identity_database, c)
    missing_encounter, missing_observation = uuid.uuid4(), uuid.uuid4()
    for run in (_save(c, c["encounter"].public_id), _save(c, missing_encounter)):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            run(db)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["clinical"].enter_observation_in_error(db, c["nurse"], public_id=missing_observation, expected_version=1,
                                                 reason_code="DATA_ENTRY_ERROR", request_id=None)
    rows = _denials(identity_database)
    assert [(r.target_type, r.target_public_id) for r in rows] == [
        ("Encounter", c["encounter"].public_id), ("Encounter", missing_encounter), ("Observation", missing_observation)]
    assert len({str(r.metadata_json) for r in rows[:2]}) == 1                        # identical metadata either way
    assert rows[2].metadata_json == {"permission_code": "clinical.observation.enter_in_error", "reason_code": "OUT_OF_SCOPE"}


def test_another_authors_observation_is_a_role_refusal_audited_once(identity_database):
    c = _context(identity_database)
    with identity_database() as db:   # an observation of the Doctor in the same encounter
        doctors = c["clinical"].create_observation(db, c["doctor"], encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"],
                                                   value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", status="FINAL", request_id=None)
    with identity_database() as db, pytest.raises(ForbiddenError):
        c["clinical"].enter_observation_in_error(db, c["nurse"], public_id=doctors.public_id, expected_version=1,
                                                 reason_code="DATA_ENTRY_ERROR", request_id=None)
    rows = _denials(identity_database)
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in rows] == [
        ("Observation", doctors.public_id, {"permission_code": "clinical.observation.enter_in_error"})]
    with identity_database() as db:
        assert db.scalar(select(Observation.status).where(Observation.public_id == doctors.public_id)) == "FINAL"


def test_non_authorization_errors_are_not_access_denied(identity_database):
    c = _context(identity_database)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):                    # unknown clinical code
        _save(c, c["encounter"].public_id, code_id=uuid.uuid4())(db)
    with identity_database() as db, pytest.raises(PreconditionFailedError):                  # stale version (412)
        c["clinical"].correct_observation(db, c["nurse"], public_id=c["own"].public_id, expected_version=99, reason_code="TRANSCRIPTION_ERROR",
                                          value_type="QUANTITY", value_numeric=Decimal("71"), unit_code="/min", request_id=None)
    with identity_database() as db:
        c["encounters"].complete(db, c["doctor"], public_id=c["encounter"].public_id, expected_version=c["encounter"].version, request_id=None)
    assert _denials(identity_database) == []                    # neither the unknown code nor the stale version is a denial
    # Completing the encounter ends its participations: the Nurse's next write is the masked 404 of an ended assignment, an
    # authorization refusal, audited exactly once.
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _save(c, c["encounter"].public_id)(db)
    assert [r.metadata_json for r in _denials(identity_database)] == [{"permission_code": "clinical.observation.create", "reason_code": "OUT_OF_SCOPE"}]


def test_http_denial_keeps_the_token_issued_and_401_and_operation_pending_are_not_audited(identity_database, runtime_settings):
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        token = _issue(client, headers, encounter)
        second = client.post("/api/v2/operations", headers=headers, json={
            "operation": "clinical.observation.create", "target_type": "Encounter", "target_public_id": str(encounter.public_id)})
        assert second.status_code == 409 and second.json()["code"] == "OPERATION_PENDING"     # not a denial
        with identity_database.begin() as db:
            db.execute(update(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id).values(status="ENDED"))
        refused = _obs(client, headers, encounter, token["key"], code_id)
        anonymous = TestClient(app).post(f"/api/v2/encounters/{encounter.public_id}/observations", json={})
    assert refused.status_code == 404 and anonymous.status_code in (401, 403)
    with identity_database() as db:
        assert db.scalar(select(OperationToken.status).where(OperationToken.public_id == uuid.UUID(token["operation_id"]))) == "ISSUED"
    rows = _denials(identity_database)
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in rows] == [
        ("Encounter", encounter.public_id, {"permission_code": "clinical.observation.create", "reason_code": "OUT_OF_SCOPE"})]
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 0


def test_doctor_denials_follow_the_same_rule(identity_database):
    c = _context(identity_database)
    other_doctor, _practitioner = second_doctor(identity_database, c["fixture"], email="doctor.other.bq08@example.com", code="BQ08D",
                                                location_id=c["fixture"].location_id)   # own Practitioner, not responsible
    with identity_database() as db, pytest.raises((ResourceNotFoundError, InvalidStateError)):
        c["clinical"].create_observation(db, other_doctor, encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"],
                                         value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", status="FINAL", request_id=None)
    # C09, the cross-role review this test was waiting for (before: no event): the same record as the Nurse's refusal.
    assert [(r.target_type, r.target_public_id, r.metadata_json, r.active_role_code) for r in _denials(identity_database)] == [
        ("Encounter", c["encounter"].public_id, {"permission_code": "clinical.observation.create", "reason_code": "OUT_OF_SCOPE"}, "DOCTOR")]


@pytest.mark.parametrize("write", ["correct", "enter_in_error"])
def test_role_refusal_on_another_authors_observation_precedes_version_and_state_checks(identity_database, write):
    """C061-SEC-02: a Nurse acting on the Doctor's observation is refused by role (403, one event) even with a stale
    If-Match or an already invalidated target; the 412/409 must not hide the authorization refusal."""
    c = _context(identity_database)
    with identity_database() as db:
        doctors = c["clinical"].create_observation(db, c["doctor"], encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"],
                                                   value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", status="FINAL", request_id=None)
    permission = {"correct": "clinical.observation.correct", "enter_in_error": "clinical.observation.enter_in_error"}[write]

    def refuse(version):
        with identity_database() as db, pytest.raises(ForbiddenError):
            if write == "correct":
                c["clinical"].correct_observation(db, c["nurse"], public_id=doctors.public_id, expected_version=version, reason_code="TRANSCRIPTION_ERROR",
                                                  value_type="QUANTITY", value_numeric=Decimal("71"), unit_code="/min", request_id=None)
            else:
                c["clinical"].enter_observation_in_error(db, c["nurse"], public_id=doctors.public_id, expected_version=version,
                                                         reason_code="DATA_ENTRY_ERROR", request_id=None)
    refuse(99)                                                                       # stale If-Match
    with identity_database() as db:                                                  # the Doctor invalidates it
        c["clinical"].enter_observation_in_error(db, c["doctor"], public_id=doctors.public_id, expected_version=1,
                                                 reason_code="DATA_ENTRY_ERROR", request_id=None)
    refuse(2)                                                                        # already ENTERED_IN_ERROR
    rows = _denials(identity_database)
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in rows] == [
        ("Observation", doctors.public_id, {"permission_code": permission})] * 2


def test_refused_replay_of_a_consumed_token_is_not_audited(identity_database, runtime_settings):
    """C061-SEC-03 (documented exclusion): replaying an already consumed key after the assignment ended is refused with the
    masked 404 by the replay re-authorization and is deliberately not an ACCESS_DENIED event (api-contracts C06.1)."""
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        token = _issue(client, headers, encounter)
        first = _obs(client, headers, encounter, token["key"], code_id)
        with identity_database.begin() as db:
            db.execute(update(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id).values(status="ENDED"))
        replay = _obs(client, headers, encounter, token["key"], code_id)
    assert first.status_code == 201 and replay.status_code == 404
    assert _denials(identity_database) == []
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_refused_replay_after_the_staff_profile_left_service_is_not_audited(identity_database, runtime_settings):
    """C09 (mutant M11): when the replay cannot even resolve the caller's staff profile (no longer ACTIVE), the replay
    re-authorization still answers the masked 404 and records nothing: the exclusion does not depend on why the result is gone."""
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        token = _issue(client, headers, encounter)
        first = _obs(client, headers, encounter, token["key"], code_id)
        with identity_database.begin() as db:
            user_id = db.scalar(select(User.id).where(User.email == "nurse.rev2@example.com"))
            db.execute(update(StaffMember).where(StaffMember.user_id == user_id).values(status="INACTIVE"))
        replay = _obs(client, headers, encounter, token["key"], code_id)
    assert first.status_code == 201 and replay.status_code == 404
    assert _denials(identity_database) == []
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1
