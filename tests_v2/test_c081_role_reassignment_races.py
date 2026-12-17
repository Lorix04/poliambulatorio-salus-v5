"""C08.1 (EXT-C08-01): a decision based on the role of an account stays true until its commit, whatever number of reassignments
meets it.

Three transactions. The write waits for a first reassignment; when that commits, the assignment row it was waiting for is no longer
the current one, so a lock on that row alone holds nothing and a second reassignment could commit before the write ends. The stable
resource is the account (`users`), which the reassignment command takes first. Both reassignments are the real SYSADMIN command, the
writes are the real ones; the order is fixed by pauses between the application's own statements and by pg_blocking_pids.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import timedelta
from itertools import count
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.v2.governance import membership
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import User
from app.v2.organization import service as organization_service
from app.v2.organization.models import Location, Organization, Practitioner, StaffMember
from app.v2.scheduling import service as scheduling_service
from app.v2.scheduling.locks import _lock_id
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_c08_lifecycle_reasons import _moved_to_reception, _status
from tests_v2.test_c08_site_perimeter import WRITES, public, request_of, signed_in, state
from tests_v2.test_identity_api import identity_app
from tests_v2.test_r01_lifecycle_concurrency import _nurse_context, _nurses
from tests_v2.test_r01_site_projection import HM, doctor, person, world  # noqa: F401

ADMIN = "c081-role-admin@example.com"
PID = text("SELECT pg_backend_pid()")


class Ticking:
    """One instant per reading: an assignment cannot end at the instant it began. Before NOW, so it is in force for the writes."""

    def __init__(self):
        self.ticks = count(1)

    def now(self):
        return NOW - timedelta(minutes=30) + timedelta(milliseconds=next(self.ticks))


class Administrator:
    """The real command POST /admin/users/{id}/roles. The first one stops before its commit, with every lock held."""

    def __init__(self, factory, settings, monkeypatch, user_id, organization_id):
        create_user(factory, email=ADMIN, roles=("SYSADMIN",))
        self.factory, self.user_id = factory, user_id
        self.client = TestClient(identity_app(settings, clock=Ticking()), raise_server_exceptions=False)
        self.headers = signed_in(self.client, ADMIN)
        with factory() as db:
            self.organization = str(db.get(Organization, organization_id).public_id)
            self.url = f"/api/v2/admin/users/{db.get(User, user_id).public_id}/roles"
        self.written, self.go, self.pid, original = Event(), Event(), None, AuditWriter.append

        def append(writer, db, **values):
            result = original(writer, db, **values)
            if values["event_code"] == "USER_ROLE_REASSIGNED" and not self.written.is_set():
                self.pid = db.scalar(PID); self.written.set()
                assert self.go.wait(20)
            return result
        monkeypatch.setattr(AuditWriter, "append", append)

    def assign(self, role_code, location_id=None):
        with self.factory() as db:
            user = db.get(User, self.user_id)
            etag = f'"user:{user.public_id}:{user.version + (0 if not self.written.is_set() or self.go.is_set() else 1)}"'
            place = {"location_public_id": str(db.get(Location, location_id).public_id)} if location_id else {}
        return self.client.post(self.url, headers={**self.headers, "If-Match": etag}, json={
            "role_code": role_code, "organization_public_id": self.organization, "reason_code": "ROLE_CHANGE", **place}).status_code


class Decision:
    """Stops the write right after its last check on the role, before anything else."""

    def __init__(self):
        self.taken, self.go, self.pid = Event(), Event(), None

    def reached(self, db):
        self.pid = db.scalar(PID); self.taken.set()
        assert self.go.wait(20)


def three_transactions(factory, admin, decision, write, first, second):
    """Reassignment 1 in progress -> the write waits -> 1 commits -> the write decides -> reassignment 2 -> the write ends.
    Returns the answer of the write and whether the second reassignment waited for it."""
    with ThreadPoolExecutor(max_workers=3) as pool:
        one = pool.submit(admin.assign, *first)
        assert admin.written.wait(10), "the first reassignment did not reach its pause"
        writing = pool.submit(write)
        try:
            assert _wait_for_lock_wait(factory, admin.pid), "the write did not wait for the first reassignment"
            admin.go.set()
            assert one.result(timeout=10) == 201
            assert decision.taken.wait(10), writing.result(timeout=1) if writing.done() else "the write did not decide"
            two = pool.submit(admin.assign, *second)
            waited = _wait_for_lock_wait(factory, decision.pid, timeout=3)
            ended_before = two.done()
        finally:
            admin.go.set(); decision.go.set()
        answer = writing.result(timeout=15)
        assert two.result(timeout=15) == 201
    return answer, waited and not ended_before


def paused_check(monkeypatch):
    decision, original = Decision(), membership.require_pertinent

    def check(db, *args, hold=False, **more):
        original(db, *args, hold=hold, **more)
        if hold:
            decision.reached(db)
    for module in (organization_service, scheduling_service):
        monkeypatch.setattr(module, "require_pertinent", check)
    return decision


@pytest.mark.parametrize("kind", WRITES)
def test_the_second_reassignment_waits_for_the_write_of_the_site_manager(world, runtime_settings, monkeypatch, kind):  # noqa: F811
    pid = person(world, "RACE-THREE")
    doctor(world, pid, "RACE-THREE", world.a1)                     # the role is the only link with the site
    target = public(world, pid)
    with world.factory() as db:
        user_id = db.get(StaffMember, db.get(Practitioner, pid).staff_member_id).user_id
    admin, decision = Administrator(world.factory, runtime_settings, monkeypatch, user_id, world.org), paused_check(monkeypatch)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, kind, target, world.a1)
        answer, waited = three_transactions(world.factory, admin, decision, lambda: client.post(url, json=payload, headers=headers),
                                            ("DOCTOR", world.a1), ("DOCTOR", world.a2))
        assert answer.status_code == 201, answer.text
        assert waited, "the doctor was moved to another site under a write that had already decided"
    with world.factory() as db:                       # both reassignments are kept, the second one is in force
        assert db.execute(text("SELECT location_id, is_current FROM user_roles WHERE user_id=:u ORDER BY id"), {"u": user_id}).all() == [
            (world.a1, False), (world.a1, False), (world.a2, True)]


def test_a_first_reassignment_to_another_site_still_refuses_the_write(world, runtime_settings, monkeypatch):  # noqa: F811
    pid = person(world, "RACE-GONE")
    doctor(world, pid, "RACE-GONE", world.a1)
    target = public(world, pid)
    with world.factory() as db:
        user_id = db.get(StaffMember, db.get(Practitioner, pid).staff_member_id).user_id
    admin = Administrator(world.factory, runtime_settings, monkeypatch, user_id, world.org)
    with TestClient(identity_app(runtime_settings)) as client, ThreadPoolExecutor(max_workers=2) as pool:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, "role", target, world.a1)
        rows, denied = state(world, target)
        one = pool.submit(admin.assign, "DOCTOR", world.a2)
        assert admin.written.wait(10)
        writing = pool.submit(client.post, url, json=payload, headers=headers)
        try:
            assert _wait_for_lock_wait(world.factory, admin.pid)
        finally:
            admin.go.set()
        assert one.result(timeout=10) == 201 and writing.result(timeout=10).status_code == 404
    assert state(world, target) == (rows, denied + 1)


@contextmanager
def reception_member(identity_database, runtime_settings, monkeypatch):
    g, _clinical, _encounter, member, _assign = _nurse_context(identity_database)
    with identity_database.begin() as db:
        _moved_to_reception(db, member.user_id)
    yield g, member, Administrator(identity_database, runtime_settings, monkeypatch, member.user_id, g.manager.organization_id)


def deactivation(factory, g, member):
    def run():
        with factory() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=member.public_id, action="inactivate",
                                        expected_version=member.version, reason_code="QA", request_id=None)
    return run


def test_nobody_becomes_a_nurse_under_a_deactivation_that_followed_another_reassignment(identity_database, runtime_settings, monkeypatch):
    with reception_member(identity_database, runtime_settings, monkeypatch) as (g, member, admin):
        decision, original = Decision(), g.service._is_nurse
        calls = []

        def is_nurse(db, staff_id):
            answer = original(db, staff_id)
            calls.append(answer)
            if len(calls) == 2:                    # the check repeated after the locks
                decision.reached(db)
            return answer
        monkeypatch.setattr(g.service, "_is_nurse", is_nurse)
        result, waited = three_transactions(identity_database, admin, decision, deactivation(identity_database, g, member),
                                            ("RECEPTION",), ("NURSE",))
        assert result.status == "INACTIVE" and calls == [False, False]
        assert waited, "the person became a Nurse under a deactivation confirmed without preview"


def test_a_first_reassignment_to_nurse_still_asks_for_the_preview(identity_database, runtime_settings, monkeypatch):
    with reception_member(identity_database, runtime_settings, monkeypatch) as (g, member, admin), ThreadPoolExecutor(max_workers=2) as pool:
        one = pool.submit(admin.assign, "NURSE")
        assert admin.written.wait(10)
        writing = pool.submit(deactivation(identity_database, g, member))
        try:
            assert _wait_for_lock_wait(identity_database, admin.pid)
        finally:
            admin.go.set()
        assert one.result(timeout=10) == 201
        assert getattr(writing.exception(timeout=10), "code", None) == "LIFECYCLE_IMPACT_CHANGED"
        assert _status(identity_database, member.public_id) == "ACTIVE"


def test_a_nurse_stays_a_nurse_until_the_assignment_that_checked_it_is_written(identity_database, runtime_settings, monkeypatch):
    """The same defect in assign_nurse (R01-C): the eligibility is read again after the locks."""
    g, clinical, encounter, nurse, assign = _nurse_context(identity_database)
    admin, decision, original = Administrator(identity_database, runtime_settings, monkeypatch, nurse.user_id, g.manager.organization_id), Decision(), clinical._audit

    def audit(db, *args, **more):
        original(db, *args, **more)
        decision.reached(db)
    monkeypatch.setattr(clinical, "_audit", audit)
    with identity_database() as db:
        site = db.scalar(text("SELECT location_id FROM user_roles WHERE user_id=:u AND is_current"), {"u": nurse.user_id})
    result, waited = three_transactions(identity_database, admin, decision, assign, ("NURSE", site), ("RECEPTION", site))
    assert result.status == "ACTIVE" and _nurses(identity_database, encounter) == 1
    assert waited, "the Nurse lost the role under an assignment that had already checked it"


def test_the_account_is_shared_by_its_own_transaction_and_by_the_write_while_a_reassignment_waits(world, runtime_settings, monkeypatch):  # noqa: F811
    """No new deadlock. The professional's own transaction holds the account (guard, FOR SHARE) and waits for the practitioner key
    of the write; a reassignment queues on the account; the write asks the account FOR SHARE and must not queue behind it."""
    pid = person(world, "RACE-OWN")
    doctor(world, pid, "RACE-OWN", world.a1)
    target = public(world, pid)
    with world.factory() as db:
        user_id = db.get(StaffMember, db.get(Practitioner, pid).staff_member_id).user_id
    admin = Administrator(world.factory, runtime_settings, monkeypatch, user_id, world.org)
    admin.go.set()
    keyed, go, seen, original = Event(), Event(), {}, scheduling_service.require_pertinent

    def before_the_hold(db, *args, hold=False, **more):
        if hold:
            seen["write"] = db.scalar(PID); keyed.set(); assert go.wait(20)
        return original(db, *args, hold=hold, **more)
    for module in (organization_service, scheduling_service):
        monkeypatch.setattr(module, "require_pertinent", before_the_hold)

    def own_transaction():
        with world.factory() as db, db.begin():
            db.execute(text("SELECT id FROM users WHERE id=:u FOR SHARE"), {"u": user_id})
            seen["own"] = db.scalar(PID)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_id(("practitioner", pid, "global"))})
    with TestClient(identity_app(runtime_settings), raise_server_exceptions=False) as client, ThreadPoolExecutor(max_workers=3) as pool:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, "role", target, world.a1)
        writing = pool.submit(client.post, url, json=payload, headers=headers)
        assert keyed.wait(10)
        own = pool.submit(own_transaction)
        assert _wait_for_lock_wait(world.factory, seen["write"])
        moving = pool.submit(admin.assign, "DOCTOR", world.a2)
        assert _wait_for_lock_wait(world.factory, seen["own"])
        go.set()
        assert writing.result(timeout=10).status_code == 201
        own.result(timeout=10)
        assert moving.result(timeout=10) == 201
