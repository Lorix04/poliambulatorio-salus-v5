"""C06 ADR-049 Rev2 (user decision PD-01 option A, 2026-12-12): atomic issuance of operation tokens, and the Nurse's
token for `clinical.observation.create` only. Real PostgreSQL, API under the runtime role.

Rev2 contract:
- POST /api/v2/operations takes a TRANSACTION-SCOPED PostgreSQL advisory lock on (organization, user, operation, target)
  (pg_advisory_xact_lock: it serializes issuers in every application process on the same database), then refuses with
  409 OPERATION_PENDING when that caller already has an UNSETTLED token for that operation and target: ISSUED and still
  usable, or CONSUMED and not acknowledged. details.operation_ids lists only those opaque handles (no clinical data).
- The client never issues another token on its own after OPERATION_PENDING: it reconciles the earlier operation (status,
  cancel an unused one, acknowledge a completed one, «Registra come nuovo valore» after acknowledging).
- Issuance never takes a token-row lock, so it never waits for an in-flight write and cannot deadlock with it.
- NURSE may issue `clinical.observation.create` only (the only Nurse write of the UI); the operation's own permission is
  required (observation.create, already a Nurse permission). Issuance stays target-blind (no existence oracle); every
  execution, replay and status read re-checks the assignment and C06-AUTH-01 (responsible Doctor's relationship).
"""
from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from app.v2.appointments.models import OperationToken
from app.v2.clinical.models import CareRelationship, Observation
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import OperationPendingError
from app.v2.organization.models import StaffMember
from app.v2.shared.operation_tokens import issue_lock_key
from tests_v2.l2_support import other_organization, second_doctor
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs, _setup
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal
from tests_v2.test_patient_portal import _app

OP = "clinical.observation.create"


def _try_issue(client, headers, encounter, operation=OP):
    return client.post("/api/v2/operations", headers=headers, json={"operation": operation, "target_type": "Encounter",
                                                                    "target_public_id": str(encounter.public_id)})


def _tokens(factory, **filters):
    return _count(factory, OperationToken, **filters)


# --- same account -----------------------------------------------------------------------------------------------------
def test_second_issue_while_one_is_unused_is_operation_pending_and_issues_nothing(identity_database, runtime_settings) -> None:
    _f, _e, encounter, _code, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        first = _issue(client, headers, encounter)
        second = _try_issue(client, headers, encounter)
    assert second.status_code == 409 and second.json()["code"] == "OPERATION_PENDING", second.text
    assert second.json()["details"] == {"operation_ids": [first["operation_id"]]}
    assert "key" not in second.text and _tokens(identity_database) == 1


def test_two_tabs_listing_together_now_write_once(identity_database, runtime_settings) -> None:
    """EXT-C052F-01 G3 closed: both tabs saw nothing pending; the second issue is refused, so only one token can write."""
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        a = _issue(client, headers, encounter)
        refused = _try_issue(client, headers, encounter)
        assert refused.status_code == 409 and refused.json()["code"] == "OPERATION_PENDING"
        assert _obs(client, headers, encounter, a["key"], code_id).status_code == 201
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_consumed_not_acknowledged_blocks_until_acknowledged_then_an_intentional_identical_value_is_allowed(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        a = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, a["key"], code_id).status_code == 201      # response lost after commit
        pending = _try_issue(client, headers, encounter)
        assert pending.status_code == 409 and pending.json()["details"]["operation_ids"] == [a["operation_id"]]
        status = client.get(f"/api/v2/operations/{a['operation_id']}").json()["data"]
        assert status["status"] == "COMPLETED"                                              # reconciliation shows the result
        assert client.post(f"/api/v2/operations/{a['operation_id']}/acknowledge", headers=headers).status_code == 200
        b = _issue(client, headers, encounter)                                              # «Registra come nuovo valore»
        assert _obs(client, headers, encounter, b["key"], code_id).status_code == 201
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 2


