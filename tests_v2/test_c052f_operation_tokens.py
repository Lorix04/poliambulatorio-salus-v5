"""C05.2-final EXT-C051-01 / EXT-C052-02: server-issued operation tokens with server-side reconciliation (real PostgreSQL,
API under the RUNTIME database role, so the grants of migration 0027 are proven sufficient).

Contract (docs/v2/api-contracts.md, C05.2-final section; ADR-049):
- POST /api/v2/operations {operation, target_type, target_public_id} issues the identity of ONE logical operation BEFORE
  the mutation: an opaque secret key (``op_`` + 43 base64url chars, 256 random bits; stored only as a SHA-256 digest) and a
  public handle (``operation_id``). Bound to user, organization, operation and target. DOCTOR only for now (Nurse and
  Reception reuse the contract later); the operation's own permission is required; no new permission code.
- The key is sent as Idempotency-Key. A key with the ``op_`` prefix is ALWAYS resolved through the token table: unknown
  (forged, other user's, purged) -> 409 OPERATION_UNKNOWN; unused past usable_until (12 h) -> 409 OPERATION_EXPIRED;
  cancelled -> 409 OPERATION_CANCELLED; other operation/target/payload -> 409 IDEMPOTENCY_CONFLICT. Never a new write.
  A consumed token replays its result (re-authorized) until retain_until (30 days), also after usable_until.
- GET /api/v2/operations/{id}, GET /api/v2/operations?target_public_id=...: read-only status NOT_EXECUTED / IN_PROGRESS /
  COMPLETED / CANCELLED / EXPIRED / NOT_RECONCILABLE; the result id only while the target is still visible to the caller.
- POST .../cancel (unused only) makes a late in-flight request fail; POST .../acknowledge hides a settled operation.
- The token alone grants nothing: no clinical data in the token, its status or its listing.
"""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select, text, update

from app.v2.appointments.models import OperationToken
from app.v2.clinical.models import Allergy, CareRelationship, EncounterParticipant, MedicationStatement, Observation, Problem
from app.v2.documents.models import Document
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import StaffMember
from app.v2.reports.models import Report
from tests_v2.l2_support import second_doctor
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal
from tests_v2.test_patient_portal import ORIGIN, _app, _login
from tests_v2.test_reports_documents import PDF

OBS = {"value_type": "QUANTITY", "value_numeric": "72", "unit_code": "/min", "status": "FINAL"}


def _setup(factory, runtime_settings, tmp_path=None):
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(factory)
    settings = runtime_settings.model_copy(update={"document_storage_root": tmp_path}) if tmp_path else runtime_settings
    app = _app(settings, InMemoryIdentityDelivery(), encounters.clock)
    return fixture, encounters, encounter, code_id, allergy_id, app


def _headers(client, email="doctor.encounter@example.com"):
    context = _login(client, email)
    return {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}


def _issue(client, headers, encounter, operation="clinical.observation.create", target_type="Encounter", target=None):
    response = client.post("/api/v2/operations", headers=headers, json={
        "operation": operation, "target_type": target_type, "target_public_id": str(target or encounter.public_id)})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _count(factory, model, **filters):
    with factory() as db:
        statement = select(func.count()).select_from(model)
        for name, value in filters.items():
            statement = statement.where(getattr(model, name) == value)
        return db.scalar(statement)


def _audits(factory, code):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def _obs(client, headers, encounter, key, code_id, value="72"):
    return client.post(f"/api/v2/encounters/{encounter.public_id}/observations", headers={**headers, "Idempotency-Key": key},
                       json={**OBS, "value_numeric": value, "clinical_code_public_id": str(code_id)})


def _status(client, operation_id):
    return client.get(f"/api/v2/operations/{operation_id}")


