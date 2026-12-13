"""C06 PD-02a (user decision 2026-12-12): an assignment-derived Nurse operation also needs the encounter's RESPONSIBLE
practitioner to be ACTIVE (a professional state). It does NOT need the Doctor's account session or presence: the guard
reads `practitioners.status` only, never sessions. Five distinct conditions, each checked on its own:
active practitioner (this file) / enabled account / authenticated session / valid care relationship (C06-AUTH-01,
test_c06_auth01_nurse_relationship.py) / valid Nurse assignment (test_c06_nurse_participation_races.py).

No application endpoint changes `practitioners.status` today (organization/governance only create and list), so the
deactivation is modelled as the direct UPDATE an administrator would run; the guards must still detect it, also when it
races a Nurse write. Refusals stay masked (404). Nothing earlier is invalidated, no assignment is ended, no relationship
is revoked, and RBAC is unchanged (the check only narrows access).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant, Observation
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import Session as AuthSession
from app.v2.organization.models import Practitioner, StaffMember
from tests_v2.l2_support import other_location, other_organization, second_doctor
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs
from tests_v2.test_c06_auth01_nurse_relationship import _patient_public_id
from tests_v2.test_c06_nurse_participation_races import WRITES, _context, _pause_on_audit, _state, _wait_for_lock_wait, _writes
from tests_v2.test_c06_operation_tokens_rev2 import _nurse_setup


def _set_practitioner(factory, practitioner_id, status):
    with factory.begin() as db:
        db.execute(update(Practitioner).where(Practitioner.id == practitioner_id).values(status=status))


def _unchanged_records(factory, c):
    """Nothing invalidated, the assignment not ended, the Doctor's relationships not revoked."""
    with factory() as db:
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id)) == "ACTIVE"
        assert db.scalar(select(Observation.status).where(Observation.public_id == c["own"].public_id)) == "FINAL"
        assert db.scalar(select(CareRelationship.status).where(CareRelationship.encounter_id == c["encounter"].id,
                                                                CareRelationship.source == "ENCOUNTER")) == "ACTIVE"


# --- the five conditions are distinct ---------------------------------------------------------------------------------
def test_the_doctor_needs_no_session_and_no_presence_only_an_active_practitioner(identity_database):
    """PD-02a: «Non richiedere che il medico abbia una sessione attiva o sia online.» The responsible Doctor has no session
    at all (and never had one in this fixture): the Nurse writes. Deactivating the practitioner alone then blocks it."""
    c = _context(identity_database)
    with identity_database() as db:
        assert db.scalar(select(AuthSession.id).where(AuthSession.user_id == c["doctor"].user_id).limit(1)) is None
    with identity_database() as db:
        _writes(c)["observation_save"](db)
    _set_practitioner(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)


