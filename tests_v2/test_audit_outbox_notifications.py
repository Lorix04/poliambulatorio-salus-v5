"""Phase 12 audit query, outbox worker and notification invariants."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.v2.audit.service import AuditQueryService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.notifications.models import Notification, OutboxEvent, PRODUCT_EVENT_TYPES
from app.v2.notifications.outbox import ProductOutbox
from app.v2.notifications.worker import OutboxWorker
from app.v2.notifications.service import NotificationService
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.patients.models import PatientAccountLink
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_reports_documents import change, setup_report
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book, services as appointment_services


def principal(factory, *, role="AUDITOR", permissions=frozenset({"audit.read", "audit.export"}), organization_id=None):
    user_id = create_user(factory, email=f"{role.lower()}.{uuid4()}@example.com", roles=(role,))
    with factory() as db:
        user = db.get(User, user_id)
        user_role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        from app.v2.authorization.service import Principal

        return Principal(
            user_id=user_id,
            user_public_id=user.public_id,
            session_id=None,
            active_user_role_id=user_role.id,
            active_role_code=role,
            permissions=permissions,
            organization_id=organization_id,
        )


def test_audit_query_is_bounded_filtered_deterministic_and_audited_once(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    actor = principal(identity_database, organization_id=fixture.organization_id)
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    service = AuditQueryService(FrozenClock(NOW), writer)
    with identity_database.begin() as db:
        for index in range(105):
            writer.append(
                db,
                event_code="LOGIN_FAILED" if index % 2 else "LOGIN_SUCCESS",
                outcome="FAILURE" if index % 2 else "SUCCESS",
                request_id=f"req-{index}",
                metadata={"failure_category": "BAD_CREDENTIALS"} if index % 2 else {},
                target_type="Patient", target_public_id=fixture.patient_public_id,
            )
    with identity_database() as db:
        rows, total = service.search(
            db, actor, event_code="LOGIN_FAILED", page=1, page_size=40, audit_request_id="query-1"
        )
    assert total == 52 and len(rows) == 40
    assert all(row["event_code"] == "LOGIN_FAILED" for row in rows)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "AUDIT_QUERY")) == 1


def test_audit_export_is_capped_at_1000_and_has_manifest(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    actor = principal(identity_database, organization_id=fixture.organization_id)
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    service = AuditQueryService(FrozenClock(NOW), writer)
    with identity_database.begin() as db:
        db.add_all(
            [
                AuditEvent(
                    occurred_at=NOW + timedelta(microseconds=index),
                    event_code="LOGIN_FAILED",
                    target_type="Patient", target_public_id=fixture.patient_public_id,
                    outcome="FAILURE",
                    metadata_json={},
                    schema_version=1,
                )
                for index in range(1005)
            ]
        )
    with identity_database() as db:
        result = service.export(db, actor, reason_code="SECURITY_REVIEW", audit_request_id="export-1")
    assert len(result["items"]) == result["manifest"]["row_count"] == 1000
    assert len(result["manifest"]["sha256"]) == 64
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "AUDIT_EXPORT_CREATED")) == 1


def test_sysadmin_security_scope_excludes_clinical_events(identity_database):
    actor = principal(
        identity_database,
        role="SYSADMIN",
        permissions=frozenset({"audit.read.security"}),
    )
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    service = AuditQueryService(FrozenClock(NOW), writer)
    with identity_database.begin() as db:
        writer.append(db, event_code="LOGIN_FAILED", outcome="FAILURE")
        writer.append(db, event_code="REPORT_READ", outcome="SUCCESS")
    with identity_database() as db:
        rows, total = service.search(db, actor, page_size=100)
    assert total == 1 and rows[0]["event_code"] == "LOGIN_FAILED"


def test_database_rejects_non_allowlisted_audit_metadata(identity_database):
    with identity_database.begin() as db, pytest.raises(IntegrityError):
        db.add(
            AuditEvent(
                occurred_at=NOW,
                event_code="LOGIN_FAILED",
                outcome="FAILURE",
                metadata_json={"clinical_body": "must never persist"},
                schema_version=1,
            )
        )
        db.flush()


def report_event_fixture(factory):
    fixture, doctor, service, report = setup_report(factory)
    patient_user_id = create_user(factory, email="patient.notifications@example.com")
    with factory.begin() as db:
        db.add(
            PatientAccountLink(
                patient_id=fixture.patient_id,
                user_id=patient_user_id,
                status="ACTIVE",
                created_at=NOW,
                created_by=doctor.user_id,
                activated_at=NOW,
            )
        )
    service.outbox = ProductOutbox(FrozenClock(NOW))
    report = change(factory, service, doctor, report, "finalize", request_id="finalize")
    return fixture, doctor, service, report, patient_user_id


def test_appointment_events_are_atomic_and_idempotency_replay_does_not_duplicate(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = appointment_services()
    from app.v2.appointments.service import AppointmentService

    outbox = ProductOutbox(FrozenClock(NOW))
    appointments = AppointmentService(
        FrozenClock(NOW),
        AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY),
        scheduling,
        outbox=outbox,
    )
    first = book(identity_database, fixture, service=appointments)
    replay = book(identity_database, fixture, service=appointments)
    assert replay.replayed is True and replay.appointment.id == first.appointment.id
    with identity_database() as db:
        events = list(db.scalars(select(OutboxEvent)))
        assert [(row.event_type, row.aggregate_version) for row in events] == [("APPOINTMENT_BOOKED", 1)]


def test_outbox_failure_rolls_back_report_state_and_event(identity_database):
    _fixture, doctor, service, report = setup_report(identity_database)

    class FailingOutbox:
        @staticmethod
        def report_event(*_args, **_kwargs):
            raise RuntimeError("simulated outbox persistence failure")

    service.outbox = FailingOutbox()
    with identity_database() as db, pytest.raises(RuntimeError):
        service.mutate(
            db,
            doctor,
            public_id=report.public_id,
            expected_version=report.version,
            action="finalize",
        )
    with identity_database() as db:
        persisted = db.get(type(report), report.id)
        assert persisted.status == "DRAFT" and persisted.version == 1
        assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 0


def test_report_commit_appends_exact_product_event_and_worker_is_idempotent(identity_database):
    _fixture, _doctor, _service, report, recipient = report_event_fixture(identity_database)
    with identity_database() as db:
        event = db.scalar(select(OutboxEvent))
        assert event.event_type == "REPORT_FINALIZED"
        assert event.aggregate_public_id == report.public_id
        assert set(PRODUCT_EVENT_TYPES) == {
            "APPOINTMENT_BOOKED", "APPOINTMENT_RESCHEDULED", "APPOINTMENT_CANCELLED",
            "APPOINTMENT_CLOSURE_REQUIRED", "REPORT_FINALIZED", "REPORT_AMENDED",
        }
    worker = OutboxWorker(identity_database, FrozenClock(NOW))
    with ThreadPoolExecutor(max_workers=2) as pool:
        claimed = list(pool.map(lambda _value: worker.run_once(), range(2)))
    assert sum(claimed) == 1
    with identity_database.begin() as db:
        event = db.scalar(select(OutboxEvent))
        event.status = "PENDING"
        event.available_at = NOW
    worker.run_once()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == 1
        notification = db.scalar(select(Notification))
        assert notification.recipient_user_id == recipient
        assert notification.message == "Un referto è disponibile."


def test_worker_crash_between_notification_insert_and_ack_retries_without_duplicate(identity_database):
    _fixture, _doctor, _service, _report, _recipient = report_event_fixture(identity_database)
    failures = [True]

    def crash_once(_event):
        if failures.pop():
            raise RuntimeError("simulated crash before acknowledgement")

    OutboxWorker(identity_database, FrozenClock(NOW), after_notifications=crash_once).run_once()
    with identity_database.begin() as db:
        event = db.scalar(select(OutboxEvent))
        assert event.status == "PENDING" and event.attempts == 1
        assert db.scalar(select(func.count()).select_from(Notification)) == 0
        event.available_at = NOW
    OutboxWorker(identity_database, FrozenClock(NOW)).run_once()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == 1
        assert db.scalar(select(OutboxEvent.status)) == "PROCESSED"


def test_notification_service_masks_other_users_and_marks_own_read(identity_database):
    own = principal(identity_database, role="PATIENT", permissions=frozenset({"notification.read"}))
    other = principal(identity_database, role="PATIENT", permissions=frozenset({"notification.read"}))
    with identity_database.begin() as db:
        row = Notification(
            recipient_user_id=own.user_id,
            source_event_public_id=uuid4(),
            notification_type="REPORT_FINALIZED",
            title="Nuovo referto",
            message="Un referto è disponibile.",
            resource_type="Report",
            resource_public_id=uuid4(),
            state="UNREAD",
            version=1,
            created_at=NOW,
        )
        db.add(row)
        db.flush()
        public_id = row.public_id
    service = NotificationService(FrozenClock(NOW))
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        service.mark_read(db, other, public_id=public_id, expected_version=1)
    with identity_database() as db:
        marked = service.mark_read(db, own, public_id=public_id, expected_version=1)
        assert marked.state == "READ" and marked.version == 2
    with identity_database() as db:
        repeated = service.mark_read(db, own, public_id=public_id, expected_version=1)
        assert repeated.state == "READ" and repeated.version == 2


def test_poison_event_retries_then_dead_letters_without_blocking_other_aggregate(identity_database):
    fixture, _doctor, _service, _report, _recipient = report_event_fixture(identity_database)
    with identity_database.begin() as db:
        poison = OutboxEvent(
            organization_id=fixture.organization_id,
            event_type="REPORT_FINALIZED",
            aggregate_type="Report",
            aggregate_public_id=uuid4(),
            aggregate_version=1,
            recipient_scope="PATIENT",
            payload_json={"schema_version": 1},
            status="PENDING",
            attempts=0,
            available_at=NOW,
            occurred_at=NOW,
            created_at=NOW - timedelta(seconds=1),
            updated_at=NOW,
        )
        db.add(poison)
    worker = OutboxWorker(identity_database, FrozenClock(NOW))
    for _ in range(10):
        worker.run_once(batch_size=10)
        with identity_database.begin() as db:
            row = db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_public_id == poison.aggregate_public_id))
            if row.status == "PENDING":
                row.available_at = NOW
    with identity_database() as db:
        row = db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_public_id == poison.aggregate_public_id))
        assert row.status == "DEAD_LETTER" and row.attempts == 10
        assert db.scalar(select(func.count()).select_from(Notification)) == 1


def test_worker_preserves_aggregate_version_order(identity_database):
    fixture, _doctor, _service, report, _recipient = report_event_fixture(identity_database)
    with identity_database.begin() as db:
        db.add(
            OutboxEvent(
                organization_id=fixture.organization_id,
                event_type="REPORT_AMENDED",
                aggregate_type="Report",
                aggregate_public_id=report.public_id,
                aggregate_version=report.version + 1,
                recipient_scope="PATIENT",
                payload_json={"schema_version": 1},
                status="PENDING",
                attempts=0,
                available_at=NOW,
                occurred_at=NOW + timedelta(seconds=1),
                created_at=NOW + timedelta(seconds=1),
                updated_at=NOW,
            )
        )
    worker = OutboxWorker(identity_database, FrozenClock(NOW + timedelta(seconds=2)))
    assert worker.run_once(batch_size=25) == 1
    with identity_database() as db:
        states = list(db.execute(select(OutboxEvent.aggregate_version, OutboxEvent.status).order_by(OutboxEvent.aggregate_version)))
        assert states == [(report.version, "PROCESSED"), (report.version + 1, "PENDING")]
    assert worker.run_once(batch_size=25) == 1
    with identity_database() as db:
        assert set(db.scalars(select(OutboxEvent.status))) == {"PROCESSED"}
        assert db.scalar(select(func.count()).select_from(Notification)) == 2


def test_runtime_has_limited_audit_read_and_append_only_tables(runtime_settings):
    engine = create_v2_engine(runtime_settings)
    factory = create_session_factory(engine)
    try:
        with factory() as db:
            assert db.scalar(text("SELECT has_column_privilege(current_user,'audit_events','event_code','SELECT')")) is True
            assert db.scalar(text("SELECT has_column_privilege(current_user,'audit_events','source_ip_hash','SELECT')")) is False
            assert db.scalar(text("SELECT has_table_privilege(current_user,'audit_events','UPDATE')")) is False
            assert db.scalar(text("SELECT has_table_privilege(current_user,'outbox_events','DELETE')")) is False
            assert db.scalar(text("SELECT has_table_privilege(current_user,'notifications','TRUNCATE')")) is False
    finally:
        engine.dispose()


def test_runtime_worker_can_claim_and_deliver_with_effective_privileges(
    identity_database, runtime_settings
):
    _fixture, _doctor, _service, _report, recipient = report_event_fixture(identity_database)
    engine = create_v2_engine(runtime_settings)
    runtime_factory = create_session_factory(engine)
    try:
        assert OutboxWorker(runtime_factory, FrozenClock(NOW)).run_once() == 1
    finally:
        engine.dispose()
    with identity_database() as db:
        notification = db.scalar(select(Notification))
        assert notification is not None and notification.recipient_user_id == recipient
        assert db.scalar(select(OutboxEvent.status)) == "PROCESSED"


def test_audit_and_notification_api_authorization(identity_database, runtime_settings):
    create_user(identity_database, email="auditor.api@example.com", roles=("AUDITOR",))
    grant_portal_link(identity_database, create_user(identity_database, email="patient.api.notifications@example.com", roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        auditor = login(client, email="auditor.api@example.com")
        assert auditor.status_code == 200
        result = client.get("/api/v2/audit-events?page_size=10")
        assert result.status_code == 200
        # An unscoped legacy Auditor cannot bypass tenant ownership.
        assert result.json()["total"] == 0
        csrf = auditor.json()["data"]["csrf_token"]
        exported = client.post(
            "/api/v2/audit-exports",
            headers={**ORIGIN, "X-CSRF-Token": csrf},
            json={"reason_code": "SECURITY_REVIEW"},
        )
        assert exported.status_code == 200
        client.post("/api/v2/auth/logout", headers={**ORIGIN, "X-CSRF-Token": csrf})
        patient = login(client, email="patient.api.notifications@example.com")
        assert patient.status_code == 200
        assert client.get("/api/v2/audit-events").status_code == 403
        assert client.get("/api/v2/notifications").status_code == 200

def test_notifications_search_and_read_all_cover_the_entire_scoped_inbox(identity_database, runtime_settings):
    own_email = "inbox.phase72@example.com"
    owner = create_user(identity_database, email=own_email, roles=("PATIENT",))
    grant_portal_link(identity_database, owner)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    other = create_user(identity_database, email="other.phase72@example.com", roles=("PATIENT",))
    grant_portal_link(identity_database, other)  # C04.1 F34: PATIENT needs an ACTIVE portal link

    def add_notification(db, recipient, index, state="UNREAD"):
        db.add(Notification(
            recipient_user_id=recipient, source_event_public_id=uuid4(),
            notification_type="REPORT_FINALIZED", title=f"Audit notifica {index:03}",
            message="Messaggio sintetico", resource_type="Report", resource_public_id=uuid4(),
            state=state, version=1, created_at=NOW + timedelta(seconds=index),
            read_at=NOW if state == "READ" else None,
        ))

    with identity_database.begin() as db:
        for index in range(1, 116):
            add_notification(db, owner, index, "READ" if index % 5 == 0 else "UNREAD")
        add_notification(db, other, 1)
    with TestClient(identity_app(runtime_settings)) as client:
        signed_in = login(client, email=own_email, account_context="PATIENT")
        assert signed_in.status_code == 200
        headers = {**ORIGIN, "X-CSRF-Token": signed_in.json()["data"]["csrf_token"]}
        result = client.get("/api/v2/notifications", params={"q": "notifica 001", "state": "UNREAD"})
        assert result.status_code == 200
        items = result.json()
        assert items["total"] == 1
        assert items["items"][0]["title"] == "Audit notifica 001"
        result = client.get("/api/v2/notifications", params={"sort": "asc", "page_size": 1})
        assert result.json()["items"][0]["title"] == "Audit notifica 001"
        assert client.post("/api/v2/notifications/read-all", headers=ORIGIN).status_code == 403
        marked = client.post("/api/v2/notifications/read-all", headers=headers)
        assert marked.status_code == 200
        assert marked.json()["data"]["updated"] == 92
        assert client.post("/api/v2/notifications/read-all", headers=headers).json()["data"]["updated"] == 0
        with identity_database.begin() as db:
            add_notification(db, owner, 116)
        unread = client.get("/api/v2/notifications?state=UNREAD").json()
        assert unread["total"] == 1 and unread["items"][0]["title"] == "Audit notifica 116"
    with identity_database() as db:
        assert db.scalar(select(Notification.state).where(Notification.recipient_user_id == other)) == "UNREAD"
        versions = db.scalars(select(Notification.version).where(
            Notification.recipient_user_id == owner, Notification.state == "READ")).all()
        assert versions.count(2) == 92 and versions.count(1) == 23