# ---------------------------------------------------------------- issuance and token properties
def test_issue_returns_an_opaque_key_stored_only_as_a_digest(identity_database, runtime_settings) -> None:
    _f, _e, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        status = _status(client, token["operation_id"])
    assert token["key"].startswith("op_") and len(token["key"]) == 46
    assert token["status"] == "NOT_EXECUTED" and token["operation"] == "clinical.observation.create"
    assert status.status_code == 200 and status.json()["data"]["status"] == "NOT_EXECUTED"
    assert "key" not in status.json()["data"]  # the secret is returned once, at issuance
    with identity_database() as db:
        row = db.scalar(select(OperationToken))
        assert row.status == "ISSUED" and len(row.key_digest) == 32 and token["key"].encode() not in row.key_digest
        assert row.usable_until - row.created_at == timedelta(hours=12)
        assert row.retain_until - row.created_at == timedelta(days=30)
        assert row.request_fingerprint is None and row.result_public_id is None
        columns = {column.name for column in OperationToken.__table__.columns}
    assert not columns & {"payload", "value", "note", "body", "key"}  # no clinical content, no clear key


@pytest.mark.parametrize("body,code", [
    ({"operation": "clinical.unknown", "target_type": "Encounter"}, 422),
    ({"operation": "clinical.observation.create", "target_type": "Patient"}, 422),
    ({"operation": "document.upload", "target_type": "Patient"}, 422),
    # RV22 OT-04: unknown fields are refused (mass assignment), e.g. an attempt to choose the state or the user.
    ({"operation": "clinical.observation.create", "target_type": "Encounter", "status": "CONSUMED"}, 422),
    ({"operation": "clinical.observation.create", "target_type": "Encounter", "user_id": "x"}, 422),
])
def test_issue_refuses_unknown_operations_and_targets(identity_database, runtime_settings, body, code) -> None:
    _f, _e, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        response = client.post("/api/v2/operations", headers=_headers(client), json={**body, "target_public_id": str(encounter.public_id)})
    assert response.status_code == code
    assert _count(identity_database, OperationToken) == 0


def test_issue_is_doctor_only_and_needs_a_session_and_csrf(identity_database, runtime_settings) -> None:
    # C06 ADR-049 Rev2 adaptation (user decision PD-01, «un token per ogni singolo parametro registrato»): NURSE may now
    # obtain a token for clinical.observation.create ONLY. The original refusal is kept for every other operation (here the
    # allergy create, which shares the observation.create permission, so the refusal comes from the role/operation rule and
    # not from the permission). Unauthenticated issue and the zero-token-on-refusal assertions are unchanged.
    fixture, _e, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    staff_principal(identity_database, fixture, "NURSE", "nurse.token.c052f@example.com")
    body = {"operation": "clinical.observation.create", "target_type": "Encounter", "target_public_id": str(encounter.public_id)}
    refused_body = {**body, "operation": "clinical.allergy.create"}
    with TestClient(app) as client:
        assert client.post("/api/v2/operations", headers=ORIGIN, json=body).status_code in {401, 403}
    with TestClient(app) as client:
        headers = _headers(client, "nurse.token.c052f@example.com")
        nurse = client.post("/api/v2/operations", headers=headers, json=refused_body)
        assert nurse.status_code == 403
        assert _count(identity_database, OperationToken) == 0
        allowed = client.post("/api/v2/operations", headers=headers, json=body)
    assert allowed.status_code == 201
    assert _count(identity_database, OperationToken) == 1


# ---------------------------------------------------------------- execution with a token
def test_lost_response_after_commit_is_replayed_once_and_status_is_completed(identity_database, runtime_settings, monkeypatch) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    service = app.state.clinical_record_service
    original, calls = service.observation_dict, {"n": 0}

    def flaky(row, db):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated failure after commit")
        return original(row, db)

    monkeypatch.setattr(service, "observation_dict", flaky)
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, token["key"], code_id).status_code == 500
        status = _status(client, token["operation_id"]).json()["data"]
        replay = _obs(client, headers, encounter, token["key"], code_id)
    assert status["status"] == "COMPLETED" and status["result_resource_type"] == "Observation"
    assert replay.status_code == 201 and replay.headers["idempotency-replayed"] == "true"
    assert replay.json()["data"]["public_id"] == status["result_public_id"]
    assert _count(identity_database, Observation) == 1 and _audits(identity_database, "OBSERVATION_CREATED") == 1


