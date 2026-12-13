"""C06.1 PD-06: a Nurse starts an assigned PLANNED encounter (state-machines.md: the explicit enabling is the ACTIVE
assignment; no new authorization). Concurrency of the start with the revocation of the responsible Doctor's care
relationship and with the deactivation of the responsible practitioner (PD-02a):

- a revocation (or deactivation) in flight wins: the waiting start re-checks and is refused (masked 404), the encounter
  stays PLANNED;
- a start in flight wins: the revocation waits for it (relationship rows FOR SHARE after the encounter lock, the same lock
  order as `_write_context`), then revokes; nothing is rolled back or invalidated.
- C06.1 review C061-SEC-01: the end of the Nurse's own assignment (the explicit enabling) in flight also wins: the
  waiting start re-checks its full visibility after the locks and is refused.
Sequential controls: revoked, deactivated or assignment ended first -> refused; valid -> started. Nothing is changed on relationships,
assignments or the practitioner by the start.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import select, text, update

from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.organization.models import Practitioner, StaffMember
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_encounters import checked_in, staff_principal


def _planned(factory):
    fixture, doctor, _appointments, relationships, encounters, _appointment, encounter = checked_in(factory)
    clinical = ClinicalRecordService(encounters.clock, encounters.audit, encounters, relationships)
    nurse = staff_principal(factory, fixture, "NURSE", "nurse.start@example.com")
    with factory() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with factory() as db:
        participant = clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    with factory() as db:
        encounter = encounters.read(db, doctor, encounter.public_id, request_id=None)
    return dict(doctor=doctor, nurse=nurse, encounters=encounters, relationships=relationships, encounter=encounter,
                clinical=clinical, participant=participant)


def _status(factory, c):
    with factory() as db:
        return db.scalar(select(Encounter.status).where(Encounter.id == c["encounter"].id))


def _start(c):
    return lambda db: c["encounters"].start(db, c["nurse"], public_id=c["encounter"].public_id, expected_version=c["encounter"].version, request_id=None)


def _revoke(c):
    def run(db):
        with db.begin():
            c["relationships"].revoke_for_appointment(db, c["encounter"].appointment_id, c["doctor"], "C061_PD06_REVOCATION")
    return run


def _deactivate(c):
    def run(db):
        with db.begin():
            db.execute(update(Practitioner).where(Practitioner.id == c["encounter"].responsible_practitioner_id).values(status="INACTIVE"))
    return run


def _pause_on_audit(encounters, monkeypatch, codes):
    reached, go, pid = Event(), Event(), {}
    original = encounters.audit.append

    def append_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if kwargs.get("event_code") in codes and not reached.is_set():
            pid["paused"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15)
        return result

    monkeypatch.setattr(encounters.audit, "append", append_then_pause)
    return reached, go, pid


def _relationships_active(factory, c):
    with factory() as db:
        return db.scalar(select(CareRelationship.id).where(CareRelationship.encounter_id == c["encounter"].id, CareRelationship.status == "ACTIVE")) is not None


def test_valid_assignment_and_relationship_allow_the_start(identity_database):
    c = _planned(identity_database)
    with identity_database() as db:
        _start(c)(db)
    assert _status(identity_database, c) == "IN_PROGRESS"


@pytest.mark.parametrize("end", ["revoke", "deactivate"])
def test_start_after_a_committed_end_is_refused(identity_database, end):
    c = _planned(identity_database)
    with identity_database() as db:
        {"revoke": _revoke, "deactivate": _deactivate}[end](c)(db)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _start(c)(db)
    assert _status(identity_database, c) == "PLANNED"


@pytest.mark.parametrize("end", ["revoke", "deactivate"])
def test_end_in_flight_wins_and_the_waiting_start_is_refused(identity_database, monkeypatch, end):
    c = _planned(identity_database)
    started = Event()
    pid = {}

    def ending():
        with identity_database() as db:
            with db.begin():
                if end == "revoke":
                    c["relationships"].revoke_for_appointment(db, c["encounter"].appointment_id, c["doctor"], "C061_PD06_REVOCATION")
                else:
                    db.execute(update(Practitioner).where(Practitioner.id == c["encounter"].responsible_practitioner_id).values(status="INACTIVE"))
                pid["paused"] = db.scalar(text("SELECT pg_backend_pid()"))
                started.set()
                assert go.wait(15)
    go = Event()
    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(ending)
        assert started.wait(10)

        def attempt():
            with identity_database() as db:
                return _start(c)(db)
        starting = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the start did not wait for the uncommitted end"
        finally:
            go.set()
        holder.result(timeout=15)
        with pytest.raises(ResourceNotFoundError):
            starting.result(timeout=15)
    assert _status(identity_database, c) == "PLANNED"


def test_start_in_flight_wins_and_the_revocation_waits_for_it(identity_database, monkeypatch):
    c = _planned(identity_database)
    reached, go, pid = _pause_on_audit(c["encounters"], monkeypatch, {"ENCOUNTER_STARTED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _start(c)(db)
        starting = pool.submit(attempt)
        assert reached.wait(10), "the start never reached its paused point"

        def revoke():
            with identity_database() as db:
                return _revoke(c)(db)
        revoking = pool.submit(revoke)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the revocation was not blocked by the start in flight"
        finally:
            go.set()
        starting.result(timeout=15)
        revoking.result(timeout=15)
    assert _status(identity_database, c) == "IN_PROGRESS"                 # the start committed first, nothing rolled back
    assert not _relationships_active(identity_database, c)                  # then the revocation happened
    with identity_database() as db:                                         # the assignment is not ended by either
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.encounter_id == c["encounter"].id)) == "ACTIVE"


def _end_participation(c):
    def run(db):
        c["clinical"].end_participation(db, c["doctor"], participant_public_id=c["participant"].public_id,
                                        expected_version=c["participant"].version, request_id=None)
    return run


def test_start_after_the_assignment_ended_is_refused(identity_database):
    c = _planned(identity_database)
    with identity_database() as db:
        _end_participation(c)(db)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _start(c)(db)
    assert _status(identity_database, c) == "PLANNED"


def test_assignment_end_in_flight_wins_and_the_waiting_start_is_refused(identity_database, monkeypatch):
    """C061-SEC-01: end_participation locks the encounter row FOR UPDATE and ends the participant without updating the
    encounter, so the start's snapshot EXISTS(assignment) would still be true after the wait; the fresh re-check refuses."""
    c = _planned(identity_database)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"ENCOUNTER_PARTICIPANT_ENDED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def ending():
            with identity_database() as db:
                return _end_participation(c)(db)
        holder = pool.submit(ending)
        assert reached.wait(10), "end_participation never reached its paused point"

        def attempt():
            with identity_database() as db:
                return _start(c)(db)
        starting = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the start did not wait for the uncommitted end"
        finally:
            go.set()
        holder.result(timeout=15)
        with pytest.raises(ResourceNotFoundError):
            starting.result(timeout=15)
    assert _status(identity_database, c) == "PLANNED"


