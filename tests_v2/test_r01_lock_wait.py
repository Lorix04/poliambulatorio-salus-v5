"""R01 closure Q05 (alternative B): the writes that gained a lock wait with R01 give up after a bounded wait.

Real PostgreSQL, API under the runtime role; a second connection holds the lock. Each wait is bounded on its own
(``lock_timeout`` local to the transaction): the request may add up several waits. After the limit the answer is 409
LOCK_WAIT_TIMEOUT, the transaction is rolled back, nothing is written, nothing is retried, and an explicit new attempt after the
release succeeds. Any other database failure keeps its own (uncertain) meaning.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from contextlib import contextmanager
from datetime import timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.v2.clinical.care_relationships import _longitudinal_lock_key
from app.v2.clinical.models import CareRelationship, EncounterParticipant
from app.v2.identity.errors import LockWaitTimeoutError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Practitioner, StaffMember
from app.v2.scheduling.locks import _lock_id
from app.v2.shared import lock_wait
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import book
from tests_v2.test_c052f_operation_tokens import _headers as _clinical_headers, _issue, _setup, _status
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_c07_care_relationship_rules import DOCTOR, ORG_MANAGER, _headers, rules  # noqa: F401
from tests_v2.test_encounters import staff_principal
from tests_v2.test_identity_api import identity_app

LIMIT_MS = 600
REFUSED = (409, "LOCK_WAIT_TIMEOUT")
SUCCESS_EVENTS = ("RESOURCE_LIFECYCLE_CHANGED", "CARE_RELATIONSHIP_CREATED", "ENCOUNTER_PARTICIPANT_ASSIGNED", "PRACTITIONER_CREATED")


@pytest.fixture
def short_limit(monkeypatch):
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", LIMIT_MS)


@contextmanager
def _held(factory, sql, **params):
    """A second connection that holds the lock taken by ``sql`` until the block ends; yields its backend pid."""
    with factory() as db, db.begin():
        assert db.execute(text(sql), params).first() is not None, "the holder locked nothing"
        yield db.scalar(text("SELECT pg_backend_pid()"))


def _outcome(factory, command, sql, params, *, seconds=4.0):
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _held(factory, sql, **params) as holder:
            started = time.monotonic()
            future = pool.submit(command)
            waited = _wait_for_lock_wait(factory, holder, timeout=3)
            try:
                response = future.result(timeout=seconds)
            except FutureTimeout:
                return "still waiting", None, waited
            return (response.status_code, response.json().get("code")), time.monotonic() - started, waited


def _written(factory):
    with factory() as db:
        events = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code.in_(SUCCESS_EVENTS)))
        rows = [db.scalar(select(func.count()).select_from(model)) for model in (CareRelationship, EncounterParticipant, Practitioner)]
        states = db.execute(text("SELECT 'p', id, status, version FROM practitioners UNION ALL SELECT 's', id, status, version FROM staff_members ORDER BY 1, 2")).all()
    return events, rows, states


class Manager:
    """The Health Manager commands of the fixture over HTTP."""

    def __init__(self, factory, fixture, client):
        self.factory, self.fixture, self.client = factory, fixture, client
        self.headers = _headers(client, ORG_MANAGER)
        with factory() as db:
            practitioner = db.get(Practitioner, fixture.practitioner_id)
            staff = db.get(StaffMember, practitioner.staff_member_id)
        self.ids = {"practitioner": practitioner.id, "staff": staff.id, "user": staff.user_id}
        self.public = {"practitioners": practitioner.public_id, "staff": staff.public_id}

    def deactivate(self, kind):
        path = f"/api/v2/admin/lifecycle/{kind}/{self.public[kind]}"
        preview = self.client.get(f"{path}/impact", headers=self.headers)
        return lambda: self.client.post(f"{path}/inactivate", headers={**self.headers, "If-Match": preview.headers["ETag"]},
                                        json={"reason_code": "LEFT_ORGANIZATION", "expected_counts": preview.json()["data"]["counts"]})

    def relate(self):
        return lambda: self.client.post("/api/v2/care-relationships/longitudinal", headers=self.headers, json={
            "activation": "NOW", "patient_public_id": str(self.fixture.patient_public_id), "practitioner_public_id": str(self.fixture.practitioner_public_id),
            "location_public_id": str(self.fixture.location_public_id), "valid_until": (NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"})

    def provision(self, staff):
        return lambda: self.client.post("/api/v2/admin/practitioners", headers=self.headers, json={
            "staff_public_id": str(staff.public_id), "registration_scheme": "OPI", "registration_number": "R01-Q05"})

    @property
    def practitioner_key(self):
        return _lock_id(("practitioner", self.ids["practitioner"], "global"))


ROW = "SELECT id FROM {} WHERE id=:id FOR UPDATE"
ADVISORY = "SELECT 1 FROM (SELECT pg_advisory_xact_lock(:key)) held"
SHARED = "SELECT 1 FROM (SELECT pg_advisory_xact_lock_shared(:key)) held"


def _manager_case(manager, name):
    ids = manager.ids
    role = ("SELECT id FROM user_roles WHERE user_id=:id AND is_current FOR UPDATE", {"id": ids["user"]})
    permission = "SELECT rp.role_id FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id JOIN roles r ON r.id=rp.role_id WHERE r.code='HEALTH_MANAGER' AND p.code=:code FOR UPDATE OF rp"
    if name == "practitioner/row":
        return manager.deactivate("practitioners"), ROW.format("practitioners"), {"id": ids["practitioner"]}
    if name == "staff/row":
        return manager.deactivate("staff"), ROW.format("staff_members"), {"id": ids["staff"]}
    if name in ("practitioners/booking in progress", "staff/booking in progress"):
        return manager.deactivate(name.split("/")[0]), SHARED, {"key": manager.practitioner_key}
    if name == "relationship/lifecycle in progress":
        return manager.relate(), ADVISORY, {"key": manager.practitioner_key}
    if name == "relationship/doctor assignment":
        return manager.relate(), *role
    if name == "relationship/pair":
        fixture = manager.fixture
        return manager.relate(), ADVISORY, {"key": _longitudinal_lock_key(fixture.organization_id, fixture.patient_id, fixture.practitioner_id)}
    if name == "relationship/authorization":
        return manager.relate(), permission, {"code": "care_relationship.manage"}
    if name == "lifecycle/authorization":
        return manager.deactivate("practitioners"), permission, {"code": "staff.manage"}
    raise AssertionError(name)


MANAGER_CASES = ["practitioner/row", "staff/row", "practitioners/booking in progress", "staff/booking in progress",
                 "relationship/lifecycle in progress", "relationship/doctor assignment", "relationship/pair", "relationship/authorization",
                 "lifecycle/authorization"]


@pytest.mark.parametrize("name", MANAGER_CASES)
def test_a_manager_write_gives_up_and_changes_nothing(rules, identity_database, runtime_settings, short_limit, name):  # noqa: F811
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings)) as client:
        manager = Manager(identity_database, fixture, client)
        command, sql, params = _manager_case(manager, name)
        before = _written(identity_database)
        outcome, elapsed, waited = _outcome(identity_database, command, sql, params)
        assert outcome == REFUSED, (outcome, waited)
        assert waited and LIMIT_MS / 1000 * 0.9 <= elapsed < LIMIT_MS / 1000 + 2, elapsed
        assert _written(identity_database) == before
        again = command()                                    # explicit new attempt, the same request, after the release
        assert again.status_code in (200, 201), again.text
        assert _written(identity_database)[0] == before[0] + 1


def test_a_new_practitioner_waits_no_longer_than_the_limit(rules, identity_database, runtime_settings, short_limit):  # noqa: F811
    fixture, _ = rules
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.q05@example.com")
    with identity_database() as db:
        staff = db.scalar(select(StaffMember).where(StaffMember.user_id == nurse.user_id))
    with TestClient(identity_app(runtime_settings)) as client:
        command = Manager(identity_database, fixture, client).provision(staff)
        before = _written(identity_database)
        outcome, _elapsed, _waited = _outcome(identity_database, command, ROW.format("staff_members"), {"id": staff.id})
        assert outcome == REFUSED
        assert _written(identity_database) == before
        assert command().status_code == 201


def test_the_default_limit_is_enforced_as_configured(rules, identity_database, runtime_settings):  # noqa: F811
    """No monkeypatch: the shipped value, measured."""
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings)) as client:
        manager = Manager(identity_database, fixture, client)
        command, sql, params = _manager_case(manager, "relationship/pair")
        outcome, elapsed, _waited = _outcome(identity_database, command, sql, params, seconds=8)
    assert outcome == REFUSED and 4.5 <= elapsed < 7, elapsed


def test_a_write_already_flushed_is_rolled_back_whole(rules, identity_database, runtime_settings, short_limit):  # noqa: F811
    """The last wait of the transaction: the practitioner row is already updated when the audit row cannot be written."""
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings)) as client:
        manager = Manager(identity_database, fixture, client)
        command, before = manager.deactivate("practitioners"), _written(identity_database)
        with ThreadPoolExecutor(max_workers=1) as pool, identity_database() as db, db.begin():
            db.execute(text("LOCK TABLE audit_events IN EXCLUSIVE MODE"))
            response = pool.submit(command).result(timeout=4)
            assert (response.status_code, response.json()["code"]) == REFUSED
        assert _written(identity_database) == before
        assert command().status_code == 200


def test_every_wait_has_its_own_limit_and_a_legitimate_write_still_succeeds(rules, identity_database, runtime_settings, monkeypatch):  # noqa: F811
    """The limit is per lock, not for the whole request: two waits below it add up beyond it and the write is accepted."""
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", 1500)
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings)) as client, ThreadPoolExecutor(max_workers=3) as pool:
        manager = Manager(identity_database, fixture, client)
        holders = []
        for name in ("relationship/doctor assignment", "relationship/pair"):
            command, sql, params = _manager_case(manager, name)
            ready, go, pid = Event(), Event(), {}

            def hold(sql=sql, params=params, ready=ready, go=go, pid=pid):
                with _held(identity_database, sql, **params) as backend:
                    pid["value"] = backend; ready.set(); assert go.wait(20)
            holders.append((pool.submit(hold), go, pid)); assert ready.wait(5)
        started = time.monotonic()
        request = pool.submit(command)
        for future, go, pid in holders:
            assert _wait_for_lock_wait(identity_database, pid["value"]), "the request skipped one of the two waits"
            time.sleep(1.0)
            go.set(); future.result(timeout=5)
        response = request.result(timeout=10)
        assert response.status_code == 201, response.text
        assert time.monotonic() - started > 1.5


def test_an_unauthorized_role_is_refused_without_waiting(rules, identity_database, runtime_settings, short_limit):  # noqa: F811
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings)) as client, TestClient(identity_app(runtime_settings)) as other:
        manager = Manager(identity_database, fixture, client)
        _command, sql, params = _manager_case(manager, "relationship/pair")
        headers = _headers(other, DOCTOR)
        with _held(identity_database, sql, **params), _held(identity_database, ROW.format("practitioners"), id=fixture.practitioner_id):
            started = time.monotonic()
            one = other.post("/api/v2/care-relationships/longitudinal", headers=headers, json={
                "activation": "NOW", "patient_public_id": str(fixture.patient_public_id), "practitioner_public_id": str(fixture.practitioner_public_id),
                "location_public_id": str(fixture.location_public_id), "valid_until": (NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"})
            two = other.post(f"/api/v2/admin/lifecycle/practitioners/{fixture.practitioner_public_id}/inactivate", headers={**headers, "If-Match": '"x"'},
                             json={"reason_code": "LEFT_ORGANIZATION"})
            assert time.monotonic() - started < LIMIT_MS / 1000
    assert [(r.status_code, r.json()["code"]) for r in (one, two)] == [(403, "FORBIDDEN")] * 2


def test_a_booking_keeps_its_own_unbounded_wait(rules, identity_database, short_limit):  # noqa: F811
    """Out of the scope of Q05-B (general policy: C08, OT-01): a booking waits for the practitioner key as before."""
    fixture, _ = rules
    key = _lock_id(("practitioner", fixture.practitioner_id, "global"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _held(identity_database, ADVISORY, key=key) as holder:
            booking = pool.submit(book, identity_database, fixture)
            assert _wait_for_lock_wait(identity_database, holder)
            time.sleep(LIMIT_MS / 1000 * 2)
            assert not booking.done()
        assert booking.result(timeout=5).appointment.status == "BOOKED"


# ---- Nurse assignment and operation tokens (ADR-049) -------------------------------------------------------------------------
class Assignment:
    def __init__(self, factory, runtime_settings, client_factory=TestClient):
        self.fixture, _encounters, self.encounter, _code, _allergy, self.app = _setup(factory, runtime_settings)
        nurse = staff_principal(factory, self.fixture, "NURSE", "nurse.q05@example.com")
        with factory() as db:
            self.nurse = db.scalar(select(StaffMember).where(StaffMember.user_id == nurse.user_id))
        self.client = client_factory(self.app)

    def prepare(self, key=None):
        self.headers = _clinical_headers(self.client)
        self.token = None if key else _issue(self.client, self.headers, self.encounter, operation="clinical.participant.assign")
        key = key or self.token["key"]
        return lambda: self.client.post(f"/api/v2/encounters/{self.encounter.public_id}/participants", headers={**self.headers, "Idempotency-Key": key},
                                        json={"staff_public_id": str(self.nurse.public_id), "task_scope": "VITAL_SIGNS"})


def _nurses(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(EncounterParticipant).where(EncounterParticipant.role_code == "NURSE"))


@pytest.mark.parametrize("name", ["encounter", "practitioner", "staff", "nurse role", "authorization"])
def test_a_nurse_assignment_gives_up_and_its_token_stays_usable(identity_database, runtime_settings, short_limit, name):
    case = Assignment(identity_database, runtime_settings)
    sql, params = {
        "encounter": (ROW.format("encounters"), {"id": case.encounter.id}),
        "practitioner": (ROW.format("practitioners"), {"id": case.fixture.practitioner_id}),
        "staff": (ROW.format("staff_members"), {"id": case.nurse.id}),
        "nurse role": ("SELECT id FROM user_roles WHERE user_id=:id AND is_current FOR UPDATE", {"id": case.nurse.user_id}),
        "authorization": ("SELECT rp.role_id FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id JOIN roles r ON r.id=rp.role_id "
                          "WHERE r.code='DOCTOR' AND p.code='encounter.manage' FOR UPDATE OF rp", {}),
    }[name]
    with case.client as client:
        command = case.prepare()
        before = _written(identity_database)
        outcome, elapsed, _waited = _outcome(identity_database, command, sql, params)
        assert outcome == REFUSED and elapsed < LIMIT_MS / 1000 + 2
        assert _written(identity_database) == before and _nurses(identity_database) == 0
        # the token was neither consumed nor cancelled: the same operation is still known as not executed
        assert _status(client, case.token["operation_id"]).json()["data"]["status"] == "NOT_EXECUTED"
        first, second = command(), command()
        assert first.status_code == 201 and second.headers["idempotency-replayed"] == "true"
    assert _nurses(identity_database) == 1


@pytest.mark.parametrize("key", [None, "q05-legacy-key-0001"], ids=["token", "legacy key"])
def test_a_wait_on_the_same_key_stays_uncertain(identity_database, runtime_settings, short_limit, key):
    """The holder of the key may be the same operation, about to commit: never answered as «nothing was registered»."""
    case = Assignment(identity_database, runtime_settings)
    with case.client:
        command = case.prepare(key)
        if key is None:
            sql, params = "SELECT id FROM operation_tokens WHERE public_id=:id FOR UPDATE", {"id": case.token["operation_id"]}
        else:
            with identity_database() as db:
                user = db.scalar(text("SELECT user_id FROM staff_members s JOIN practitioners p ON p.staff_member_id=s.id WHERE p.id=:p"), {"p": case.fixture.practitioner_id})
            sql, params = ADVISORY, {"key": _lock_id(("idempotency", user, "clinical.participant.assign", key))}
        outcome, elapsed, waited = _outcome(identity_database, command, sql, params)
        assert outcome == (409, "IDEMPOTENCY_REQUEST_IN_PROGRESS") and waited and elapsed < LIMIT_MS / 1000 + 2, outcome
        assert _nurses(identity_database) == 0
        assert command().status_code == 201
    assert _nurses(identity_database) == 1


# ---- what is never reported as a lock timeout --------------------------------------------------------------------------------
def _sqlstate(error):
    return getattr(error.orig, "sqlstate", None)


def test_another_database_failure_keeps_its_own_meaning(identity_database, short_limit):
    with identity_database() as db:
        with pytest.raises(OperationalError) as statement, lock_wait.bounded_lock_waits(db), db.begin():
            db.execute(text("SET LOCAL statement_timeout = 100"))
            db.execute(text("SELECT pg_sleep(2)"))
        assert _sqlstate(statement.value) == "57014"
    with _held(identity_database, ADVISORY, key=421), identity_database() as db:
        with pytest.raises(OperationalError) as elsewhere, db.begin():             # 55P03 outside the bounded writes
            db.execute(text("SET LOCAL lock_timeout = 100"))
            db.execute(text("SELECT pg_advisory_xact_lock(421)"))
        assert _sqlstate(elsewhere.value) == "55P03"


def test_a_deadlock_is_not_a_lock_timeout(identity_database, monkeypatch):
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", 8000)                     # above deadlock_timeout (1 s)
    ready = {421: Event(), 422: Event()}

    def take(mine, other):
        with identity_database() as db:
            with lock_wait.bounded_lock_waits(db), db.begin():
                db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": mine}); ready[mine].set()
                assert ready[other].wait(5)
                db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": other})
    with ThreadPoolExecutor(max_workers=2) as pool:
        errors = [future.exception(timeout=15) for future in (pool.submit(take, 421, 422), pool.submit(take, 422, 421))]
    failed = [error for error in errors if error is not None]
    assert len(failed) == 1 and isinstance(failed[0], OperationalError) and _sqlstate(failed[0]) == "40P01", errors


def test_a_lost_connection_stays_an_uncertain_server_error(rules, identity_database, runtime_settings, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", 8000)
    fixture, _ = rules
    with TestClient(identity_app(runtime_settings), raise_server_exceptions=False) as client, ThreadPoolExecutor(max_workers=1) as pool:
        command, sql, params = _manager_case(Manager(identity_database, fixture, client), "relationship/pair")
        with _held(identity_database, sql, **params) as holder:
            request = pool.submit(command)
            assert _wait_for_lock_wait(identity_database, holder)
            with identity_database() as db:
                db.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE :h = ANY(pg_blocking_pids(pid))"), {"h": holder})
            response = request.result(timeout=8)
    assert (response.status_code, response.json()["code"]) == (500, "INTERNAL_ERROR")


def test_no_answer_before_the_rollback(identity_database, short_limit):
    """Misused inside an open transaction the timeout is not answered as «nothing was registered»: nothing proves it yet."""
    with _held(identity_database, ADVISORY, key=421), identity_database() as db, db.begin():
        with pytest.raises(OperationalError) as error, lock_wait.bounded_lock_waits(db):
            db.execute(text("SELECT pg_advisory_xact_lock(421)"))
        assert _sqlstate(error.value) == "55P03"


def test_the_limit_never_leaves_its_transaction(identity_database, short_limit):
    show = text("SHOW lock_timeout")
    with identity_database() as db:
        default = db.scalar(show); db.rollback()
        with lock_wait.bounded_lock_waits(db), db.begin():
            assert db.scalar(show) == f"{LIMIT_MS}ms"
            with db.begin_nested():
                assert db.scalar(show) == f"{LIMIT_MS}ms"
        assert db.scalar(show) == default; db.rollback()
        with pytest.raises(RuntimeError), lock_wait.bounded_lock_waits(db), db.begin():
            db.scalar(show); raise RuntimeError("any other failure")
        assert db.scalar(show) == default; db.rollback()
        with _held(identity_database, ADVISORY, key=421), pytest.raises(LockWaitTimeoutError):
            with lock_wait.bounded_lock_waits(db), db.begin():
                used = db.scalar(text("SELECT pg_backend_pid()"))
                db.execute(text("SELECT pg_advisory_xact_lock(421)"))
        assert db.execute(text("SELECT pg_backend_pid(), current_setting('lock_timeout')")).one() == (used, default)   # the same connection
