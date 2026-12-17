"""C08 Q05: every authenticated V2 write gives up after the same bounded wait for a lock (general policy; R01 covered four).

Real PostgreSQL, HTTP, runtime role; a second connection holds the lock. LOCK_WAIT_TIMEOUT means «nothing was registered», so
it is answered only when the transaction has been rolled back and no earlier transaction of the same request wrote anything. A
wait on the idempotency key stays IDEMPOTENCY_REQUEST_IN_PROGRESS. Sign-in and reads are outside the policy.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.v2.appointments.models import Appointment
from app.v2.identity.api import bounded_write
from app.v2.identity.errors import LockWaitTimeoutError
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import Location
from app.v2.scheduling.locks import _lock_id
from app.v2.shared import lock_wait
from app.v2.shared.operation_tokens import issue_lock_key
from tests_v2.identity_support import NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c052f_operation_tokens import _headers as clinical_headers, _issue, _obs, _setup, _status
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2 import test_r01_lock_wait as r01
from tests_v2.test_c07_care_relationship_rules import rules  # noqa: F401
from tests_v2.test_r01_lock_wait import ADVISORY, LIMIT_MS, REFUSED, ROW, _held, _outcome, short_limit  # noqa: F401

RECEPTION, MANAGER, ADMIN = "reception.scheduling@example.com", "c08-hm@example.com", "c08-sysadmin@example.com"


@pytest.fixture
def office(identity_database, runtime_settings):
    base = build_scheduling_fixture(identity_database)
    manager = create_user(identity_database, email=MANAGER, roles=("HEALTH_MANAGER",))
    create_user(identity_database, email=ADMIN, roles=("SYSADMIN",))
    target = create_user(identity_database, email="c08-target@example.com", roles=("RECEPTION",))
    with identity_database.begin() as db:
        for user_id in (manager, target):
            db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = base.organization_id
        user = db.get(User, target)
        out = SimpleNamespace(base=base, factory=identity_database, target=target, target_public=user.public_id)
    with TestClient(identity_app(runtime_settings)) as client:
        out.client = client
        yield out


def session_of(office, email):
    answer = login(office.client, email)
    assert answer.status_code == 200, answer.text
    return {**ORIGIN, "X-CSRF-Token": answer.json()["data"]["csrf_token"]}


def booking(office, key="c08-q05-booking-0001"):
    headers = {**session_of(office, RECEPTION), "Idempotency-Key": key}
    base = office.base
    slot = office.client.get("/api/v2/availability", params={
        "service_public_id": str(base.service_public_id), "location_public_id": str(base.location_public_id),
        "date_from": base.local_day.isoformat(), "date_to": base.local_day.isoformat(),
        "practitioner_public_id": str(base.practitioner_public_id)}).json()["items"][0]
    return lambda: office.client.post("/api/v2/appointments", headers=headers, json={
        "patient_public_id": str(base.patient_public_id), "service_public_id": str(base.service_public_id),
        "location_public_id": str(base.location_public_id), "practitioner_public_id": str(base.practitioner_public_id),
        "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]})


def case(office, name):
    """(command, SQL that takes the lock the command needs, parameters, expected status afterwards)."""
    base, client = office.base, office.client
    advisory = lambda kind, value: (ADVISORY, {"key": _lock_id((kind, value, "global"))})
    if name == "booking/practitioner":
        return booking(office), *advisory("practitioner", base.practitioner_id), 201
    if name.startswith("appointment/"):
        created = booking(office)()
        assert created.status_code == 201, created.text
        headers = {**session_of(office, RECEPTION), "If-Match": created.headers["etag"]}
        public_id = created.json()["data"]["public_id"]
        return (lambda: client.post(f"/api/v2/appointments/{public_id}/cancel", headers=headers, json={"reason_code": "PATIENT_REQUEST"}),
                "SELECT id FROM appointments WHERE public_id=:id FOR UPDATE", {"id": public_id}, 200)
    if name == "patient/row":
        headers = session_of(office, RECEPTION)
        etag = client.get(f"/api/v2/patients/{base.patient_public_id}", headers=headers).headers["etag"]
        return (lambda: client.patch(f"/api/v2/patients/{base.patient_public_id}", headers={**headers, "If-Match": etag}, json={"address": "Via Prova 1"}),
                ROW.format("patients_v2"), {"id": base.patient_id}, 200)
    if name.startswith("admin/"):
        headers = {**session_of(office, ADMIN), "If-Match": f'"user:{office.target_public}:1"'}
        url = f"/api/v2/admin/users/{office.target_public}"
        row = (ROW.format("users"), {"id": office.target})
        if name == "admin/status":
            return lambda: client.patch(f"{url}/status", headers=headers, json={"status": "SUSPENDED", "reason_code": "ADMIN_REQUEST"}), *row, 200
        if name == "admin/role":
            return (lambda: client.post(f"{url}/roles", headers=headers, json={
                "role_code": "NURSE", "organization_public_id": str(base.organization_public_id), "reason_code": "ROLE_CHANGE"}),
                "SELECT id FROM user_roles WHERE user_id=:id AND is_current FOR UPDATE", {"id": office.target}, 201)
        return lambda: client.post(f"{url}/sessions/revoke", headers=headers), *row, 204
    headers = session_of(office, MANAGER)
    place = {"practitioner_public_id": str(base.practitioner_public_id), "location_public_id": str(base.location_public_id)}
    if name == "template/practitioner":
        return (lambda: client.post("/api/v2/admin/availability-templates", headers=headers, json={
            **place, "weekday": 6, "local_start": "14:00", "local_end": "15:00", "valid_from": "2026-09-01", "valid_until": "2026-12-01"}),
            *advisory("practitioner", base.practitioner_id), 201)
    if name == "closure/organization":
        return (lambda: client.post("/api/v2/admin/closure-days", headers=headers, json={"closed_date": "2026-12-24", "reason": "Prova"}),
                *advisory("organization", base.organization_id), 201)
    if name == "role/practitioner":
        return (lambda: client.post("/api/v2/admin/practitioner-roles", headers=headers, json={**place, "code": "C08_WAIT"}),
                *advisory("practitioner", base.practitioner_id), 201)
    if name == "service/row":
        return (lambda: client.patch(f"/api/v2/admin/services/{base.service_public_id}/status", json={"status": "INACTIVE"},
                                     headers={**headers, "If-Match": f'"service:{base.service_public_id}:1"'}),
                ROW.format("healthcare_services"), {"id": base.service_id}, 200)
    if name == "authorization":
        return (lambda: client.post("/api/v2/admin/practitioner-roles", headers=headers, json={**place, "code": "C08_WAIT"}),
                "SELECT rp.role_id FROM role_permissions rp JOIN permissions p ON p.id=rp.permission_id JOIN roles r ON r.id=rp.role_id "
                "WHERE r.code='HEALTH_MANAGER' AND p.code='staff.manage' FOR UPDATE OF rp", {}, 201)
    raise AssertionError(name)


def written(factory):
    with factory() as db:
        return [db.scalar(select(func.count()).select_from(model)) for model in (AuditEvent, Appointment, UserRole)]


CASES = ["booking/practitioner", "appointment/row", "patient/row", "admin/status", "admin/role", "admin/sessions", "template/practitioner",
         "closure/organization", "role/practitioner", "service/row", "authorization"]


@pytest.mark.parametrize("name", CASES)
def test_an_authenticated_write_gives_up_and_registers_nothing(office, short_limit, name):  # noqa: F811
    command, sql, params, done = case(office, name)
    before = written(office.factory)
    outcome, elapsed, waited = _outcome(office.factory, command, sql, params)
    assert outcome == REFUSED, (outcome, waited)
    assert waited and LIMIT_MS / 1000 * 0.9 <= elapsed < LIMIT_MS / 1000 + 2, elapsed
    assert written(office.factory) == before
    again = command()                                           # an explicit new attempt after the release
    assert again.status_code == done, again.text


@pytest.mark.parametrize("held", ["SELECT id FROM sessions WHERE user_id=:id FOR UPDATE", ROW.format("users")])
def test_the_first_wait_of_a_write_the_session_of_its_author_is_bounded_too(office, short_limit, held):  # noqa: F811
    """RV3-1: the check of the session precedes the command and waits for whoever is changing that account."""
    command = booking(office)
    with office.factory() as db:
        author = db.scalar(select(User.id).where(User.email == RECEPTION))
    before = written(office.factory)
    outcome, elapsed, waited = _outcome(office.factory, command, held, {"id": author})
    assert outcome == REFUSED and waited and elapsed < LIMIT_MS / 1000 + 2, (outcome, elapsed)
    assert written(office.factory) == before and command().status_code == 201


def test_a_booking_waiting_for_its_own_key_stays_uncertain(office, short_limit):  # noqa: F811
    command = booking(office)
    with office.factory() as db:
        user = db.scalar(select(User.id).where(User.email == RECEPTION))
    key = _lock_id(("idempotency", user, "/api/v2/appointments", "c08-q05-booking-0001"))
    outcome, _elapsed, waited = _outcome(office.factory, command, ADVISORY, {"key": key})
    assert outcome == (409, "IDEMPOTENCY_REQUEST_IN_PROGRESS") and waited
    assert command().status_code == 201


@pytest.mark.parametrize("held,expected", [("encounter", REFUSED), ("token", (409, "IDEMPOTENCY_REQUEST_IN_PROGRESS"))])
def test_a_clinical_write_gives_up_and_its_token_stays_usable(identity_database, runtime_settings, short_limit, held, expected):  # noqa: F811
    _fixture, _encounters, encounter, code, _allergy, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = clinical_headers(client)
        token = _issue(client, headers, encounter)
        sql, params = {"encounter": (ROW.format("encounters"), {"id": encounter.id}),
                       "token": ("SELECT id FROM operation_tokens WHERE public_id=:id FOR UPDATE", {"id": token["operation_id"]})}[held]
        command = lambda: _obs(client, headers, encounter, token["key"], code)
        outcome, _elapsed, waited = _outcome(identity_database, command, sql, params)
        assert outcome == expected and waited
        assert _status(client, token["operation_id"]).json()["data"]["status"] == "NOT_EXECUTED"
        first, second = command(), command()
    assert first.status_code == 201 and second.headers["idempotency-replayed"] == "true"


def test_issuing_a_token_gives_up_and_leaves_none(identity_database, runtime_settings, short_limit):  # noqa: F811
    fixture, _encounters, encounter, _code, _allergy, app = _setup(identity_database, runtime_settings)
    with identity_database() as db:
        user = db.scalar(select(User.id).where(User.email == "doctor.encounter@example.com"))
    key = issue_lock_key(fixture.organization_id, user, "clinical.observation.create", "Encounter", encounter.public_id)
    with TestClient(app) as client:
        headers = clinical_headers(client)
        command = lambda: client.post("/api/v2/operations", headers=headers, json={
            "operation": "clinical.observation.create", "target_type": "Encounter", "target_public_id": str(encounter.public_id)})
        outcome, _elapsed, waited = _outcome(identity_database, command, ADVISORY, {"key": key})
        assert outcome == REFUSED and waited
        with identity_database() as db:
            assert db.scalar(text("SELECT count(*) FROM operation_tokens")) == 0
        assert command().status_code == 201


def test_sign_in_and_reads_are_outside_the_policy(office, short_limit):  # noqa: F811
    """A sign-in waits for the account row as before (its counters must be written); a read never gets the limit."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with _held(office.factory, ROW.format("users"), id=office.target) as holder:
            attempt = pool.submit(login, office.client, "c08-target@example.com")
            assert _wait_for_lock_wait(office.factory, holder)
            time.sleep(LIMIT_MS / 1000 * 1.5)
            assert not attempt.done()
        assert attempt.result(timeout=10).status_code == 200


