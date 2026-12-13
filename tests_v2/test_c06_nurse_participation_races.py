"""C06 C051-N-02: deterministic two-transaction races on real PostgreSQL between the end of a Nurse assignment
(``end_participation``: encounter FOR UPDATE, then participant FOR UPDATE, status ENDED) and every Nurse write
(observation create, correction, entered-in-error, allergy create) plus the idempotent replay after the end.

Determinism (same method as test_c051_ext03_revocation_races.py): one transaction is paused on an Event right after its
audit row is written (uncommitted, still holding its locks); the other is started in a second thread and the test waits
until PostgreSQL reports that backend as blocked BY THE PAUSED BACKEND (pg_blocking_pids), then releases the pause.

Expected:
- A, end first: the waiting Nurse write is refused (masked 404, never a 500) and writes nothing;
- B, write first: the write commits (it was authorized when it took the lock); the end then waits and commits after it;
- after the end, a replay of an earlier create with the same Idempotency-Key is answered like an unknown id.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event

import pytest
from sqlalchemy import func, or_, select, text

from app.v2.clinical.models import Allergy, CareRelationship, EncounterParticipant, Observation
from app.v2.identity.errors import InvalidStateError, ResourceNotFoundError
from app.v2.organization.models import StaffMember
from app.v2.shared.idempotency import idempotency_request
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal

NURSE_EVENTS = {"OBSERVATION_CREATED", "OBSERVATION_CORRECTED", "OBSERVATION_ENTERED_IN_ERROR", "CLINICAL_ASSERTION_CREATED"}


def _context(factory, scope="CLINICAL_RECORD"):
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(factory)
    nurse = staff_principal(factory, fixture, "NURSE", "nurse.race@example.com")
    with factory() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with factory() as db:
        participant = clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id,
                                            task_scope=scope, request_id=None)
    with factory() as db:  # an observation of the Nurse, target of the correction and entered-in-error races
        own = clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                          value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", status="FINAL", request_id=None)
    with factory() as db:
        encounter = clinical.encounters.read(db, doctor, public_id=encounter.public_id, request_id=None)
    return dict(fixture=fixture, appointments=_appointments_service(encounters), doctor=doctor, nurse=nurse, clinical=clinical, encounters=encounters, encounter=encounter, code_id=code_id, allergy_id=allergy_id,
                participant=participant, own=own)


def _appointments_service(encounters):
    return encounters.appointments


def _writes(c):
    nurse, clinical, encounter = c["nurse"], c["clinical"], c["encounter"]
    return {
        "observation_save": lambda db: clinical.create_observation(
            db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=c["code_id"], value_type="QUANTITY",
            value_numeric=Decimal("80"), unit_code="/min", status="FINAL", request_id=None),
        "observation_correction": lambda db: clinical.correct_observation(
            db, nurse, public_id=c["own"].public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
            value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", request_id=None),
        "observation_entered_in_error": lambda db: clinical.enter_observation_in_error(
            db, nurse, public_id=c["own"].public_id, expected_version=1, reason_code="DATA_ENTRY_ERROR", request_id=None),
        "allergy_create": lambda db: clinical.create_assertion(
            db, nurse, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=c["allergy_id"],
            payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None),
    }


def _end(c):
    return lambda db: c["clinical"].end_participation(db, c["doctor"], participant_public_id=c["participant"].public_id,
                                                      expected_version=1, request_id="race-end")


def _state(factory, c):
    with factory() as db:
        return {
            "observations": db.execute(select(Observation.public_id, Observation.status, Observation.version).where(
                Observation.encounter_id == c["encounter"].id).order_by(Observation.id)).all(),
            "allergies": db.scalar(select(func.count()).select_from(Allergy).where(Allergy.encounter_id == c["encounter"].id)),
        }


def _participant_status(factory, c):
    with factory() as db:
        return db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id))


def _wait_for_lock_wait(factory, blocker_pid, timeout=10.0):
    deadline = time.monotonic() + timeout
    with factory() as probe:
        while time.monotonic() < deadline:
            waiting = probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                        "AND pid <> pg_backend_pid() AND :blocker = ANY(pg_blocking_pids(pid))"), {"blocker": blocker_pid})
            probe.rollback()
            if waiting:
                return True
            time.sleep(0.02)
    return False


def _pause_on_audit(clinical, monkeypatch, events):
    """Pause the transaction right after it writes one of ``events`` (its locks are held, nothing is committed). The audit
    writer is shared by the clinical and the encounter services, so encounter commands can be paused the same way."""
    reached, go, pid = Event(), Event(), {}
    audit = clinical.audit
    original = audit.append

    def append_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if kwargs.get("event_code") in events and not reached.is_set():
            pid["paused"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15), "the test never released the paused transaction"
        return result

    monkeypatch.setattr(audit, "append", append_then_pause)
    return reached, go, pid


# C06.1 PD-10 (user decision 2026-12-12): a Nurse no longer creates allergies, problems or medications (403 in every state,
# test_c061_pd10_nurse_assertion_create.py), so "allergy_create" left the Nurse WRITES that must succeed or be masked; the
# CLINICAL_RECORD path stays covered by the observation correction and entered-in-error writes.
WRITES = ["observation_save", "observation_correction", "observation_entered_in_error"]


@pytest.mark.parametrize("write", WRITES)
def test_end_in_flight_wins_and_the_waiting_nurse_write_is_refused(identity_database, monkeypatch, write):
    c = _context(identity_database)
    before = _state(identity_database, c)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"ENCOUNTER_PARTICIPANT_ENDED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def end():
            with identity_database() as db:
                return _end(c)(db)
        ending = pool.submit(end)
        assert reached.wait(10), "end_participation never reached its paused point"

        def attempt():
            with identity_database() as db:
                return _writes(c)[write](db)
        writing = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), f"{write} was not blocked by the ending transaction"
        finally:
            go.set()
        ending.result(timeout=15)
        with pytest.raises(ResourceNotFoundError):
            writing.result(timeout=15)
    assert _state(identity_database, c) == before, f"{write} changed data after the assignment ended"
    assert _participant_status(identity_database, c) == "ENDED"


@pytest.mark.parametrize("write", WRITES)
def test_nurse_write_first_commits_and_the_end_waits_for_it(identity_database, monkeypatch, write):
    c = _context(identity_database)
    before = _state(identity_database, c)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, NURSE_EVENTS)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _writes(c)[write](db)
        writing = pool.submit(attempt)
        assert reached.wait(10), f"{write} never reached its paused point"

        def end():
            with identity_database() as db:
                return _end(c)(db)
        ending = pool.submit(end)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "end_participation was not blocked by the Nurse write"
        finally:
            go.set()
        writing.result(timeout=15)
        ending.result(timeout=15)
    assert _state(identity_database, c) != before, f"{write} committed nothing although it held the lock first"
    assert _participant_status(identity_database, c) == "ENDED"
    with identity_database() as db, pytest.raises(ResourceNotFoundError):  # and nothing more after the end
        _writes(c)["observation_save"](db)


def test_replay_after_the_end_is_masked(identity_database):
    c = _context(identity_database)
    nurse, clinical, encounter = c["nurse"], c["clinical"], c["encounter"]
    payload = {"value": "81"}
    request = lambda: idempotency_request("observation.create", nurse, "nurse-race-key-0001", scope=(encounter.public_id,), payload=payload)
    with identity_database() as db:
        first = clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=c["code_id"],
                                            value_type="QUANTITY", value_numeric=Decimal("81"), unit_code="/min", status="FINAL",
                                            request_id=None, idempotency=request())
    with identity_database() as db:
        assert clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=c["code_id"],
                                           value_type="QUANTITY", value_numeric=Decimal("81"), unit_code="/min", status="FINAL",
                                           request_id=None, idempotency=request()).public_id == first.public_id
    with identity_database() as db:
        _end(c)(db)
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.create_observation(db, nurse, encounter_public_id=encounter.public_id, clinical_code_public_id=c["code_id"],
                                    value_type="QUANTITY", value_numeric=Decimal("81"), unit_code="/min", status="FINAL",
                                    request_id=None, idempotency=request())
    assert _state(identity_database, c) == before


# --- Encounter commands of the Doctor that end every Nurse assignment (complete, entered-in-error), both orders ---------
def _encounter_commands(c):
    encounters, doctor, encounter = c["encounters"], c["doctor"], c["encounter"]
    return {
        "complete": ("ENCOUNTER_COMPLETED", lambda db: encounters.complete(db, doctor, public_id=encounter.public_id,
                                                                            expected_version=encounter.version, request_id="race-complete")),
        "entered_in_error": ("ENCOUNTER_ENTERED_IN_ERROR", lambda db: encounters.entered_in_error(
            db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="WRONG_PATIENT", request_id="race-eie")),
    }


@pytest.mark.parametrize("command", ["complete", "entered_in_error"])
@pytest.mark.parametrize("write", ["observation_save", "observation_correction"])  # C06.1 PD-10: was allergy_create
def test_encounter_command_in_flight_wins_over_a_nurse_write(identity_database, monkeypatch, command, write):
    c = _context(identity_database)
    event, run = _encounter_commands(c)[command]
    before = _state(identity_database, c)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {event})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def doctor():
            with identity_database() as db:
                return run(db)
        commanding = pool.submit(doctor)
        assert reached.wait(10), f"{command} never reached its paused point"

        def attempt():
            with identity_database() as db:
                return _writes(c)[write](db)
        writing = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), f"{write} was not blocked by {command}"
        finally:
            go.set()
        commanding.result(timeout=15)
        with pytest.raises((ResourceNotFoundError, InvalidStateError)) as refused:
            writing.result(timeout=15)
    assert _state(identity_database, c) == before
    assert _participant_status(identity_database, c) == "ENDED"
    print(f"C06 {command} vs {write}: refused with {type(refused.value).__name__}")


@pytest.mark.parametrize("command", ["complete", "entered_in_error"])
def test_nurse_write_first_then_the_encounter_command_ends_the_assignment(identity_database, monkeypatch, command):
    c = _context(identity_database)
    event, run = _encounter_commands(c)[command]
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"OBSERVATION_CREATED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        assert reached.wait(10)

        def doctor():
            with identity_database() as db:
                return run(db)
        commanding = pool.submit(doctor)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), f"{command} was not blocked by the Nurse write"
        finally:
            go.set()
        saved = writing.result(timeout=15)
        commanding.result(timeout=15)
    with identity_database() as db:
        payload = c["clinical"].observation_dict(db.scalar(select(Observation).where(Observation.public_id == saved.public_id)), db)
    assert payload["encounter_invalidated"] is (command == "entered_in_error")
    assert payload["is_current"] is (command == "complete")
    assert _participant_status(identity_database, c) == "ENDED"


# --- VITAL_SIGNS scope: same race on the only write that scope allows ----------------------------------------------------
def test_vital_signs_nurse_waiting_write_is_refused_after_the_end(identity_database, monkeypatch):
    c = _context(identity_database, scope="VITAL_SIGNS")
    before = _state(identity_database, c)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"ENCOUNTER_PARTICIPANT_ENDED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def end():
            with identity_database() as db:
                return _end(c)(db)
        ending = pool.submit(end)
        assert reached.wait(10)

        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"])
        finally:
            go.set()
        ending.result(timeout=15)
        with pytest.raises(ResourceNotFoundError):
            writing.result(timeout=15)
    assert _state(identity_database, c) == before


def test_vital_signs_nurse_cannot_correct_or_invalidate_own_value(identity_database):
    """Characterization of BE-44 / G3 (product decision, not changed here): CORRECTION needs CLINICAL_RECORD."""
    c = _context(identity_database, scope="VITAL_SIGNS")
    for name in ("observation_correction", "observation_entered_in_error"):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            _writes(c)[name](db)

# The care-relationship cases (C06-AUTH-01, user decision PD-02) live in test_c06_auth01_nurse_relationship.py.