def test_cancelled_and_expired_tokens_do_not_block(identity_database, runtime_settings) -> None:
    _f, _e, encounter, _code, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        a = _issue(client, headers, encounter)
        assert client.post(f"/api/v2/operations/{a['operation_id']}/cancel", headers=headers).status_code == 200
        tokens = app.state.operation_token_service
        live_clock = tokens.clock

        class Earlier:  # issued 12 h + 1 s ago (the binding columns are immutable, as in test_c052f_operation_tokens.py)
            @staticmethod
            def now():
                return live_clock.now() - timedelta(hours=12, seconds=1)

        tokens.clock = Earlier()
        try:
            _issue(client, headers, encounter)                                   # unused, now expired
        finally:
            tokens.clock = live_clock
        c = _try_issue(client, headers, encounter)
    assert c.status_code == 201, c.text


def test_another_operation_or_target_is_independent(identity_database, runtime_settings) -> None:
    _f, _e, encounter, _code, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        _issue(client, headers, encounter)
        assert _try_issue(client, headers, encounter, operation="clinical.allergy.create").status_code == 201


# --- other accounts and organizations ---------------------------------------------------------------------------------
def test_another_user_and_another_organization_are_never_blocked(identity_database, runtime_settings) -> None:
    fixture, _e, encounter, _code, _a, app = _setup(identity_database, runtime_settings)
    second_doctor(identity_database, fixture, email="doctor.c06.rev2@example.com", code="C06R2", location_id=fixture.location_id)
    org_id, loc_id = other_organization(identity_database, "C06ORG")
    second_doctor(identity_database, fixture, email="doctor.c06.org@example.com", code="C06OR", location_id=loc_id, organization_id=org_id)
    with TestClient(app) as client:
        _issue(client, _headers(client), encounter)
    for email in ("doctor.c06.rev2@example.com", "doctor.c06.org@example.com"):
        with TestClient(app) as other:
            assert _try_issue(other, _headers(other, email), encounter).status_code == 201
    assert _tokens(identity_database) == 3


# --- concurrency: PostgreSQL-level serialization ------------------------------------------------------------------------
def test_a_transaction_holding_the_issue_lock_serializes_another_process(identity_database, runtime_settings) -> None:
    """Another application process is simulated by a separate database session that holds the advisory lock of the same
    (organization, user, operation, target) and inserts a token before committing: the API issue waits on PostgreSQL,
    then sees that token and refuses with OPERATION_PENDING."""
    fixture, doctor, encounters, _clinical, encounter, _code, _allergy = start_context(identity_database)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    with TestClient(app) as client:
        headers = _headers(client)
        with identity_database() as holder:
            holder.begin()
            principal_user = doctor.user_id
            holder.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": issue_lock_key(fixture.organization_id, principal_user, OP, "Encounter", encounter.public_id)})
            blocker = holder.scalar(text("SELECT pg_backend_pid()"))
            with ThreadPoolExecutor(max_workers=1) as pool:
                issuing = pool.submit(_try_issue, client, headers, encounter)
                assert _blocked_by(identity_database, blocker), "the issue did not wait for the advisory lock"
                now = encounters.clock.now()
                holder.add(OperationToken(user_id=principal_user, organization_id=fixture.organization_id, operation=OP, target_type="Encounter",
                                          target_public_id=encounter.public_id, key_digest=b"\x01" * 32, status="ISSUED",
                                          created_at=now, usable_until=now + timedelta(hours=12), retain_until=now + timedelta(days=30)))
                holder.commit()
                response = issuing.result(timeout=15)
    assert response.status_code == 409 and response.json()["code"] == "OPERATION_PENDING", response.text
    assert _tokens(identity_database) == 1


def test_simultaneous_issues_of_the_same_account_yield_exactly_one_token(identity_database, runtime_settings) -> None:
    fixture, doctor, encounters, _clinical, encounter, _code, _allergy = start_context(identity_database)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    service = app.state.operation_token_service
    barrier = threading.Barrier(4)

    def issue_once():
        barrier.wait(5)
        with identity_database() as db:
            try:
                service.issue(db, _with_permissions(doctor), operation=OP, target_type="Encounter", target_public_id=encounter.public_id)
                return "issued"
            except OperationPendingError:
                return "pending"

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = sorted(pool.map(lambda _i: issue_once(), range(4)))
    assert outcomes == ["issued", "pending", "pending", "pending"]
    assert _tokens(identity_database) == 1