# The only writes without the limit (api-contracts.md, C08 Q05): whoever adds a route decides here, on purpose.
UNBOUNDED = {"/auth/login", "/auth/login/verified/options", "/auth/login/verified", "/auth/logout", "/auth/password-recovery", "/auth/password-reset",
             "/auth/invitations/activate", "/auth/mfa/totp/enroll", "/auth/mfa/totp/confirm", "/auth/mfa/webauthn/registration/options",
             "/auth/mfa/webauthn/registration/verify", "/auth/mfa/webauthn/authentication/options", "/auth/mfa/webauthn/authentication/verify",
             "/auth/mfa/verify"}                  # removing a factor and renewing the recovery codes are ordinary, bounded writes


def test_every_write_route_is_bounded_except_the_declared_ones_and_no_read_is(runtime_settings):
    """RV7-4: an inventory of the real application, so that a new write cannot escape the policy unnoticed."""
    def reaches(dependant):
        return dependant.call is bounded_write or any(reaches(inner) for inner in dependant.dependencies)
    routes = [route for route in identity_app(runtime_settings).routes if getattr(route, "dependant", None) and route.path.startswith("/api/v2")]
    writes = [route for route in routes if route.methods & {"POST", "PUT", "PATCH", "DELETE"}]
    assert len(writes) > 60 and len(routes) - len(writes) > 40
    assert {route.path.removeprefix("/api/v2") for route in writes if not reaches(route.dependant)} == UNBOUNDED
    assert [route.path for route in routes if route not in writes and reaches(route.dependant)] == []