def test_reactivation_restores_the_same_assignment_without_new_records(identity_database):
    """Deactivation narrows access only: the assignment, the relationship and the records were left as they were, so
    reactivating the practitioner makes the same assignment usable again (no re-assignment, nothing to restore)."""
    c = _context(identity_database)
    practitioner = c["encounter"].responsible_practitioner_id
    _set_practitioner(identity_database, practitioner, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    _unchanged_records(identity_database, c)
    _set_practitioner(identity_database, practitioner, "ACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)


# --- reads through the same assignment ----------------------------------------------------------------------------------
def test_dossier_encounter_and_report_reads_through_the_assignment_are_masked_after_deactivation(identity_database):
    c = _context(identity_database)
    patient = _patient_public_id(identity_database, c)
    from app.v2.clinical.report_context import ClinicalReportContext
    reports = ClinicalReportContext(c["encounters"], c["clinical"].relationships)
    with identity_database() as db:
        assert c["clinical"].dossier(db, c["nurse"], patient, request_id=None)["observations"]
    _set_practitioner(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["clinical"].dossier(db, c["nurse"], patient, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["encounters"].read(db, c["nurse"], c["encounter"].public_id, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.resolve(db, c["nurse"], public_id=c["encounter"].public_id, write=False)
    _unchanged_records(identity_database, c)


@pytest.mark.parametrize("write", WRITES)
def test_every_nurse_write_is_refused_after_deactivation_and_nothing_is_invalidated(identity_database, write):
    c = _context(identity_database)
    _set_practitioner(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)[write](db)
    assert _state(identity_database, c) == before
    _unchanged_records(identity_database, c)


# --- operation tokens (ADR-049 Rev2, API under the runtime role) ------------------------------------------------------
def test_token_issued_before_deactivation_cannot_write_and_replay_and_status_are_masked(identity_database, runtime_settings):
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        used = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, used["key"], code_id).status_code == 201       # before: allowed
        assert client.post(f"/api/v2/operations/{used['operation_id']}/acknowledge", headers=headers).status_code == 200
        unused = _issue(client, headers, encounter)                                              # issued while ACTIVE
        _set_practitioner(identity_database, encounter.responsible_practitioner_id, "INACTIVE")
        write = _obs(client, headers, encounter, unused["key"], code_id, value="90")             # used after deactivation
        replay = _obs(client, headers, encounter, used["key"], code_id)                          # replay after deactivation
        status = client.get(f"/api/v2/operations/{used['operation_id']}").json()["data"]
        retry = _obs(client, headers, encounter, unused["key"], code_id, value="90")             # the refused key again
    assert write.status_code == 404 and replay.status_code == 404 and retry.status_code == 404
    assert status["status"] == "NOT_RECONCILABLE" and "result_public_id" not in status
    with identity_database() as db:   # the refused key is not consumed (Rev2: a refused write executes nothing)
        from app.v2.appointments.models import OperationToken
        assert db.scalar(select(OperationToken.status).where(OperationToken.public_id == unused["operation_id"])) == "ISSUED"
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1                 # only the write before


# --- concurrency: deactivation racing a Nurse write ---------------------------------------------------------------------
def test_nurse_write_first_holds_the_practitioner_and_the_deactivation_waits(identity_database, monkeypatch):
    """The Nurse write passed its checks and is paused before commit: the deactivation must wait for it (the write is
    serialized before the deactivation), and the next write sees the deactivation."""
    c = _context(identity_database)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"OBSERVATION_CREATED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        assert reached.wait(10), "the Nurse write never reached its paused point"
        deactivating = pool.submit(_set_practitioner, identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the deactivation was not blocked by the Nurse write"
        finally:
            go.set()
        writing.result(timeout=15)
        deactivating.result(timeout=15)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)


def test_concurrent_deactivation_first_blocks_and_then_refuses_the_nurse_write(identity_database):
    """The deactivation is in flight (row updated, not committed): the Nurse write waits for it and is then refused."""
    c = _context(identity_database)
    before = _state(identity_database, c)
    holder = identity_database()
    try:
        holder.begin()
        holder.execute(update(Practitioner).where(Practitioner.id == c["encounter"].responsible_practitioner_id).values(status="INACTIVE"))
        blocker = holder.scalar(text("SELECT pg_backend_pid()"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            def attempt():
                with identity_database() as db:
                    return _writes(c)["observation_save"](db)
            writing = pool.submit(attempt)
            try:
                assert _wait_for_lock_wait(identity_database, blocker), "the Nurse write was not blocked by the deactivation"
            finally:
                holder.commit()
            with pytest.raises(ResourceNotFoundError):
                writing.result(timeout=15)
    finally:
        holder.close()
    assert _state(identity_database, c) == before


# --- independent authorizations and isolation ---------------------------------------------------------------------------
def _second_encounter_of_another_active_doctor(factory, c):
    """A second encounter of the same patient whose responsible practitioner is another, ACTIVE Doctor (the check-in
    relationship of that encounter is re-bound to that Doctor), with its own assignment of the same Nurse."""
    from tests_v2.test_appointments import book
    fixture = c["fixture"]
    second = book(factory, fixture, key="booking-pd02a-2", service=c["appointments"]).appointment
    with factory() as db:
        _appointment, encounter2 = c["encounters"].check_in(db, fixture.principal, appointment_public_id=second.public_id,
                                                            expected_version=second.version, request_id="check-in-pd02a")
    with factory() as db:
        encounter2 = c["encounters"].start(db, c["doctor"], public_id=encounter2.public_id, expected_version=1, request_id=None)
    with factory() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == c["nurse"].user_id))
    with factory() as db:
        c["clinical"].assign_nurse(db, c["doctor"], encounter_public_id=encounter2.public_id, staff_public_id=staff_public_id,
                                   task_scope="CLINICAL_RECORD", request_id=None)
    _doctor2, practitioner2 = second_doctor(factory, fixture, email="doctor.pd02a@example.com", code="PD02A", location_id=fixture.location_id)
    with factory.begin() as db:
        db.execute(update(Encounter).where(Encounter.id == encounter2.id).values(responsible_practitioner_id=practitioner2))
        db.execute(update(CareRelationship).where(CareRelationship.encounter_id == encounter2.id, CareRelationship.status == "ACTIVE")
                   .values(practitioner_id=practitioner2))
    return encounter2


def test_an_assignment_under_another_active_doctor_keeps_working(identity_database):
    """Independent valid authorization: deactivating the responsible practitioner of encounter 1 neither blocks the
    Nurse's assignment on encounter 2 (another, ACTIVE responsible Doctor with its own relationship) nor hides encounter
    2's values from the Nurse task dossier; encounter 1 stays refused."""
    from decimal import Decimal
    c = _context(identity_database)
    encounter2 = _second_encounter_of_another_active_doctor(identity_database, c)
    _set_practitioner(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    with identity_database() as db:
        saved = c["clinical"].create_observation(db, c["nurse"], encounter_public_id=encounter2.public_id, clinical_code_public_id=c["code_id"],
                                                 value_type="QUANTITY", value_numeric=Decimal("77"), unit_code="/min", status="FINAL", request_id=None)
    with identity_database() as db:
        rows = c["clinical"].dossier(db, c["nurse"], _patient_public_id(identity_database, c), request_id=None)["observations"]
    assert {row["public_id"] for row in rows} == {str(saved.public_id)}
    _unchanged_records(identity_database, c)


def test_only_the_responsible_practitioner_counts_not_a_namesake_of_another_organization(identity_database):
    """Org isolation: an INACTIVE practitioner of another organization changes nothing here; the check is correlated to
    this encounter's responsible practitioner only."""
    c = _context(identity_database)
    other_org, other_loc = other_organization(identity_database, "PD02A-ORG")
    _doctor_x, practitioner_x = second_doctor(identity_database, c["fixture"], email="doctor.otherorg.pd02a@example.com", code="PD02A-X",
                                              location_id=other_loc, organization_id=other_org)
    _set_practitioner(identity_database, practitioner_x, "INACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)


def test_a_nurse_scoped_to_another_site_is_refused_even_with_an_active_practitioner(identity_database):
    """Site isolation is independent of PD-02a: the practitioner is ACTIVE, but a Nurse principal scoped to another site
    of the organization does not reach the encounter (masked 404)."""
    c = _context(identity_database)
    other_id, _ = other_location(identity_database, c["encounter"].organization_id, "PD02A-SITE")
    with identity_database() as db:
        assert db.scalar(select(Practitioner.status).where(Practitioner.id == c["encounter"].responsible_practitioner_id)) == "ACTIVE"
    c = {**c, "nurse": replace(c["nurse"], location_id=other_id)}
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)


def test_a_live_doctor_session_does_not_keep_the_nurse_writing_once_the_practitioner_is_inactive(identity_database, runtime_settings):
    """Review R07-R3, the non-trivial counterpart of the first test: the responsible Doctor HAS a live, authenticated
    session (logged in through the API), yet the INACTIVE practitioner alone refuses the Nurse write; the Doctor's session
    is neither read nor revoked by the guard."""
    from app.v2.identity.models import User
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        _headers(client, "doctor.encounter@example.com")                                         # the Doctor is online
        with identity_database() as db:
            doctor_user = db.scalar(select(User.id).where(User.email == "doctor.encounter@example.com"))
            live = db.scalar(select(AuthSession.id).where(AuthSession.user_id == doctor_user, AuthSession.revoked_at.is_(None)).limit(1))
        assert live is not None
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        token = _issue(client, headers, encounter)
        _set_practitioner(identity_database, encounter.responsible_practitioner_id, "INACTIVE")
        refused = _obs(client, headers, encounter, token["key"], code_id)
    assert refused.status_code == 404
    with identity_database() as db:                                                               # session untouched
        assert db.scalar(select(AuthSession.revoked_at).where(AuthSession.id == live)) is None
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 0


def test_a_deactivated_doctor_of_the_same_organization_with_a_relationship_to_the_patient_does_not_block(identity_database):
    """Review R07-R2, a control that can fail: practitioner 2 belongs to the SAME organization and holds an ACTIVE care
    relationship with the SAME patient (encounter 2), but is not the responsible practitioner of encounter 1. Deactivating
    practitioner 2 refuses the Nurse on encounter 2 only; encounter 1 keeps working (the check is correlated to the
    encounter's own responsible practitioner, not to any practitioner related to the patient)."""
    from decimal import Decimal
    c = _context(identity_database)
    encounter2 = _second_encounter_of_another_active_doctor(identity_database, c)
    with identity_database() as db:
        practitioner2 = db.scalar(select(Encounter.responsible_practitioner_id).where(Encounter.id == encounter2.id))
        org2 = db.scalar(select(StaffMember.organization_id).join(Practitioner, Practitioner.staff_member_id == StaffMember.id).where(Practitioner.id == practitioner2))
    assert practitioner2 != c["encounter"].responsible_practitioner_id and org2 == c["encounter"].organization_id
    _set_practitioner(identity_database, practitioner2, "INACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)                                                        # encounter 1: allowed
    with identity_database() as db, pytest.raises(ResourceNotFoundError):                         # encounter 2: refused
        c["clinical"].create_observation(db, c["nurse"], encounter_public_id=encounter2.public_id, clinical_code_public_id=c["code_id"],
                                         value_type="QUANTITY", value_numeric=Decimal("77"), unit_code="/min", status="FINAL", request_id=None)
