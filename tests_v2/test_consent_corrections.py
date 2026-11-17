"""Consent correction with the production-shaped role and real PostgreSQL transactions."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from time import monotonic, sleep
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError

from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Organization, Patient
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from tests_v2.identity_support import NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_privacy_core import published_notice, scoped_principal


@pytest.fixture
def scenario(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    manager = scoped_principal(identity_database, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
    notice = published_notice(identity_database, fixture, manager)
    app = identity_app(runtime_settings)
    yield (
        app, fixture, f"/api/v2/patients/{fixture.patient_public_id}/consents",
        {"notice_public_id": str(notice.public_id), "purpose_code": "QA_CONSENT",
         "decision": "GRANTED", "collection_channel": "IN_PERSON"},
    )
    app.state.engine.dispose()


def reception_headers(client):
    response = login(client, "reception.scheduling@example.com")
    assert response.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def consent_snapshot(factory, patient_id):
    with factory() as db:
        return [
            tuple(getattr(row, column.key) for column in ConsentRecord.__table__.columns)
            for row in db.scalars(
                select(ConsentRecord).where(ConsentRecord.patient_id == patient_id).order_by(ConsentRecord.id)
            )
        ]


def assert_audit(factory, fixture, expected):
    with factory() as db:
        entries = db.scalars(select(AuditEvent).where(
            AuditEvent.event_code == "CONSENT_RECORDED",
            AuditEvent.target_public_id == fixture.patient_public_id,
        )).all()
    assert len(entries) == len(expected)
    assert {entry.request_id: entry.metadata_json for entry in entries} == expected
    assert all(
        entry.actor_user_id == fixture.principal.user_id
        and entry.actor_session_id is not None
        and entry.active_role_code == "RECEPTION"
        and entry.target_type == "Patient"
        and entry.outcome == "SUCCESS"
        for entry in entries
    )


def grant(client, path, headers, payload):
    response = client.post(path, headers={**headers, "X-Request-ID": "qa-consent-original"}, json=payload)
    assert response.status_code == 201
    return response.json()["data"]["public_id"]


def corrected_payload(payload, original):
    return {**payload, "correction_of": original, "decision": "WITHDRAWN", "reason_code": "DATA_ENTRY_ERROR"}


def test_reception_corrects_once_with_runtime_role(scenario, identity_database):
    app, fixture, path, payload = scenario
    original_audit = {"qa-consent-original": {}}
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = reception_headers(client)
        original = grant(client, path, headers, payload)
        before = consent_snapshot(identity_database, fixture.patient_id)
        correction = corrected_payload(payload, original)
        first = client.post(path, headers={**headers, "X-Request-ID": "qa-consent-correction"}, json=correction)
        if first.status_code != 201:
            assert consent_snapshot(identity_database, fixture.patient_id) == before
            assert_audit(identity_database, fixture, original_audit)
            print(f"Correction HTTP {first.status_code}; original unchanged; no correction row or success audit")
        assert first.status_code == 201
        assert first.json()["data"]["status"] == "CORRECTED"
        assert first.json()["data"]["decision"] == "WITHDRAWN"
        replay = client.post(path, headers={**headers, "X-Request-ID": "qa-consent-replay"}, json=correction)
        assert replay.status_code == 409
        assert replay.json()["code"] == "RESOURCE_CONFLICT"

    assert consent_snapshot(identity_database, fixture.patient_id)[:1] == before
    with identity_database() as db:
        rows = list(db.scalars(select(ConsentRecord).where(
            ConsentRecord.patient_id == fixture.patient_id,
        ).order_by(ConsentRecord.id)))
        assert len(rows) == 2
        assert rows[1].supersedes_id == rows[0].id
        assert rows[1].public_id == UUID(first.json()["data"]["public_id"])
        assert rows[1].privacy_notice_version_id == rows[0].privacy_notice_version_id
    assert_audit(identity_database, fixture, {
        **original_audit, "qa-consent-correction": {"reason_code": "DATA_ENTRY_ERROR"},
    })


def test_reception_correction_masks_foreign_and_missing_records(scenario, identity_database):
    app, fixture, path, payload = scenario
    with identity_database.begin() as db:
        org = Organization(code="CONSENT-OTHER", name="Other QA", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(org)
        db.flush()
        patient = Patient(organization_id=org.id, first_name="QA", last_name="Other", date_of_birth=NOW.date(),
                          status="ACTIVE", created_at=NOW, updated_at=NOW)
        notice = PrivacyNoticeVersion(organization_id=org.id, version_code="QA-OTHER", title="Notice QA",
                                      body="Synthetic notice", status="PUBLISHED", created_by=fixture.principal.user_id,
                                      created_at=NOW, published_at=NOW)
        db.add_all([patient, notice])
        db.flush()
        foreign = ConsentRecord(patient_id=patient.id, privacy_notice_version_id=notice.id,
                                actor_user_id=fixture.principal.user_id, status="GRANTED", decision="GRANTED",
                                purpose_code=payload["purpose_code"], collection_channel="IN_PERSON", recorded_at=NOW)
        db.add(foreign)
        db.flush()
        foreign_patient, foreign_record = patient.public_id, foreign.public_id
        foreign_patient_id = patient.id

    foreign_snapshot = consent_snapshot(identity_database, foreign_patient_id)
    with TestClient(app, raise_server_exceptions=False) as client:
        headers = reception_headers(client)
        missing = client.post(path, headers=headers, json=corrected_payload(payload, str(uuid4())))
        masked = client.post(path, headers=headers, json=corrected_payload(payload, str(foreign_record)))
        foreign_target = client.post(f"/api/v2/patients/{foreign_patient}/consents", headers=headers,
                                     json=corrected_payload(payload, str(foreign_record)))
    assert consent_snapshot(identity_database, fixture.patient_id) == []
    assert consent_snapshot(identity_database, foreign_patient_id) == foreign_snapshot
    assert_audit(identity_database, fixture, {})
    assert foreign_target.status_code == 404
    assert missing.status_code == masked.status_code == 409
    assert missing.json() == masked.json()
    assert missing.json()["code"] == "INVALID_STATE_TRANSITION"


@pytest.mark.parametrize(("first", "second"), [
    ("correct", "correct"), ("correct", "grant"), ("grant", "correct"),
    ("correct", "withdraw"), ("withdraw", "correct"),
])
def test_consent_writers_queue_on_the_same_patient_lock(scenario, identity_database, first, second):
    app, fixture, path, payload = scenario
    engine = app.state.engine
    first_locked, second_waiting, release = Event(), Event(), Event()
    pids = []
    flush_transactions = []

    def track_start(conn, cursor, statement, parameters, context, executemany):
        sql = statement.lower()
        pid = cursor.connection.info.backend_pid
        if "from patients_v2" in sql and "for update" in sql:
            pids.append(pid)
            conn.info["consent_test_lock_tx"] = conn.get_transaction()
            if len(pids) == 2:
                second_waiting.set()
        elif sql.startswith("insert into consent_records"):
            flush_transactions.append((pid, conn.info.get("consent_test_lock_tx") is conn.get_transaction()))

    def hold_first(conn, cursor, statement, parameters, context, executemany):
        pid = cursor.connection.info.backend_pid
        if pids and pid == pids[0] and "from patients_v2" in statement.lower() and "FOR UPDATE" in statement:
            first_locked.set()
            assert release.wait(10), "First transaction did not receive release signal"

    with TestClient(app, raise_server_exceptions=False) as left, TestClient(app, raise_server_exceptions=False) as right:
        left_headers, right_headers = reception_headers(left), reception_headers(right)
        original = grant(left, path, left_headers, payload)
        before = consent_snapshot(identity_database, fixture.patient_id)
        commands = {
            "correct": corrected_payload(payload, original),
            "grant": payload,
            "withdraw": {**payload, "decision": "WITHDRAWN", "reason_code": "PATIENT_REQUEST"},
        }
        event.listen(engine, "before_cursor_execute", track_start)
        event.listen(engine, "after_cursor_execute", hold_first)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                left_request = pool.submit(left.post, path, headers={**left_headers, "X-Request-ID": "qa-consent-first"},
                                           json=commands[first])
                try:
                    assert first_locked.wait(10)
                    right_request = pool.submit(right.post, path, headers={**right_headers, "X-Request-ID": "qa-consent-second"},
                                                json=commands[second])
                    assert second_waiting.wait(10)
                    assert pids[0] != pids[1]
                    with identity_database() as observer:
                        deadline = monotonic() + 5
                        while monotonic() < deadline:
                            blockers = observer.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": pids[1]})
                            if pids[0] in blockers:
                                break
                            sleep(0.02)
                        else:
                            pytest.fail("PostgreSQL did not report the first writer as the blocker")
                finally:
                    release.set()
                responses = [left_request.result(timeout=10), right_request.result(timeout=10)]
        finally:
            event.remove(engine, "before_cursor_execute", track_start)
            event.remove(engine, "after_cursor_execute", hold_first)

    statuses = [response.status_code for response in responses]
    print(f"{first}/{second}: pg_blocking_pids confirmed, SQL flush transactions={flush_transactions}, HTTP={statuses}")
    assert consent_snapshot(identity_database, fixture.patient_id)[:1] == before
    expected_audit = {"qa-consent-original": {}}
    for command, status, request_id in zip((first, second), statuses, ("qa-consent-first", "qa-consent-second")):
        if status == 201:
            reason = commands[command].get("reason_code")
            expected_audit[request_id] = {"reason_code": reason} if reason else {}
    assert_audit(identity_database, fixture, expected_audit)
    duplicate = first == second == "correct"
    assert statuses == ([201, 409] if duplicate else [201, 201])
    if duplicate:
        assert responses[1].json()["code"] == "RESOURCE_CONFLICT"
    assert len(flush_transactions) == 2 and all(same_tx for _, same_tx in flush_transactions)
    with identity_database() as db:
        rows = list(db.scalars(select(ConsentRecord).where(
            ConsentRecord.patient_id == fixture.patient_id,
        ).order_by(ConsentRecord.id)))
    assert len(rows) == (2 if duplicate else 3)
    corrections = [row for row in rows if row.status == "CORRECTED"]
    assert len(corrections) == 1 and corrections[0].supersedes_id == rows[0].id
    assert corrections[0].decision == "WITHDRAWN"
    if not duplicate:
        ordinary = next(command for command in (first, second) if command != "correct")
        assert [row.decision for row in rows[1:] if row.status != "CORRECTED"] == [commands[ordinary]["decision"]]


def test_runtime_consent_privileges_and_owner_append_only_trigger(scenario, identity_database):
    app, fixture, path, payload = scenario
    engine = app.state.engine
    with TestClient(app) as client:
        original = grant(client, path, reception_headers(client), payload)
    before = consent_snapshot(identity_database, fixture.patient_id)
    with engine.connect() as db:
        role, isolation, select_ok, insert_ok, update_cols, delete_ok, truncate_ok = db.execute(text("""
            SELECT current_user, current_setting('transaction_isolation'),
                   has_table_privilege('consent_records', 'SELECT'),
                   has_table_privilege('consent_records', 'INSERT'),
                   has_any_column_privilege('consent_records', 'UPDATE'),
                   has_table_privilege('consent_records', 'DELETE'),
                   has_table_privilege('consent_records', 'TRUNCATE')
        """)).one()
    assert (role, isolation) == ("salus_app", "read committed")
    assert (select_ok, insert_ok, update_cols, delete_ok, truncate_ok) == (True, True, False, False, False)
    updates = "UPDATE consent_records SET decision = 'WITHDRAWN' WHERE public_id = :id"
    deletes = "DELETE FROM consent_records WHERE public_id = :id"
    for sql in (updates, deletes):
        with pytest.raises(DBAPIError) as denied, engine.begin() as db:
            db.execute(text(sql), {"id": UUID(original)})
        assert denied.value.orig.sqlstate == "42501"
        with pytest.raises(DBAPIError) as guarded, identity_database.begin() as db:
            db.execute(text(sql), {"id": UUID(original)})
        assert guarded.value.orig.sqlstate == "23514"
    assert consent_snapshot(identity_database, fixture.patient_id) == before
    print("salus_app read committed; SELECT/INSERT yes; UPDATE columns/DELETE/TRUNCATE no; "
          "UPDATE/DELETE SQLSTATE 42501 (runtime), 23514 (owner trigger)")