# ---- what can never be reported as «nothing was registered» ----------------------------------------------------------------------
def rename(db, value, base):
    db.get(Location, base.location_id).name = value
    db.flush()


@pytest.mark.parametrize("how", ["orm", "bulk"])
def test_after_a_committed_write_the_request_is_no_longer_limited_nor_called_unregistered(office, short_limit, how):  # noqa: F811
    with office.factory() as db:
        lock_wait.bound_request(db)
        with db.begin():
            if how == "orm":
                rename(db, "Sede confermata", office.base)
            else:
                db.execute(Location.__table__.update().where(Location.id == office.base.location_id).values(name="Sede confermata"))
        with _held(office.factory, ADVISORY, key=771):
            with pytest.raises(OperationalError), lock_wait.answered_lock_waits(db), db.begin():
                assert db.scalar(text("SHOW lock_timeout")) == "0"       # the rest of the request waits as before
                db.execute(text("SET LOCAL lock_timeout = 100"))         # any limit of another origin
                db.execute(text("SELECT pg_advisory_xact_lock(771)"))


@pytest.mark.parametrize("first", ["read", "rolled back write"])
def test_an_earlier_transaction_that_wrote_nothing_keeps_the_certain_answer(office, short_limit, first):  # noqa: F811
    with office.factory() as db:
        lock_wait.bound_request(db)
        if first == "read":
            with db.begin():
                db.get(Location, office.base.location_id)
        else:
            with pytest.raises(RuntimeError), db.begin():
                rename(db, "Mai confermata", office.base)
                raise RuntimeError("refused")
        with _held(office.factory, ADVISORY, key=771), pytest.raises(LockWaitTimeoutError):
            with lock_wait.answered_lock_waits(db), db.begin():
                db.execute(text("SET LOCAL statement_timeout = 10000"))  # if the limit were missing: a failure, not an endless wait
                db.execute(text("SELECT pg_advisory_xact_lock(771)"))


