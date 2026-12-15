"""C05.2 EXT-C05-03 gaps + ADR-048 §5: deterministic two-transaction races on real PostgreSQL.

Same harness as test_c051_ext03_revocation_races (review DB L-5): one transaction is paused on an Event while it holds
its locks; the competing command runs in a second thread; the test waits until PostgreSQL reports that backend as
blocked BY THE PAUSED BACKEND (pg_blocking_pids), then releases the pause. Every loser must be refused with a domain
error (masked 404, 409 InvalidState or 412) and never a 500 / deadlock, and must write nothing.

Covered:
- assessment vs invalidation of the acting encounter, both orders;
- assessment vs invalidation of the TARGET's (older) encounter in flight: the relationship FOR SHARE lock waits, then
  the assessment succeeds on the now invalidated-origin allergy (cross-episode, EXT-C051-04), the old encounter untouched;
- assessment vs an independent revocation path (Health Manager revoking a LONGITUDINAL relationship of the same pair):
  no deadlock, the assessment proceeds on its ACTIVE_CARE relationship;
- amendment vs invalidation, both orders: the invalidation is refused (a finalized report exists), the amendment once;
- idempotent replay concurrent with an uncommitted revocation: ordered before it (original result, no write); after the
  commit the replay is masked; never a second row;
- two doctors assessing the same allergy concurrently: exactly one wins, the other gets 412 (optimistic concurrency
  re-checked under the row lock, populate_existing).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event

import pytest
from sqlalchemy import func, select, text, update

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import Allergy, AssertionAssessment, CareRelationship, Encounter, Observation
from app.v2.identity.errors import InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.reports.models import Report
from app.v2.shared.idempotency import idempotency_request
from tests_v2.l2_support import longitudinal, second_doctor
from tests_v2.test_c012_final import _codes, _second_encounter, _started
from tests_v2.test_c051_ext03_revocation_races import _context, _paused_invalidation, _wait_for_lock_wait
from tests_v2.test_encounters import staff_principal


def _world(factory):
    fixture, doctor, appointments, relationships, encounters, clinical, _appointment, encounter = _started(factory)
    _hr, pen = _codes(factory, fixture)
    with factory() as db:
        allergy = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=pen,
                                            payload={"assertion": "PRESENT", "clinical_status": "ACTIVE"}, request_id=None)
    return fixture, doctor, appointments, relationships, encounters, clinical, encounter, allergy


def _verify(factory, clinical, principal, acting, allergy, version=1):
    with factory() as db:
        return clinical.assess_assertion(db, principal, acting_encounter_public_id=acting.public_id, kind="allergies",
                                         public_id=allergy.public_id, operation="VERIFY", expected_version=version,
                                         method_code="DOCUMENT_REVIEW", outcome="CONFIRMED", request_id=None)


def _eie(factory, encounters, doctor, encounter):
    with factory() as db:
        current = db.scalar(select(Encounter.version).where(Encounter.id == encounter.id))
    with factory() as db:
        return encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=current,
                                           reason_code="WRONG_PATIENT", request_id="race-eie")


def _assessments(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AssertionAssessment))


def _pause_assessment(clinical, monkeypatch):
    """Pause the first assessment right after its audit row (all its locks held, uncommitted)."""
    paused, go, pid = Event(), Event(), {}
    original = clinical.audit.append

    def append_then_pause(db, **kwargs):
        event = original(db, **kwargs)
        if kwargs["event_code"].startswith("ASSERTION_") and not paused.is_set():
            pid["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
            paused.set()
            assert go.wait(15), "the test never released the assessment"
        return event

    monkeypatch.setattr(clinical.audit, "append", append_then_pause)
    return paused, go, pid


# ---------------------------------------------------------------- acting encounter invalidation, both orders
def test_invalidation_in_flight_refuses_the_waiting_assessment(identity_database, monkeypatch) -> None:
    _f, doctor, _a, _r, encounters, clinical, encounter, allergy = _world(identity_database)
    locked, go, pid = _paused_invalidation({"clinical": clinical}, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        revocation = pool.submit(_eie, identity_database, encounters, doctor, encounter)
        assert locked.wait(10)
        assessing = pool.submit(_verify, identity_database, clinical, doctor, encounter, allergy)
        try:
            assert _wait_for_lock_wait(identity_database, pid["revoker"]), "the assessment was not blocked by the invalidation"
        finally:
            go.set()
        revocation.result(timeout=15)
        with pytest.raises(InvalidStateError):  # the acting encounter is re-read under its lock: ENTERED_IN_ERROR
            assessing.result(timeout=15)
    assert _assessments(identity_database) == 0
    with identity_database() as db:
        row = db.scalar(select(Allergy).where(Allergy.public_id == allergy.public_id))
        assert (row.verification_status, row.version) == ("UNCONFIRMED", 1)


def test_assessment_first_then_the_invalidation_waits_and_commits(identity_database, monkeypatch) -> None:
    _f, doctor, _a, _r, encounters, clinical, encounter, allergy = _world(identity_database)
    paused, go, pid = _pause_assessment(clinical, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assessing = pool.submit(_verify, identity_database, clinical, doctor, encounter, allergy)
        assert paused.wait(10)
        revocation = pool.submit(_eie, identity_database, encounters, doctor, encounter)
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"]), "the invalidation was not blocked by the assessment"
        finally:
            go.set()
        target, _replacement = assessing.result(timeout=15)
        revocation.result(timeout=15)
    assert target.verification_status == "CONFIRMED" and _assessments(identity_database) == 1
    with identity_database() as db:
        assert db.scalar(select(Encounter.status).where(Encounter.id == encounter.id)) == "ENTERED_IN_ERROR"
        dto = clinical.assertion_dict(db.scalar(select(Allergy).where(Allergy.public_id == allergy.public_id)), db)
    # the verification stays in history; the allergy now comes from an invalidated encounter but is not hidden
    assert dto["verification_status"] == "CONFIRMED" and dto["source_encounter_invalidated"] is True and len(dto["history"]) == 1


# ---------------------------------------------------------------- target encounter invalidated in flight (cross-episode)
def test_invalidation_of_the_target_encounter_in_flight_then_cross_episode_verification(identity_database, monkeypatch) -> None:
    fixture, doctor, appointments, _r, encounters, clinical, old, allergy = _world(identity_database)
    acting = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    locked, go, pid = _paused_invalidation({"clinical": clinical}, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        revocation = pool.submit(_eie, identity_database, encounters, doctor, old)
        assert locked.wait(10)
        assessing = pool.submit(_verify, identity_database, clinical, doctor, acting, allergy)
        try:
            assert _wait_for_lock_wait(identity_database, pid["revoker"]), "the relationship FOR SHARE lock did not wait for the revocation"
        finally:
            go.set()
        revocation.result(timeout=15)
        target, _replacement = assessing.result(timeout=15)
    assert target.verification_status == "CONFIRMED"
    with identity_database() as db:
        stored_old = db.scalar(select(Encounter).where(Encounter.id == old.id))
        assert stored_old.status == "ENTERED_IN_ERROR"
        history = db.scalar(select(AssertionAssessment).where(AssertionAssessment.allergy_id == db.scalar(
            select(Allergy.id).where(Allergy.public_id == allergy.public_id))))
        assert history.acting_encounter_id == acting.id  # the invalidated encounter is never the acting one


# ---------------------------------------------------------------- independent revocation path (Health Manager)
def test_an_independent_revocation_does_not_deadlock_the_assessment(identity_database, monkeypatch) -> None:
    fixture, doctor, _a, relationships, _e, clinical, encounter, allergy = _world(identity_database)
    relationship_id = longitudinal(identity_database, fixture, fixture.practitioner_id)
    manager = staff_principal(identity_database, fixture, "HEALTH_MANAGER", "manager.race.c052@example.com")
    manager = replace(manager, location_id=None)
    with identity_database() as db:
        row = db.get(CareRelationship, relationship_id)
        public_id, version = row.public_id, row.version
    paused, go, pid = Event(), Event(), {}
    original = relationships._audit

    def audit_then_pause(db, *args, **kwargs):
        original(db, *args, **kwargs)
        pid["revoker"] = db.scalar(text("SELECT pg_backend_pid()"))
        paused.set()
        assert go.wait(15)

    monkeypatch.setattr(relationships, "_audit", audit_then_pause)

    def revoke():
        with identity_database() as db:
            return relationships.revoke_longitudinal(db, manager, public_id=public_id, expected_version=version, reason_code="ADMINISTRATIVE_CORRECTION")  # C07 final: closed list
    with ThreadPoolExecutor(max_workers=2) as pool:
        revocation = pool.submit(revoke)
        assert paused.wait(10)
        assessing = pool.submit(_verify, identity_database, clinical, doctor, encounter, allergy)
        try:
            assert _wait_for_lock_wait(identity_database, pid["revoker"]), "the assessment did not wait for the revocation"
        finally:
            go.set()
        assert revocation.result(timeout=15).status == "REVOKED"
        target, _replacement = assessing.result(timeout=15)
    assert target.verification_status == "CONFIRMED" and _assessments(identity_database) == 1


# ---------------------------------------------------------------- amendment vs invalidation, both orders
def _finalized(identity_database, tmp_path):
    c = _context(identity_database, tmp_path)
    with identity_database() as db:
        final = c["reports"].mutate(db, c["doctor"], public_id=c["draft"].public_id, expected_version=c["draft"].version, action="finalize")
    return c, final


def _amend(identity_database, c, final):
    with identity_database() as db:
        return c["reports"].mutate(db, c["doctor"], public_id=final.public_id, expected_version=final.version, action="amendments",
                                   body="Synthetic amendment", reason_code="CLINICAL_CORRECTION", base_version=1)


def test_amendment_first_then_the_invalidation_is_refused(identity_database, tmp_path, monkeypatch) -> None:
    c, final = _finalized(identity_database, tmp_path)
    reports = c["reports"]
    paused, go, pid = Event(), Event(), {}
    original = reports._audit

    def audit_then_pause(db, *args, **kwargs):
        original(db, *args, **kwargs)
        pid["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
        paused.set()
        assert go.wait(15)

    monkeypatch.setattr(reports, "_audit", audit_then_pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        amending = pool.submit(_amend, identity_database, c, final)
        assert paused.wait(10)
        revocation = pool.submit(_eie, identity_database, c["encounters"], c["doctor"], c["encounter"])
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"]), "the invalidation was not blocked by the amendment"
        finally:
            go.set()
        assert amending.result(timeout=15).status == "AMENDED"
        with pytest.raises(InvalidStateError):
            revocation.result(timeout=15)
    with identity_database() as db:
        assert db.scalar(select(Encounter.status).where(Encounter.id == c["encounter"].id)) == "IN_PROGRESS"
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.encounter_id == c["encounter"].id, CareRelationship.status == "ACTIVE")) >= 1


def test_invalidation_first_is_refused_then_the_waiting_amendment_applies_once(identity_database, tmp_path, monkeypatch) -> None:
    c, final = _finalized(identity_database, tmp_path)
    encounters = c["encounters"]
    paused, go, pid = Event(), Event(), {}
    original = encounters._has_finalized_report

    def check_then_pause(db, encounter_id):
        pid["revoker"] = db.scalar(text("SELECT pg_backend_pid()"))
        paused.set()
        assert go.wait(15)
        return original(db, encounter_id)

    monkeypatch.setattr(encounters, "_has_finalized_report", check_then_pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        revocation = pool.submit(_eie, identity_database, encounters, c["doctor"], c["encounter"])
        assert paused.wait(10)
        amending = pool.submit(_amend, identity_database, c, final)
        try:
            assert _wait_for_lock_wait(identity_database, pid["revoker"]), "the amendment was not blocked by the invalidation"
        finally:
            go.set()
        with pytest.raises(InvalidStateError):
            revocation.result(timeout=15)
        assert amending.result(timeout=15).status == "AMENDED"
    with identity_database() as db:
        assert db.scalar(select(Report.status).where(Report.id == final.id)) == "AMENDED"


# ---------------------------------------------------------------- replay concurrent with a revocation
def test_a_replay_concurrent_with_an_uncommitted_revocation_is_ordered_before_it(identity_database, tmp_path, monkeypatch) -> None:
    """A replay writes nothing: it re-reads the committed result under the committed authorization. While the revocation
    is uncommitted the replay is serialized BEFORE it (original result, no wait, no new row); once the revocation commits,
    the same replay is masked (no second row, no re-mutation). R24 showed the first hypothesis (replay blocks) was wrong."""
    c = _context(identity_database, tmp_path)
    clinical, doctor = c["clinical"], c["doctor"]
    payload = {"clinical_code_public_id": str(c["code_id"]), "value_type": "QUANTITY", "value_numeric": "82", "unit_code": "/min", "status": "FINAL"}

    def save():
        request = idempotency_request("clinical.observation.create", doctor, "c052-replay-race-0001", scope=(c["encounter"].public_id,), payload=payload)
        with identity_database() as db:
            return clinical.create_observation(db, doctor, encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"],
                                               value_type="QUANTITY", value_numeric=Decimal("82"), unit_code="/min", status="FINAL",
                                               request_id=None, idempotency=request)
    first = save()
    locked, go, _pid = _paused_invalidation(c, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        revocation = pool.submit(_eie, identity_database, c["encounters"], doctor, c["encounter"])
        assert locked.wait(10)
        try:
            during = pool.submit(save).result(timeout=10)  # completes while the revocation is still paused
        finally:
            go.set()
        revocation.result(timeout=15)
    assert during.public_id == first.public_id
    with pytest.raises(ResourceNotFoundError):
        save()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Observation).where(Observation.value_numeric == Decimal("82"))) == 1


# ---------------------------------------------------------------- two doctors, same allergy
def _second_doctor_on(identity_database, fixture, doctor, appointments, encounters):
    """Doctor B, with its own IN_PROGRESS encounter and ACTIVE_CARE relationship on the same patient (synthetic setup:
    a second visit is reassigned to B before any clinical write)."""
    acting = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    other, practitioner_b = second_doctor(identity_database, fixture, email="doctor.b.c052@example.com", code="C052B",
                                          location_id=fixture.location_id)
    with identity_database.begin() as db:
        appointment_id = db.scalar(select(Encounter.appointment_id).where(Encounter.id == acting.id))
        db.execute(update(Encounter).where(Encounter.id == acting.id).values(responsible_practitioner_id=practitioner_b))
        db.execute(update(Appointment).where(Appointment.id == appointment_id).values(practitioner_id=practitioner_b))
        db.execute(update(CareRelationship).where(CareRelationship.appointment_id == appointment_id).values(practitioner_id=practitioner_b))
    return other, acting


def test_two_doctors_assessing_the_same_allergy_one_wins_the_other_gets_412(identity_database, monkeypatch) -> None:
    fixture, doctor, appointments, _r, encounters, clinical, encounter, allergy = _world(identity_database)
    doctor_b, acting_b = _second_doctor_on(identity_database, fixture, doctor, appointments, encounters)
    paused, go, pid = _pause_assessment(clinical, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(_verify, identity_database, clinical, doctor, encounter, allergy)
        assert paused.wait(10)
        second = pool.submit(_verify, identity_database, clinical, doctor_b, acting_b, allergy)
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"]), "doctor B was not blocked on the allergy row"
        finally:
            go.set()
        target, _replacement = first.result(timeout=15)
        with pytest.raises(PreconditionFailedError):
            second.result(timeout=15)
    assert target.version == 2 and _assessments(identity_database) == 1
