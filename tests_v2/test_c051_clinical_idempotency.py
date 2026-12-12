"""C05.1 FE-50 / EXT-C05-01: idempotent Doctor clinical creates on real PostgreSQL.

The booking idempotency table (idempotency_records, unique (user, endpoint, key)) and its advisory lock are reused,
extended by migration 0025 with organization_id and a generic (result_resource_type, result_public_id) reference.
Contract (api-contracts.md, C05.1):
- an optional Idempotency-Key header (16-128 chars [A-Za-z0-9_-]) on the clinical create commands; without it the
  command behaves as before (no deduplication, compatibility);
- the same key with the same fingerprint (operation + organization + user + path + canonical body) replays the result
  of the first command (same status, Idempotency-Replayed: true, the live resource), never a second row/audit event;
- the same key with a different payload: 409 IDEMPOTENCY_CONFLICT, nothing written;
- a replay is re-authorized: a caller who can no longer see the resource gets the same masked 404 as an unknown id;
- the idempotency record is written in the same transaction as the clinical row (rollback removes both);
- the record holds no clinical content (key, fingerprint hash, resource type and public id only).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.appointments.models import IdempotencyRecord
from app.v2.clinical.models import Allergy, CareRelationship, MedicationStatement, Observation, Problem
from app.v2.documents.models import Document
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from app.v2.reports.models import Report
from app.v2.shared.idempotency import IdempotencyRequest
from tests_v2.l2_support import second_doctor
from tests_v2.test_clinical_record import start_context
from tests_v2.test_patient_portal import ORIGIN, _app, _login
from tests_v2.test_reports_documents import PDF

KEY = "c051-key-0000000000000001"
OBS = {"value_type": "QUANTITY", "value_numeric": "72", "unit_code": "/min", "status": "FINAL"}


def _setup(factory, runtime_settings):
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(factory)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    return fixture, doctor, encounter, code_id, allergy_id, app


def _doctor(client):
    context = _login(client, "doctor.encounter@example.com")
    return {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}


def _count(factory, model, **filters):
    with factory() as db:
        statement = select(func.count()).select_from(model)
        for name, value in filters.items():
            statement = statement.where(getattr(model, name) == value)
        return db.scalar(statement)


def _audits(factory, code):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def _obs_path(encounter):
    return f"/api/v2/encounters/{encounter.public_id}/observations"


def test_observation_replay_returns_the_first_result_once(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        first = client.post(_obs_path(encounter), headers=headers, json=body)
        second = client.post(_obs_path(encounter), headers=headers, json=body)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert "idempotency-replayed" not in first.headers
    assert second.headers["idempotency-replayed"] == "true"
    assert second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert second.headers["etag"] == first.headers["etag"]
    assert _count(identity_database, Observation) == 1
    assert _audits(identity_database, "OBSERVATION_CREATED") == 1


def test_same_key_with_a_different_payload_is_a_conflict(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        assert client.post(_obs_path(encounter), headers=headers, json=body).status_code == 201
        conflict = client.post(_obs_path(encounter), headers=headers, json={**body, "value_numeric": "73"})
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert "72" not in conflict.text and "73" not in conflict.text
    assert _count(identity_database, Observation) == 1


def test_response_lost_after_commit_is_recovered_by_replay(identity_database, runtime_settings, monkeypatch) -> None:
    """EXT-C05-01: the DTO is built after the commit, so a 500 can follow a committed write. The replay proves it."""
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    service = app.state.clinical_record_service
    original = service.observation_dict
    calls = {"n": 0}

    def flaky(row, db):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("simulated failure after commit")
        return original(row, db)

    monkeypatch.setattr(service, "observation_dict", flaky)
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        lost = client.post(_obs_path(encounter), headers=headers, json=body)
        assert lost.status_code == 500
        assert _count(identity_database, Observation) == 1  # the write is committed although the client saw a 500
        replay = client.post(_obs_path(encounter), headers=headers, json=body)
    assert replay.status_code == 201, replay.text
    assert replay.headers["idempotency-replayed"] == "true"
    assert _count(identity_database, Observation) == 1
    assert _audits(identity_database, "OBSERVATION_CREATED") == 1


def test_rollback_leaves_neither_row_nor_record(identity_database, runtime_settings, monkeypatch) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    service = app.state.clinical_record_service
    original = service._audit

    def failing(db, principal, code, *args, **kwargs):
        if code == "OBSERVATION_CREATED":
            raise RuntimeError("simulated failure before commit")
        return original(db, principal, code, *args, **kwargs)

    monkeypatch.setattr(service, "_audit", failing)
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        assert client.post(_obs_path(encounter), headers=headers, json=body).status_code == 500
        assert _count(identity_database, Observation) == 0
        assert _count(identity_database, IdempotencyRecord, idempotency_key=KEY) == 0
        monkeypatch.setattr(service, "_audit", original)
        retry = client.post(_obs_path(encounter), headers=headers, json=body)
    assert retry.status_code == 201
    assert "idempotency-replayed" not in retry.headers
    assert _count(identity_database, Observation) == 1


def test_replay_is_reauthorized_after_the_relationship_is_revoked(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        first = client.post(_obs_path(encounter), headers=headers, json=body)
        assert first.status_code == 201
        with identity_database.begin() as db:
            db.execute(update(CareRelationship).where(CareRelationship.encounter_id == encounter.id).values(status="REVOKED"))
        replay = client.post(_obs_path(encounter), headers=headers, json=body)
    assert replay.status_code == 404
    assert first.json()["data"]["public_id"] not in replay.text
    assert _count(identity_database, Observation) == 1


def test_a_key_never_returns_another_users_result(identity_database, runtime_settings) -> None:
    fixture, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    second_doctor(identity_database, fixture, email="doctor.other.c051@example.com", code="C051B", location_id=fixture.location_id)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        first = client.post(_obs_path(encounter), headers={**_doctor(client), "Idempotency-Key": KEY}, json=body)
        assert first.status_code == 201
    with TestClient(app) as other:
        context = _login(other, "doctor.other.c051@example.com")
        response = other.post(_obs_path(encounter), headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "Idempotency-Key": KEY}, json=body)
    assert response.status_code == 404
    assert first.json()["data"]["public_id"] not in response.text
    assert _count(identity_database, Observation) == 1


def test_expired_session_cannot_replay(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        assert client.post(_obs_path(encounter), headers=headers, json=body).status_code == 201
        assert client.post("/api/v2/auth/logout", headers=headers).status_code in {200, 204}
        replay = client.post(_obs_path(encounter), headers=headers, json=body)
    assert replay.status_code in {401, 403}
    assert "public_id" not in replay.text
    assert _count(identity_database, Observation) == 1


def test_record_holds_no_clinical_content(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id), "value_numeric": "987654"}
    with TestClient(app) as client:
        created = client.post(_obs_path(encounter), headers={**_doctor(client), "Idempotency-Key": KEY}, json=body)
    with identity_database() as db:
        record = db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.idempotency_key == KEY))
    assert record.status == "COMPLETED" and record.result_resource_type == "Observation"
    assert str(record.result_public_id) == created.json()["data"]["public_id"]
    assert record.result_appointment_id is None and record.organization_id is not None
    assert len(record.request_fingerprint) == 32 and b"987654" not in record.request_fingerprint
    assert record.expires_at > record.created_at


def test_without_a_key_the_command_is_unchanged(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    body = {**OBS, "clinical_code_public_id": str(code_id)}
    with TestClient(app) as client:
        headers = _doctor(client)
        assert client.post(_obs_path(encounter), headers=headers, json=body).status_code == 201
        assert client.post(_obs_path(encounter), headers=headers, json=body).status_code == 201
    assert _count(identity_database, Observation) == 2
    with identity_database() as db:  # the fixture's booking keeps its own booking record; no clinical record is written
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord).where(IdempotencyRecord.result_resource_type.is_not(None))) == 0


@pytest.mark.parametrize("key", ["short", "x" * 129, "has space 0000000000", "slash/0000000000000000"])
def test_malformed_key_is_a_validation_error(identity_database, runtime_settings, key) -> None:
    _f, _d, encounter, code_id, _a, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        response = client.post(_obs_path(encounter), headers={**_doctor(client), "Idempotency-Key": key},
                               json={**OBS, "clinical_code_public_id": str(code_id)})
    assert response.status_code == 422
    assert _count(identity_database, Observation) == 0


def _assertion_bodies(code_id, allergy_id):
    return {
        "allergies": (Allergy, {"clinical_code_public_id": str(allergy_id), "assertion": "PRESENT", "clinical_status": "ACTIVE"}),
        # the service does not check the code category (D04 F2), so the synthetic OBSERVATION code is enough here
        "medications": (MedicationStatement, {"clinical_code_public_id": str(code_id), "dosage_text": "1 cp", "status": "ACTIVE"}),
        "problems": (Problem, {"clinical_code_public_id": str(code_id), "note": "sintetico", "status": "ACTIVE"}),
    }


@pytest.mark.parametrize("kind", ["allergies", "medications", "problems"])
def test_assertion_creates_replay_once(identity_database, runtime_settings, kind) -> None:
    _f, _d, encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings)
    model, body = _assertion_bodies(code_id, allergy_id)[kind]
    path = f"/api/v2/encounters/{encounter.public_id}/{kind}"
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        first = client.post(path, headers=headers, json=body)
        second = client.post(path, headers=headers, json=body)
    assert first.status_code == 201, first.text
    assert second.status_code == 201 and second.headers["idempotency-replayed"] == "true"
    assert second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert _count(identity_database, model) == 1
    assert _audits(identity_database, "CLINICAL_ASSERTION_CREATED") == 1


def test_one_key_is_scoped_to_one_operation(identity_database, runtime_settings) -> None:
    _f, _d, encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings)
    _model, problem = _assertion_bodies(code_id, allergy_id)["problems"]
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        assert client.post(_obs_path(encounter), headers=headers, json={**OBS, "clinical_code_public_id": str(code_id)}).status_code == 201
        other = client.post(f"/api/v2/encounters/{encounter.public_id}/problems", headers=headers, json=problem)
    assert other.status_code == 201 and "idempotency-replayed" not in other.headers
    assert _count(identity_database, Problem) == 1 and _count(identity_database, Observation) == 1


def test_report_create_replays_once(identity_database, runtime_settings) -> None:
    _f, _d, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    path = f"/api/v2/encounters/{encounter.public_id}/reports"
    body = {"report_type": "VISIT_REPORT", "body": "Testo sintetico"}
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        first = client.post(path, headers=headers, json=body)
        second = client.post(path, headers=headers, json=body)
    assert first.status_code == 201, first.text
    assert second.status_code == 201 and second.headers["idempotency-replayed"] == "true"
    assert second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert _count(identity_database, Report) == 1
    assert _audits(identity_database, "REPORT_DRAFT_CREATED") == 1


def test_document_upload_replays_without_storing_twice(identity_database, runtime_settings) -> None:
    _f, _d, encounter, _c, _a, app = _setup(identity_database, runtime_settings)
    fields = {"target_type": "Encounter", "target_public_id": str(encounter.public_id), "kind": "CLINICAL"}
    stored = []
    storage = app.state.document_service.storage
    original = storage.store

    def counting(*args, **kwargs):
        stored.append(1)
        return original(*args, **kwargs)

    storage.store = counting
    with TestClient(app) as client:
        headers = {**_doctor(client), "Idempotency-Key": KEY}
        first = client.post("/api/v2/documents", headers=headers, data=fields, files={"file": ("esame.pdf", PDF, "application/pdf")})
        second = client.post("/api/v2/documents", headers=headers, data=fields, files={"file": ("esame.pdf", PDF, "application/pdf")})
        changed = client.post("/api/v2/documents", headers=headers, data=fields, files={"file": ("esame.pdf", PDF + b"\n", "application/pdf")})
    assert first.status_code == 201, first.text
    assert second.status_code == 201 and second.headers["idempotency-replayed"] == "true"
    assert second.json()["data"]["public_id"] == first.json()["data"]["public_id"]
    assert changed.status_code == 409 and changed.json()["code"] == "IDEMPOTENCY_CONFLICT"
    assert len(stored) == 1
    assert _count(identity_database, Document) == 1
    assert _audits(identity_database, "DOCUMENT_UPLOADED") == 1


def test_concurrent_requests_with_one_key_write_once(identity_database) -> None:
    fixture, doctor, _encounters, clinical, encounter, code_id, _a = start_context(identity_database)

    def call(_):
        idem = IdempotencyRequest(key=KEY, fingerprint=b"f" * 32, operation="clinical.observation.create")
        with identity_database() as db:
            row = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                              value_type="QUANTITY", value_numeric=Decimal("72"), status="FINAL", idempotency=idem)
        return row.public_id, idem.replayed

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(call, range(6)))
    assert len({public_id for public_id, _ in results}) == 1
    assert sorted(replayed for _, replayed in results) == [False] + [True] * 5
    assert _count(identity_database, Observation) == 1
    assert _audits(identity_database, "OBSERVATION_CREATED") == 1


def test_owner_purge_removes_only_expired_records(identity_database) -> None:
    """TTL policy: records expire after 24 h and are purged by an owner-run maintenance call (runtime has no DELETE)."""
    from datetime import timedelta
    from app.v2.shared.idempotency import RETENTION, purge_expired_idempotency_records
    fixture, doctor, _encounters, clinical, encounter, code_id, _a = start_context(identity_database)
    idem = IdempotencyRequest(key=KEY, fingerprint=b"f" * 32, operation="clinical.observation.create")
    with identity_database() as db:
        clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                    value_type="QUANTITY", value_numeric=Decimal("72"), status="FINAL", idempotency=idem)
    now = clinical.clock.now()
    with identity_database.begin() as db:
        assert purge_expired_idempotency_records(db, now=now) == 0
    with identity_database.begin() as db:
        assert purge_expired_idempotency_records(db, now=now + RETENTION + timedelta(seconds=1)) == 1
    assert RETENTION == timedelta(hours=24)
    assert _count(identity_database, Observation) == 1
