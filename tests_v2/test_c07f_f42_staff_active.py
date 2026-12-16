"""C07 F42 (user approval 2026-12-14, corrective contract C07_DESIGN_DECISIONS.md §4): an assignment-derived Nurse
operation also needs the StaffMember of the encounter's RESPONSIBLE practitioner to be ACTIVE (the relationship with the
organization), in addition to the practitioner itself being ACTIVE (PD-02a, a professional state, unchanged).

The two conditions stay distinct: `practitioners.status` (PD-02a, test_c06_pd02a_practitioner_active.py) and
`staff_members.status` (this file). Refusals are masked (404) as for PD-02a. The guard only narrows access: no assignment
is ended, no relationship revoked, no record invalidated, no reassignment, no RBAC change. Lock order of a Nurse write:
encounter FOR UPDATE, relationships FOR SHARE, practitioner FOR SHARE, staff member FOR SHARE; a deactivation (an UPDATE of
`staff_members.status`, through the lifecycle service or directly) either waits for the write or is seen by it.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.v2.clinical.models import CareRelationship, EncounterParticipant, Observation
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.lifecycle.service import LifecycleService
from app.v2.organization.models import Practitioner, StaffMember
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.l2_support import other_organization, second_doctor
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs
from tests_v2.test_c06_auth01_nurse_relationship import _patient_public_id
from tests_v2.test_c06_nurse_participation_races import WRITES, _context, _pause_on_audit, _state, _wait_for_lock_wait, _writes
from tests_v2.test_c06_operation_tokens_rev2 import _nurse_setup
from tests_v2.test_c06_pd02a_practitioner_active import _second_encounter_of_another_active_doctor, _set_practitioner


def _staff_of(factory, practitioner_id):
    with factory() as db:
        return db.scalar(select(Practitioner.staff_member_id).where(Practitioner.id == practitioner_id))


def _set_staff(factory, practitioner_id, status):
    staff_id = _staff_of(factory, practitioner_id)
    with factory.begin() as db:
        db.execute(update(StaffMember).where(StaffMember.id == staff_id).values(status=status))


def _unchanged_records(factory, c):
    with factory() as db:
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id)) == "ACTIVE"
        assert db.scalar(select(Observation.status).where(Observation.public_id == c["own"].public_id)) == "FINAL"
        assert db.scalar(select(CareRelationship.status).where(CareRelationship.encounter_id == c["encounter"].id,
                                                                CareRelationship.source == "ENCOUNTER")) == "ACTIVE"
        assert db.scalar(select(Practitioner.status).where(Practitioner.id == c["encounter"].responsible_practitioner_id)) == "ACTIVE"


@pytest.mark.parametrize("write", WRITES)
def test_every_nurse_write_is_refused_when_the_responsible_staff_member_is_inactive(identity_database, write):
    c = _context(identity_database)
    _set_staff(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)[write](db)
    assert _state(identity_database, c) == before
    _unchanged_records(identity_database, c)


def test_reads_derived_from_the_assignment_are_masked(identity_database):
    c = _context(identity_database)
    patient = _patient_public_id(identity_database, c)
    from app.v2.clinical.report_context import ClinicalReportContext
    reports = ClinicalReportContext(c["encounters"], c["clinical"].relationships)
    _set_staff(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["clinical"].dossier(db, c["nurse"], patient, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["encounters"].read(db, c["nurse"], c["encounter"].public_id, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.resolve(db, c["nurse"], public_id=c["encounter"].public_id, write=False)
    _unchanged_records(identity_database, c)


def test_reactivating_the_staff_member_restores_the_same_assignment_without_new_records(identity_database):
    """Same behaviour as PD-02a: the guard narrows access only, so the unchanged assignment works again on reactivation
    (no automatic act: the reactivation itself is an explicit administrative transition)."""
    c = _context(identity_database)
    practitioner = c["encounter"].responsible_practitioner_id
    _set_staff(identity_database, practitioner, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    _unchanged_records(identity_database, c)
    _set_staff(identity_database, practitioner, "ACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)


def test_the_two_conditions_are_distinct(identity_database):
    """Practitioner INACTIVE with staff ACTIVE (PD-02a) and staff INACTIVE with practitioner ACTIVE (F42) both refuse;
    both ACTIVE allows."""
    c = _context(identity_database)
    practitioner = c["encounter"].responsible_practitioner_id
    _set_practitioner(identity_database, practitioner, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    _set_practitioner(identity_database, practitioner, "ACTIVE")
    _set_staff(identity_database, practitioner, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    _set_staff(identity_database, practitioner, "ACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)


def test_nurse_start_is_refused_when_the_responsible_staff_member_is_inactive(identity_database):
    """PD-06 start path (encounter PLANNED): the same guard under the same lock order."""
    from tests_v2.test_c061_pd06_nurse_start_races import _planned, _start, _status
    c = _planned(identity_database)
    _set_staff(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _start(c)(db)
    assert _status(identity_database, c) == "PLANNED"
    _set_staff(identity_database, c["encounter"].responsible_practitioner_id, "ACTIVE")
    with identity_database() as db:
        _start(c)(db)
    assert _status(identity_database, c) == "IN_PROGRESS"


def test_token_issued_before_the_staff_deactivation_cannot_write_and_replay_is_masked(identity_database, runtime_settings):
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        used = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, used["key"], code_id).status_code == 201
        assert client.post(f"/api/v2/operations/{used['operation_id']}/acknowledge", headers=headers).status_code == 200
        unused = _issue(client, headers, encounter)
        _set_staff(identity_database, encounter.responsible_practitioner_id, "INACTIVE")
        write = _obs(client, headers, encounter, unused["key"], code_id, value="90")
        replay = _obs(client, headers, encounter, used["key"], code_id)
        status = client.get(f"/api/v2/operations/{used['operation_id']}").json()["data"]
    assert write.status_code == 404 and replay.status_code == 404
    assert status["status"] == "NOT_RECONCILABLE" and "result_public_id" not in status
    with identity_database() as db:
        from app.v2.appointments.models import OperationToken
        assert db.scalar(select(OperationToken.status).where(OperationToken.public_id == unused["operation_id"])) == "ISSUED"
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def _lifecycle_deactivate_staff(factory, c):
    """The real administrative path: LifecycleService.transition(staff, deactivate) by an organization-wide manager."""
    clock = FrozenClock(NOW)
    service = LifecycleService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())
    manager = replace(c["fixture"].principal, active_role_code="HEALTH_MANAGER", permissions=frozenset({"staff.manage"}), location_id=None)
    staff_id = _staff_of(factory, c["encounter"].responsible_practitioner_id)
    with factory() as db:
        staff = db.get(StaffMember, staff_id)
        public_id, version = staff.public_id, staff.version
    with factory() as db:
        counts = service.impact(db, manager, resource_type="staff", public_id=public_id).counts   # R01-C: as the operator confirms them
    with factory() as db:
        return service.transition(db, manager, resource_type="staff", public_id=public_id, action="inactivate",
                                  expected_version=version, reason_code="ADMINISTRATIVE_CORRECTION", request_id="f42-lifecycle",
                                  expected_counts=counts)


def test_nurse_write_first_holds_the_staff_member_and_the_lifecycle_deactivation_waits(identity_database, monkeypatch):
    c = _context(identity_database)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"OBSERVATION_CREATED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        assert reached.wait(10), "the Nurse write never reached its paused point"
        deactivating = pool.submit(_lifecycle_deactivate_staff, identity_database, c)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the staff deactivation was not blocked by the Nurse write"
        finally:
            go.set()
        writing.result(timeout=15)
        assert deactivating.result(timeout=15).status == "INACTIVE"
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)


def test_concurrent_staff_deactivation_first_blocks_and_then_refuses_the_nurse_write(identity_database):
    c = _context(identity_database)
    before = _state(identity_database, c)
    staff_id = _staff_of(identity_database, c["encounter"].responsible_practitioner_id)
    holder = identity_database()
    try:
        holder.begin()
        holder.execute(update(StaffMember).where(StaffMember.id == staff_id).values(status="INACTIVE"))
        blocker = holder.scalar(text("SELECT pg_backend_pid()"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            def attempt():
                with identity_database() as db:
                    return _writes(c)["observation_save"](db)
            writing = pool.submit(attempt)
            try:
                assert _wait_for_lock_wait(identity_database, blocker), "the Nurse write was not blocked by the staff deactivation"
            finally:
                holder.commit()
            with pytest.raises(ResourceNotFoundError):
                writing.result(timeout=15)
    finally:
        holder.close()
    assert _state(identity_database, c) == before


def test_concurrent_staff_deactivation_first_blocks_and_then_refuses_the_nurse_start(identity_database):
    """Mutation-test follow-up (FM3): the Nurse start (encounter PLANNED) reads the responsible StaffMember FOR SHARE, so an
    uncommitted deactivation blocks it and, once committed, the start is refused and the encounter stays PLANNED."""
    from tests_v2.test_c061_pd06_nurse_start_races import _planned, _start, _status
    c = _planned(identity_database)
    staff_id = _staff_of(identity_database, c["encounter"].responsible_practitioner_id)
    holder = identity_database()
    try:
        holder.begin()
        holder.execute(update(StaffMember).where(StaffMember.id == staff_id).values(status="INACTIVE"))
        blocker = holder.scalar(text("SELECT pg_backend_pid()"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            def attempt():
                with identity_database() as db:
                    return _start(c)(db)
            starting = pool.submit(attempt)
            try:
                assert _wait_for_lock_wait(identity_database, blocker), "the Nurse start was not blocked by the staff deactivation"
            finally:
                holder.commit()
            with pytest.raises(ResourceNotFoundError):
                starting.result(timeout=15)
    finally:
        holder.close()
    assert _status(identity_database, c) == "PLANNED"


def test_an_assignment_under_another_doctor_with_an_active_staff_member_keeps_working(identity_database):
    """Independent legitimate authorization: encounter 2 has another responsible Doctor whose staff member is ACTIVE."""
    c = _context(identity_database)
    encounter2 = _second_encounter_of_another_active_doctor(identity_database, c)
    _set_staff(identity_database, c["encounter"].responsible_practitioner_id, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    with identity_database() as db:
        c["clinical"].create_observation(db, c["nurse"], encounter_public_id=encounter2.public_id, clinical_code_public_id=c["code_id"],
                                         value_type="QUANTITY", value_numeric=Decimal("77"), unit_code="/min", status="FINAL", request_id=None)


def test_an_inactive_staff_member_of_another_organization_changes_nothing(identity_database):
    c = _context(identity_database)
    other_org, other_loc = other_organization(identity_database, "F42-ORG")
    _doctor_x, practitioner_x = second_doctor(identity_database, c["fixture"], email="doctor.otherorg.f42@example.com", code="F42-X",
                                              location_id=other_loc, organization_id=other_org)
    _set_staff(identity_database, practitioner_x, "INACTIVE")
    with identity_database() as db:
        _writes(c)["observation_save"](db)


def test_the_doctor_path_is_unchanged_the_doctor_already_needs_an_active_staff_member(identity_database):
    """Regression of the consolidated Doctor rule (clinical/service.py _practitioner_id): with the staff member INACTIVE the
    Doctor no longer resolves a practitioner (masked 404); reactivated, the Doctor reads again."""
    c = _context(identity_database)
    practitioner = c["encounter"].responsible_practitioner_id
    _set_staff(identity_database, practitioner, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["encounters"].read(db, c["doctor"], c["encounter"].public_id, request_id=None)
    _set_staff(identity_database, practitioner, "ACTIVE")
    with identity_database() as db:
        c["encounters"].read(db, c["doctor"], c["encounter"].public_id, request_id=None)