@pytest.mark.parametrize("end", ["deactivate", "end_participation"])
def test_start_in_flight_wins_and_the_other_ends_wait_for_it(identity_database, monkeypatch, end):
    """C06.1 independent review IR-7: the start-first direction for the two other ends. The practitioner deactivation waits
    on the start's practitioner FOR SHARE; end_participation waits on the start's encounter lock. Both then apply."""
    c = _planned(identity_database)
    reached, go, pid = _pause_on_audit(c["encounters"], monkeypatch, {"ENCOUNTER_STARTED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _start(c)(db)
        starting = pool.submit(attempt)
        assert reached.wait(10), "the start never reached its paused point"

        def ending():
            with identity_database() as db:
                if end == "deactivate":
                    return _deactivate(c)(db)
                return _end_participation(c)(db)
        ender = pool.submit(ending)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), f"{end} was not blocked by the start in flight"
        finally:
            go.set()
        starting.result(timeout=15)
        ender.result(timeout=15)
    assert _status(identity_database, c) == "IN_PROGRESS"                 # the start committed first, nothing rolled back
    with identity_database() as db:
        if end == "deactivate":
            assert db.scalar(select(Practitioner.status).where(Practitioner.id == c["encounter"].responsible_practitioner_id)) == "INACTIVE"
        else:
            assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id)) == "ENDED"