def test_a_rolled_back_write_is_not_attributed_to_the_next_commit(office, short_limit):  # noqa: F811
    """RV7-5: refused write, then a transaction that only reads and commits: still nothing was registered."""
    with office.factory() as db:
        lock_wait.bound_request(db)
        with pytest.raises(RuntimeError), db.begin():
            rename(db, "Mai confermata", office.base)
            raise RuntimeError("refused")
        with db.begin():
            db.scalar(text("SELECT 1"))
        with _held(office.factory, ADVISORY, key=771), pytest.raises(LockWaitTimeoutError):
            with lock_wait.answered_lock_waits(db), db.begin():
                db.execute(text("SET LOCAL statement_timeout = 10000"))  # as above: a failure, not an endless wait
                db.execute(text("SELECT pg_advisory_xact_lock(771)"))


def test_a_savepoint_is_not_a_commit(office, short_limit):  # noqa: F811
    with office.factory() as db:
        lock_wait.bound_request(db)
        with _held(office.factory, ADVISORY, key=771), pytest.raises(LockWaitTimeoutError):
            with lock_wait.answered_lock_waits(db), db.begin():
                db.execute(text("SET LOCAL statement_timeout = 10000"))  # as above: a failure, not an endless wait
                with db.begin_nested():
                    rename(db, "Mai confermata", office.base)
                db.execute(text("SELECT pg_advisory_xact_lock(771)"))
    with office.factory() as db:
        assert db.get(Location, office.base.location_id).name == "Roma"