def test_issue_never_waits_for_an_in_flight_write_holding_the_token(identity_database, runtime_settings, monkeypatch) -> None:
    """No deadlock and no wait: while a write holds the token row (IN_PROGRESS), a new issue answers OPERATION_PENDING at once."""
    fixture, doctor, encounters, _clinical, encounter, code_id, _allergy = start_context(identity_database)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    service = app.state.clinical_record_service
    original, paused, go = service._audit, threading.Event(), threading.Event()

    def audit_then_pause(*args, **kwargs):
        result = original(*args, **kwargs)
        paused.set(); go.wait(10)
        return result

    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        monkeypatch.setattr(service, "_audit", audit_then_pause)
        with ThreadPoolExecutor(max_workers=1) as pool:
            writer = pool.submit(_obs, client, headers, encounter, token["key"], code_id)
            assert paused.wait(10)
            try:
                with identity_database() as db:
                    with pytest.raises(OperationPendingError):
                        app.state.operation_token_service.issue(db, _with_permissions(doctor), operation=OP, target_type="Encounter",
                                                                target_public_id=encounter.public_id)
            finally:
                go.set()
            assert writer.result(timeout=15).status_code == 201
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


# --- Nurse ------------------------------------------------------------------------------------------------------------
def _nurse_setup(factory, runtime_settings, scope="VITAL_SIGNS"):
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(factory)
    nurse = staff_principal(factory, fixture, "NURSE", "nurse.rev2@example.com")
    with factory() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with factory() as db:
        clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope=scope, request_id=None)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    return encounter, code_id, app


def _revoke_episode(factory, encounter):
    with factory.begin() as db:
        db.execute(update(CareRelationship).where(CareRelationship.encounter_id == encounter.id, CareRelationship.status == "ACTIVE")
                   .values(status="REVOKED"))


def test_nurse_issues_and_uses_an_observation_token_once(identity_database, runtime_settings) -> None:
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        token = _issue(client, headers, encounter)
        first = _obs(client, headers, encounter, token["key"], code_id)
        replay = _obs(client, headers, encounter, token["key"], code_id)
        other = _try_issue(client, headers, encounter, operation="clinical.allergy.create")
    assert first.status_code == 201 and replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert other.status_code == 403                                   # Nurse: observation tokens only, no other operation
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_nurse_token_issued_before_the_revocation_cannot_write_and_replay_status_are_masked(identity_database, runtime_settings) -> None:
    encounter, code_id, app = _nurse_setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.rev2@example.com")
        used = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, used["key"], code_id).status_code == 201
        assert client.post(f"/api/v2/operations/{used['operation_id']}/acknowledge", headers=headers).status_code == 200
        unused = _issue(client, headers, encounter)                              # issued while the relationship is valid
        _revoke_episode(identity_database, encounter)
        write = _obs(client, headers, encounter, unused["key"], code_id, value="90")
        replay = _obs(client, headers, encounter, used["key"], code_id)
        status = client.get(f"/api/v2/operations/{used['operation_id']}").json()["data"]
    assert write.status_code == 404 and replay.status_code == 404
    assert status["status"] == "NOT_RECONCILABLE" and "result_public_id" not in status
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_nurse_without_assignment_can_issue_but_never_write(identity_database, runtime_settings) -> None:
    """Issuance is target-blind (no existence oracle) and grants nothing."""
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
    staff_principal(identity_database, fixture, "NURSE", "nurse.unassigned@example.com")
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.unassigned@example.com")
        token = _issue(client, headers, encounter)
        write = _obs(client, headers, encounter, token["key"], code_id)
    assert write.status_code == 404 and _count(identity_database, Observation) == 0


# --- helpers -----------------------------------------------------------------------------------------------------------
def _with_permissions(principal):
    from dataclasses import replace
    from tests_v2.l2_support import role_permissions
    return replace(principal, permissions=role_permissions(_FACTORY["db"], principal.active_role_code))


_FACTORY: dict = {}


@pytest.fixture(autouse=True)
def _remember_factory(identity_database):
    _FACTORY["db"] = identity_database
    yield
    _FACTORY.clear()


def _blocked_by(factory, blocker_pid, timeout=10.0):
    import time
    deadline = time.monotonic() + timeout
    with factory() as probe:
        while time.monotonic() < deadline:
            waiting = probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                        "AND pid <> pg_backend_pid() AND :b = ANY(pg_blocking_pids(pid))"), {"b": blocker_pid})
            probe.rollback()
            if waiting:
                return True
            time.sleep(0.02)
    return False