def test_modified_payload_with_the_same_token_is_a_conflict(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, token["key"], code_id, "72").status_code == 201
        conflict = _obs(client, headers, encounter, token["key"], code_id, "73")
    assert conflict.status_code == 409 and conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert _count(identity_database, Observation) == 1


def test_intentional_identical_new_measurement_needs_a_new_token(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        # C06 ADR-049 Rev2 adaptation: the second token can be issued only once the first operation is settled (completed
        # and acknowledged); before that, issue answers 409 OPERATION_PENDING (pinned in test_c06_operation_tokens_rev2.py).
        first = _issue(client, headers, encounter)
        a = _obs(client, headers, encounter, first["key"], code_id)
        retry = _obs(client, headers, encounter, first["key"], code_id)
        assert client.post(f"/api/v2/operations/{first['operation_id']}/acknowledge", headers=headers).status_code == 200
        second = _issue(client, headers, encounter)
        b = _obs(client, headers, encounter, second["key"], code_id)
    assert retry.json()["data"]["public_id"] == a.json()["data"]["public_id"]  # a retry: same operation
    assert b.status_code == 201 and b.json()["data"]["public_id"] != a.json()["data"]["public_id"]  # a new measurement
    assert _count(identity_database, Observation) == 2 and _audits(identity_database, "OBSERVATION_CREATED") == 2


def test_token_is_bound_to_operation_and_target(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        other_op = client.post(f"/api/v2/encounters/{encounter.public_id}/allergies", headers={**headers, "Idempotency-Key": token["key"]},
                               json={"clinical_code_public_id": str(allergy_id), "assertion": "PRESENT", "clinical_status": "ACTIVE"})
        with identity_database() as db:
            other_target = db.scalar(select(Report.public_id))  # any other uuid: never this encounter
        wrong_target = client.post(f"/api/v2/encounters/{other_target or '00000000-0000-4000-8000-000000000000'}/observations",
                                   headers={**headers, "Idempotency-Key": token["key"]}, json={**OBS, "clinical_code_public_id": str(code_id)})
    assert other_op.status_code == 409 and other_op.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert wrong_target.status_code == 409 and wrong_target.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert _count(identity_database, Allergy) == 0 and _count(identity_database, Observation) == 0


@pytest.mark.parametrize("forged", ["op_" + "A" * 43, "op_unknown-0000000000000000"])
def test_unknown_or_forged_token_is_refused_never_a_write(identity_database, runtime_settings, forged) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        response = _obs(client, _headers(client), encounter, forged, code_id)
    assert response.status_code == 409 and response.json()["code"] == "OPERATION_UNKNOWN"
    assert _count(identity_database, Observation) == 0


def test_another_account_cannot_use_or_read_the_token(identity_database, runtime_settings) -> None:
    fixture, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    second_doctor(identity_database, fixture, email="doctor.token.b@example.com", code="C052FB", location_id=fixture.location_id)
    with TestClient(app) as client:
        token = _issue(client, _headers(client), encounter)
    with TestClient(app) as other:
        headers = _headers(other, "doctor.token.b@example.com")
        used = _obs(other, headers, encounter, token["key"], code_id)
        read = _status(other, token["operation_id"])
        cancel = other.post(f"/api/v2/operations/{token['operation_id']}/cancel", headers=headers)
        listed = other.get(f"/api/v2/operations?target_public_id={encounter.public_id}")
    assert used.status_code == 409 and used.json()["code"] == "OPERATION_UNKNOWN"
    assert read.status_code == 404 and cancel.status_code == 404
    assert listed.status_code == 200 and listed.json()["items"] == []
    assert _count(identity_database, Observation) == 0


def test_expired_unused_token_is_refused_and_a_consumed_one_still_replays(identity_database, runtime_settings) -> None:
    _f, _encounters, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    tokens = app.state.operation_token_service
    live_clock = tokens.clock

    class Earlier:  # both tokens issued 12 h + 1 s ago (the session clock is not moved; the binding columns are immutable)
        @staticmethod
        def now():
            return live_clock.now() - timedelta(hours=12, seconds=1)

    class Earliest:  # C06 ADR-049 Rev2 adaptation: the first one 12 h before that, so it is already expired (not unsettled)
        @staticmethod  # when the second is issued; two simultaneously usable tokens are refused by Rev2.
        def now():
            return live_clock.now() - timedelta(hours=24, seconds=2)

    with TestClient(app) as client:
        headers = _headers(client)
        try:
            tokens.clock = Earliest()
            used = _issue(client, headers, encounter)
            tokens.clock = Earlier()
            unused = _issue(client, headers, encounter)
        finally:
            tokens.clock = live_clock
        with identity_database() as db:
            assert all(row.usable_until < live_clock.now() for row in db.scalars(select(OperationToken)))
        expired = _obs(client, headers, encounter, unused["key"], code_id)
        first_expired = _obs(client, headers, encounter, used["key"], code_id)
        assert first_expired.status_code == 409 and first_expired.json()["code"] == "OPERATION_EXPIRED"
        fresh = _issue(client, headers, encounter)
        first = _obs(client, headers, encounter, fresh["key"], code_id)
        guard = app.state.clinical_record_service.idempotency
        guard_clock = guard.clock

        class Later:  # the execution guard 12 h + 1 s later: a CONSUMED token still replays (retained 30 days)
            @staticmethod
            def now():
                return guard_clock.now() + timedelta(hours=12, seconds=1)

        guard.clock = Later()
        try:
            replay = _obs(client, headers, encounter, fresh["key"], code_id)
        finally:
            guard.clock = guard_clock
        status = _status(client, unused["operation_id"]).json()["data"]["status"]
    assert expired.status_code == 409 and expired.json()["code"] == "OPERATION_EXPIRED"
    assert replay.status_code == 201 and replay.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert status == "EXPIRED"
    assert _count(identity_database, Observation) == 1


def test_a_purged_token_never_turns_a_late_retry_into_a_new_write(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, token["key"], code_id).status_code == 201
        with identity_database.begin() as db:  # owner purge after retain_until (C08 job)
            db.execute(delete(OperationToken))
        late = _obs(client, headers, encounter, token["key"], code_id)
    assert late.status_code == 409 and late.json()["code"] == "OPERATION_UNKNOWN"
    assert _count(identity_database, Observation) == 1


def test_cancel_prevents_a_late_in_flight_request_and_consumed_cannot_be_cancelled(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        # C06 ADR-049 Rev2 adaptation: the second token is issued after the cancel (a cancelled token is settled).
        token = _issue(client, headers, encounter)
        cancelled = client.post(f"/api/v2/operations/{token['operation_id']}/cancel", headers=headers)
        done = _issue(client, headers, encounter)
        late = _obs(client, headers, encounter, token["key"], code_id)
        assert _obs(client, headers, encounter, done["key"], code_id).status_code == 201
        refused = client.post(f"/api/v2/operations/{done['operation_id']}/cancel", headers=headers)
    assert cancelled.status_code == 200 and cancelled.json()["data"]["status"] == "CANCELLED"
    assert late.status_code == 409 and late.json()["code"] == "OPERATION_CANCELLED"
    assert refused.status_code == 409
    assert _count(identity_database, Observation) == 1


def test_status_after_relationship_revocation_is_not_reconcilable_without_the_result(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        created = _obs(client, headers, encounter, token["key"], code_id)
        with identity_database.begin() as db:
            db.execute(update(CareRelationship).where(CareRelationship.encounter_id == encounter.id).values(status="REVOKED"))
        status = _status(client, token["operation_id"])
        replay = _obs(client, headers, encounter, token["key"], code_id)
    assert status.status_code == 200 and status.json()["data"]["status"] == "NOT_RECONCILABLE"
    assert created.json()["data"]["public_id"] not in status.text and "result_public_id" not in status.json()["data"]
    assert replay.status_code == 404  # replay re-authorized as before (C05.1)
    assert _count(identity_database, Observation) == 1


def test_status_reports_in_progress_while_the_write_holds_the_token_and_writes_nothing(identity_database, runtime_settings, monkeypatch) -> None:
    """The status is read by the same user in another transaction (service level). Over HTTP with the SAME session the read
    waits for the session row held by the in-flight write and then returns the final outcome (never a wrong one)."""
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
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
                    status = app.state.operation_token_service.status(db, doctor, token["operation_id"])["status"]
            finally:
                go.set()
            assert writer.result(timeout=15).status_code == 201
        after = _status(client, token["operation_id"]).json()["data"]["status"]
    assert (status, after) == ("IN_PROGRESS", "COMPLETED")
    assert _count(identity_database, Observation) == 1


def test_two_tabs_send_the_same_token_concurrently_and_write_once(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: _obs(client, headers, encounter, token["key"], code_id), range(4)))
    assert {response.status_code for response in responses} <= {201, 409}
    ids = {response.json()["data"]["public_id"] for response in responses if response.status_code == 201}
    assert len(ids) == 1
    assert _count(identity_database, Observation) == 1 and _audits(identity_database, "OBSERVATION_CREATED") == 1


def test_listing_shows_only_own_pending_operations_and_acknowledge_hides_them(identity_database, runtime_settings) -> None:
    fixture, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        # C06 ADR-049 Rev2 adaptation: one unsettled token per (operation, target), so the three pending operations of this
        # listing are of three different operations on the same encounter (the listing filters by target only).
        a = _issue(client, headers, encounter)
        b = _issue(client, headers, encounter, operation="clinical.problem.create")
        c = _issue(client, headers, encounter, operation="clinical.medication.create")
        assert _obs(client, headers, encounter, a["key"], code_id).status_code == 201
        client.post(f"/api/v2/operations/{c['operation_id']}/cancel", headers=headers)
        listed = client.get(f"/api/v2/operations?target_public_id={encounter.public_id}").json()["items"]
        ack = client.post(f"/api/v2/operations/{a['operation_id']}/acknowledge", headers=headers)
        after = client.get(f"/api/v2/operations?target_public_id={encounter.public_id}").json()["items"]
    assert {item["operation_id"]: item["status"] for item in listed} == {a["operation_id"]: "COMPLETED", b["operation_id"]: "NOT_EXECUTED"}
    assert ack.status_code == 200
    assert [item["operation_id"] for item in after] == [b["operation_id"]]
    for item in listed:
        assert set(item) <= {"operation_id", "operation", "target_type", "target_public_id", "status", "created_at", "usable_until",
                             "result_resource_type", "result_public_id"}


def test_reads_of_the_status_write_nothing(identity_database, runtime_settings) -> None:
    _f, _e, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        with identity_database() as db:
            before = db.execute(text("SELECT status, consumed_at, cancelled_at, acknowledged_at FROM operation_tokens")).all()
            audits = db.scalar(select(func.count()).select_from(AuditEvent))
        for _ in range(3):
            _status(client, token["operation_id"])
            client.get(f"/api/v2/operations?target_public_id={encounter.public_id}")
        with identity_database() as db:
            after = db.execute(text("SELECT status, consumed_at, cancelled_at, acknowledged_at FROM operation_tokens")).all()
            assert db.scalar(select(func.count()).select_from(AuditEvent)) == audits
    assert before == after


# ---------------------------------------------------------------- the seven protected Doctor operations
def _seven(encounter, code_id, allergy_id, nurse_public):
    base = f"/api/v2/encounters/{encounter.public_id}"
    return {
        "clinical.observation.create": (Observation, f"{base}/observations", {**OBS, "clinical_code_public_id": str(code_id)}),
        "clinical.allergy.create": (Allergy, f"{base}/allergies", {"clinical_code_public_id": str(allergy_id), "assertion": "PRESENT", "clinical_status": "ACTIVE"}),
        "clinical.medication.create": (MedicationStatement, f"{base}/medications", {"clinical_code_public_id": str(code_id), "dosage_text": "1 cp", "status": "ACTIVE"}),
        "clinical.problem.create": (Problem, f"{base}/problems", {"clinical_code_public_id": str(code_id), "note": "sintetico", "status": "ACTIVE"}),
        "clinical.participant.assign": (EncounterParticipant, f"{base}/participants", {"staff_public_id": str(nurse_public), "task_scope": "VITAL_SIGNS"}),
        "report.create": (Report, f"{base}/reports", {"report_type": "VISIT_REPORT", "body": "Testo sintetico"}),
    }


@pytest.mark.parametrize("operation", ["clinical.observation.create", "clinical.allergy.create", "clinical.medication.create",
                                       "clinical.problem.create", "clinical.participant.assign", "report.create"])
def test_each_json_operation_replays_once_with_its_token(identity_database, runtime_settings, operation) -> None:
    fixture, _e, encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.seven.c052f@example.com")
    with identity_database() as db:
        nurse_public = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    model, path, body = _seven(encounter, code_id, allergy_id, nurse_public)[operation]
    before = _count(identity_database, model)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter, operation=operation)
        first = client.post(path, headers={**headers, "Idempotency-Key": token["key"]}, json=body)
        second = client.post(path, headers={**headers, "Idempotency-Key": token["key"]}, json=body)
        status = _status(client, token["operation_id"]).json()["data"]
    assert first.status_code == 201, first.text
    assert second.status_code == 201 and second.headers["idempotency-replayed"] == "true"
    assert second.json()["data"]["public_id"] == first.json()["data"]["public_id"] == status["result_public_id"]
    assert status["status"] == "COMPLETED"
    assert _count(identity_database, model) == before + 1


def test_document_upload_replays_with_its_token_without_storing_twice(identity_database, runtime_settings, tmp_path) -> None:
    _f, _e, encounter, _c, _a, app = _setup(identity_database, runtime_settings, tmp_path)
    fields = {"target_type": "Encounter", "target_public_id": str(encounter.public_id), "kind": "CLINICAL"}
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter, operation="document.upload")
        first = client.post("/api/v2/documents", headers={**headers, "Idempotency-Key": token["key"]}, data=fields, files={"file": ("esame.pdf", PDF, "application/pdf")})
        second = client.post("/api/v2/documents", headers={**headers, "Idempotency-Key": token["key"]}, data=fields, files={"file": ("esame.pdf", PDF, "application/pdf")})
    assert first.status_code == 201, first.text
    assert second.status_code == 201 and second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert _count(identity_database, Document) == 1 and _audits(identity_database, "DOCUMENT_UPLOADED") == 1


def test_a_record_corrected_later_still_replays_its_current_state_and_stays_completed(identity_database, runtime_settings) -> None:
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        created = _obs(client, headers, encounter, token["key"], code_id).json()["data"]
        invalidated = client.post(f"/api/v2/observations/{created['public_id']}/entered-in-error",
                                  headers={**headers, "If-Match": f'"observation:{created["public_id"]}:1"'}, json={"reason_code": "DATA_ENTRY_ERROR"})
        replay = _obs(client, headers, encounter, token["key"], code_id)
        status = _status(client, token["operation_id"]).json()["data"]
    assert invalidated.status_code == 200, invalidated.text
    assert replay.status_code == 201 and replay.json()["data"]["status"] == "ENTERED_IN_ERROR"  # current state, no new row
    assert status["status"] == "COMPLETED"
    assert _count(identity_database, Observation) == 1


def test_legacy_client_keys_keep_their_behaviour(identity_database, runtime_settings) -> None:
    """Booking and the Nurse keep client keys (C06): a key without the op_ prefix is unchanged (C05.1 contract)."""
    _f, _e, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        first = _obs(client, headers, encounter, "c052f-legacy-key-000001", code_id)
        second = _obs(client, headers, encounter, "c052f-legacy-key-000001", code_id)
    assert second.headers["idempotency-replayed"] == "true" and second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert _count(identity_database, OperationToken) == 0