def test_a_local_limit_inside_a_request_leaves_the_general_one(office, short_limit):  # noqa: F811
    with office.factory() as db:
        lock_wait.bound_request(db)
        with lock_wait.bounded_lock_waits(db), db.begin():
            db.scalar(text("SELECT 1"))
        with db.begin():
            assert db.scalar(text("SHOW lock_timeout")) == f"{LIMIT_MS}ms"


def test_a_local_limit_after_a_committed_write_does_not_say_that_nothing_was_registered(office, short_limit):  # noqa: F811
    """RV1-4: the same condition for both policies: «nothing was registered» is said of the whole request."""
    with office.factory() as db:
        lock_wait.bound_request(db)
        with db.begin():
            rename(db, "Gia' confermata", office.base)
        with _held(office.factory, ADVISORY, key=771), pytest.raises(OperationalError):
            with lock_wait.answered_lock_waits(db), lock_wait.bounded_lock_waits(db), db.begin():
                db.execute(text("SELECT pg_advisory_xact_lock(771)"))


def test_the_limit_does_not_survive_the_request(office, short_limit):  # noqa: F811
    """The connection returns to the pool with its own setting (every idle connection is looked at, not the first one only)."""
    case(office, "role/practitioner")[0]()
    factory = office.client.app.state.session_factory
    idle = factory.kw["bind"].pool.checkedin()
    assert idle >= 1
    sessions = [factory() for _ in range(idle)]
    try:
        assert [db.scalar(text("SHOW lock_timeout")) for db in sessions] == ["0"] * idle
    finally:
        for db in sessions: db.close()


@pytest.mark.parametrize("command", ["practitioner/row", "relationship/pair", "new practitioner"])
def test_the_r01_manager_commands_keep_their_own_limit_without_the_general_one(rules, identity_database, runtime_settings, short_limit, monkeypatch, command):  # noqa: F811
    """The limit inside the services does not depend on the one of the request: with the general policy off, the same R01 checks pass."""
    monkeypatch.setattr("app.v2.identity.api.bound_request", lambda db: None)
    if command == "new practitioner":
        r01.test_a_new_practitioner_waits_no_longer_than_the_limit(rules, identity_database, runtime_settings, short_limit)
    else:
        r01.test_a_manager_write_gives_up_and_changes_nothing(rules, identity_database, runtime_settings, short_limit, command)


def test_the_nurse_assignment_keeps_its_own_limit_without_the_general_one(identity_database, runtime_settings, short_limit, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.v2.identity.api.bound_request", lambda db: None)
    r01.test_a_nurse_assignment_gives_up_and_its_token_stays_usable(identity_database, runtime_settings, short_limit, "encounter")
