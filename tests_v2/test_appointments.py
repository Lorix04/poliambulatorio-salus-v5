"""Phase 6 booking, idempotency, occupancy and concurrency tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, timedelta
from hashlib import sha256
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError

from app.v2.appointments.models import (
    Appointment,
    AppointmentHistory,
    IdempotencyRecord,
    ResourceOccupancy,
)
from app.v2.appointments.service import AppointmentService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import (
    IdempotencyConflictError,
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
    SlotAlreadyBookedError,
)
from app.v2.identity.models import AuditEvent
from app.v2.main import create_app
from app.v2.organization.models import HealthcareService, Organization, Patient, ProfessionalCredential
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.scheduling.models import ScheduleBlock
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.identity_support import complete_mfa_for_tests


def services(clock=None):
    active_clock = clock or FrozenClock(NOW)
    audit = AuditWriter(active_clock, audit_ip_hmac_key=AUDIT_HMAC_KEY)
    scheduling = SchedulingService(active_clock, audit)
    return scheduling, AppointmentService(active_clock, audit, scheduling)


def test_unchecked_appointment_lateness_does_not_query_history() -> None:
    db = Mock()
    assert AppointmentService.late_status(db, SimpleNamespace(status="BOOKED")) is None
    db.scalar.assert_not_called()


def first_slot(factory, fixture):
    scheduling, _appointments = services()
    with factory() as db:
        row = scheduling.first_available(
            db,
            fixture.principal,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            date_from=fixture.local_day,
            date_to=fixture.local_day,
            practitioner_public_id=fixture.practitioner_public_id,
            timezone_name="Europe/Rome",
        )
        assert row is not None
        return row


def book(factory, fixture, *, key="booking-1", fingerprint=None, service=None):
    slot = first_slot(factory, fixture)
    active = service or services()[1]
    with factory() as db:
        return active.create(
            db,
            fixture.principal,
            patient_public_id=fixture.patient_public_id,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            idempotency_key=key,
            request_fingerprint=fingerprint or sha256(key.encode()).digest(),
            timezone_name="Europe/Rome",
            request_id="appointment-test",
        )


def test_booking_persists_snapshots_history_audit_and_trigger_projection(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    result = book(identity_database, fixture)
    assert result.replayed is False
    with identity_database() as db:
        row = db.get(Appointment, result.appointment.id)
        occupancy = db.scalar(select(ResourceOccupancy).where(ResourceOccupancy.appointment_id == row.id))
        assert (row.service_code_snapshot, row.service_name_snapshot) == ("VISIT", "Specialist visit")
        assert str(row.price_amount_snapshot) == "75.00"
        assert (row.duration_minutes, row.buffer_before_minutes, row.buffer_after_minutes) == (30, 5, 10)
        assert occupancy is not None and occupancy.active is True
        assert (occupancy.starts_at, occupancy.ends_at) == (row.occupancy_starts_at, row.occupancy_ends_at)
        assert db.scalar(select(func.count()).select_from(AppointmentHistory)) == 1
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "APPOINTMENT_CREATED")) == 1


def test_idempotency_replays_same_request_and_rejects_different_request(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    fingerprint = sha256(b"same request").digest()
    first = book(identity_database, fixture, fingerprint=fingerprint)
    slot = first_slot(identity_database, fixture)
    # The occupied slot no longer appears, so replay using the original persisted instant.
    with identity_database() as db:
        replay = services()[1].create(
            db,
            fixture.principal,
            patient_public_id=fixture.patient_public_id,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=first.appointment.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=None,
            idempotency_key="booking-1",
            request_fingerprint=fingerprint,
            timezone_name="Europe/Rome",
            request_id=None,
        )
        assert replay.replayed is True
        assert replay.appointment.id == first.appointment.id
    with identity_database() as db:
        with pytest.raises(IdempotencyConflictError):
            services()[1].create(
                db,
                fixture.principal,
                patient_public_id=fixture.patient_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=None,
                idempotency_key="booking-1",
                request_fingerprint=sha256(b"different").digest(),
                timezone_name="Europe/Rome",
                request_id=None,
            )
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 1
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1


def test_concurrent_clients_read_same_slot_but_only_one_booking_wins(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    slot = first_slot(identity_database, fixture)
    barrier = Barrier(24)

    def attempt(index: int) -> str:
        barrier.wait()
        with identity_database() as db:
            try:
                services()[1].create(
                    db,
                    fixture.principal,
                    patient_public_id=fixture.patient_public_id,
                    service_public_id=fixture.service_public_id,
                    location_public_id=fixture.location_public_id,
                    starts_at=slot.starts_at,
                    practitioner_public_id=fixture.practitioner_public_id,
                    slot_id=slot.slot_id,
                    idempotency_key=f"concurrent-{index}",
                    request_fingerprint=sha256(f"concurrent-{index}".encode()).digest(),
                    timezone_name="Europe/Rome",
                    request_id=None,
                )
                return "created"
            except SlotAlreadyBookedError:
                return "conflict"

    with ThreadPoolExecutor(max_workers=24) as pool:
        outcomes = list(pool.map(attempt, range(24)))
    assert outcomes.count("created") == 1
    assert outcomes.count("conflict") == 23
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 1


def test_concurrent_same_idempotency_key_replays_one_logical_result(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    slot = first_slot(identity_database, fixture)
    barrier = Barrier(12)
    fingerprint = sha256(b"same concurrent request").digest()

    def attempt(_index: int) -> tuple[int, bool]:
        barrier.wait()
        with identity_database() as db:
            result = services()[1].create(
                db,
                fixture.principal,
                patient_public_id=fixture.patient_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=slot.slot_id,
                idempotency_key="same-concurrent-key",
                request_fingerprint=fingerprint,
                timezone_name="Europe/Rome",
                request_id=None,
            )
            return result.appointment.id, result.replayed

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(attempt, range(12)))
    assert len({appointment_id for appointment_id, _replayed in outcomes}) == 1
    assert sum(not replayed for _appointment_id, replayed in outcomes) == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 1
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == 1


def test_schedule_block_and_appointment_share_the_same_exclusion_surface(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    slot = first_slot(identity_database, fixture)
    with identity_database.begin() as db:
        db.add(
            ScheduleBlock(
                organization_id=fixture.organization_id,
                practitioner_id=fixture.practitioner_id,
                starts_at=slot.occupancy_starts_at,
                ends_at=slot.occupancy_ends_at,
                reason="unavailable",
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ResourceOccupancy)) == 1
    with pytest.raises(SlotAlreadyBookedError):
        with identity_database() as db:
            services()[1].create(
                db,
                fixture.principal,
                patient_public_id=fixture.patient_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=slot.slot_id,
                idempotency_key="blocked-booking",
                request_fingerprint=sha256(b"blocked-booking").digest(),
                timezone_name="Europe/Rome",
                request_id=None,
            )


def test_postgresql_excludes_same_practitioner_and_same_room_independently(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    with identity_database() as db:
        practitioner_block = ScheduleBlock(
            organization_id=fixture.organization_id,
            practitioner_id=fixture.practitioner_id,
            starts_at=first.appointment.occupancy_starts_at,
            ends_at=first.appointment.occupancy_ends_at,
            reason="same practitioner",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(practitioner_block)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
        room_block = ScheduleBlock(
            organization_id=fixture.organization_id,
            room_id=fixture.room_id,
            starts_at=first.appointment.occupancy_starts_at,
            ends_at=first.appointment.occupancy_ends_at,
            reason="same room",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(room_block)
        with pytest.raises(IntegrityError):
            db.commit()


def test_cancel_and_reschedule_are_versioned_and_price_snapshot_is_stable(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    with identity_database.begin() as db:
        service = db.get(HealthcareService, fixture.service_id)
        service.price_amount = 99
    slot = first_slot(identity_database, fixture)
    with identity_database() as db:
        row = services()[1].reschedule(
            db,
            fixture.principal,
            appointment_public_id=first.appointment.public_id,
            expected_version=1,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            reason_code="PATIENT_REQUEST",
            timezone_name="Europe/Rome",
            request_id=None,
        )
        assert row.version == 2
        assert str(row.price_amount_snapshot) == "75.00"
    with identity_database() as db:
        with pytest.raises(PreconditionFailedError):
            services()[1].cancel(
                db,
                fixture.principal,
                appointment_public_id=first.appointment.public_id,
                expected_version=1,
                reason_code="STALE",
                request_id=None,
            )
    with identity_database() as db:
        cancelled = services()[1].cancel(
            db,
            fixture.principal,
            appointment_public_id=first.appointment.public_id,
            expected_version=2,
            reason_code="PATIENT_REQUEST",
            request_id=None,
        )
        assert cancelled.status == "CANCELLED"
    with identity_database() as db:
        occupancy = db.scalar(select(ResourceOccupancy).where(ResourceOccupancy.appointment_id == first.appointment.id))
        assert occupancy.active is False


def test_two_concurrent_mutations_with_same_version_have_one_winner(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    barrier = Barrier(2)

    def cancel(reason: str) -> str:
        barrier.wait()
        with identity_database() as db:
            try:
                services()[1].cancel(
                    db,
                    fixture.principal,
                    appointment_public_id=first.appointment.public_id,
                    expected_version=1,
                    reason_code=reason,
                    request_id=None,
                )
                return "updated"
            except PreconditionFailedError:
                return "stale"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(cancel, ("FIRST", "SECOND")))
    assert sorted(outcomes) == ["stale", "updated"]
    with identity_database() as db:
        row = db.get(Appointment, first.appointment.id)
        assert (row.status, row.version) == ("CANCELLED", 2)


def test_no_show_requires_elapsed_threshold_and_deactivates_occupancy(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    before_threshold = FrozenClock(first.appointment.starts_at + timedelta(minutes=14, seconds=59))
    with identity_database() as db:
        with pytest.raises(InvalidStateError):
            services(before_threshold)[1].mark_no_show(
                db,
                fixture.principal,
                appointment_public_id=first.appointment.public_id,
                expected_version=1,
                reason_code="ABSENT",
                request_id=None,
            )
    after_threshold = FrozenClock(first.appointment.starts_at + timedelta(minutes=15))
    with identity_database() as db:
        row = services(after_threshold)[1].mark_no_show(
            db,
            fixture.principal,
            appointment_public_id=first.appointment.public_id,
            expected_version=1,
            reason_code="ABSENT",
            request_id=None,
        )
        assert row.status == "NO_SHOW"
    with identity_database() as db:
        assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == first.appointment.id)) is False


def test_fulfilled_occupancy_remains_active_for_historical_protection(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    with identity_database.begin() as db:
        row = db.get(Appointment, first.appointment.id)
        row.status = "FULFILLED"
    with identity_database() as db:
        assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == first.appointment.id)) is True


def test_runtime_trigger_can_project_but_runtime_cannot_write_occupancy_directly(
    identity_database, runtime_settings,
) -> None:
    fixture = build_scheduling_fixture(identity_database)
    engine = create_v2_engine(runtime_settings)
    runtime_factory = create_session_factory(engine)
    try:
        result = book(runtime_factory, fixture, key="runtime-booking")
        with runtime_factory() as db:
            assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == result.appointment.id)) is True
            with pytest.raises(ProgrammingError):
                db.execute(text("UPDATE resource_occupancy SET active = false WHERE appointment_id = :id"), {"id": result.appointment.id})
                db.commit()
    finally:
        engine.dispose()


def test_reconciliation_detects_projection_drift_without_repair(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)
    appointment_service = services()[1]
    with identity_database() as db:
        assert appointment_service.reconciliation_issues(db) == []
    with identity_database() as db:
        occupancy = db.scalar(select(ResourceOccupancy).where(ResourceOccupancy.appointment_id == first.appointment.id))
        occupancy.active = False
        db.flush()
        assert appointment_service.reconciliation_issues(db) == [f"appointment:{first.appointment.public_id}"]
        db.rollback()


def test_audit_failure_rolls_back_booking_idempotency_and_occupancy(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    slot = first_slot(identity_database, fixture)

    class FailingAudit:
        def append(self, *_args, **_kwargs):
            raise RuntimeError("audit unavailable")

    scheduling = SchedulingService(FrozenClock(NOW), FailingAudit())
    appointment_service = AppointmentService(FrozenClock(NOW), FailingAudit(), scheduling)
    with identity_database() as db:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            appointment_service.create(
                db,
                fixture.principal,
                patient_public_id=fixture.patient_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=slot.slot_id,
                idempotency_key="audit-failure",
                request_fingerprint=sha256(b"audit-failure").digest(),
                timezone_name="Europe/Rome",
                request_id=None,
            )
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 0
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == 0
        assert db.scalar(select(func.count()).select_from(ResourceOccupancy)) == 0


def test_audit_failure_rolls_back_cancel(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture)

    class FailingAudit:
        def append(self, *_args, **_kwargs):
            raise RuntimeError("audit unavailable")

    scheduling = SchedulingService(FrozenClock(NOW), FailingAudit())
    appointment_service = AppointmentService(FrozenClock(NOW), FailingAudit(), scheduling)
    with identity_database() as db:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            appointment_service.cancel(
                db,
                fixture.principal,
                appointment_public_id=first.appointment.public_id,
                expected_version=1,
                reason_code="ROLLBACK",
                request_id=None,
            )
    with identity_database() as db:
        row = db.get(Appointment, first.appointment.id)
        assert (row.status, row.version) == ("BOOKED", 1)
        assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == row.id)) is True


def test_expired_credential_removes_slot_before_booking(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database.begin() as db:
        credential = db.scalar(select(ProfessionalCredential).where(ProfessionalCredential.practitioner_id == fixture.practitioner_id))
        credential.valid_until = fixture.local_day - timedelta(days=1)
    assert first_slot_or_none(identity_database, fixture) is None


def test_inactive_service_cross_org_patient_and_patient_role_are_fail_closed(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database.begin() as db:
        foreign_org = Organization(
            code="FOREIGN",
            name="Foreign",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(foreign_org)
        db.flush()
        foreign_patient = Patient(
            organization_id=foreign_org.id,
            first_name="Hidden",
            last_name="Patient",
            date_of_birth=fixture.local_day,
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(foreign_patient)
        db.flush()
        foreign_public_id = foreign_patient.public_id
    slot = first_slot(identity_database, fixture)
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            services()[1].create(
                db,
                fixture.principal,
                patient_public_id=foreign_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=slot.slot_id,
                idempotency_key="foreign-patient",
                request_fingerprint=sha256(b"foreign-patient").digest(),
                timezone_name="Europe/Rome",
                request_id=None,
            )
    patient_principal = replace(fixture.principal, active_role_code="PATIENT")
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            services()[1].create(
                db,
                patient_principal,
                patient_public_id=fixture.patient_public_id,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                starts_at=slot.starts_at,
                practitioner_public_id=fixture.practitioner_public_id,
                slot_id=slot.slot_id,
                idempotency_key="patient-own-without-link",
                request_fingerprint=sha256(b"patient-own-without-link").digest(),
                timezone_name="Europe/Rome",
                request_id=None,
            )
    with identity_database.begin() as db:
        db.get(HealthcareService, fixture.service_id).status = "INACTIVE"
    with pytest.raises(ResourceNotFoundError):
        first_slot_or_none(identity_database, fixture)


def test_appointment_list_paginates_with_stable_order_and_total(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = book(identity_database, fixture, key="page-1").appointment
    second = book(identity_database, fixture, key="page-2").appointment
    appointment_service = services()[1]
    with identity_database() as db:
        page_one, total_one = appointment_service.list(db, fixture.principal, page=1, page_size=1)
        page_two, total_two = appointment_service.list(db, fixture.principal, page=2, page_size=1)
    assert total_one == total_two == 2
    assert [page_one[0].id, page_two[0].id] == [first.id, second.id]


def test_appointment_http_contract_idempotency_etag_and_if_match(
    identity_database, runtime_settings,
) -> None:
    fixture = build_scheduling_fixture(identity_database)
    app = create_app(
        runtime_settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=FrozenClock(NOW),
        identity_delivery=InMemoryIdentityDelivery(),
    )
    origin = {"Origin": "http://testserver"}
    with TestClient(app) as client:
        login = complete_mfa_for_tests(client, client.post(
            "/api/v2/auth/login",
            headers=origin,
            json={"email": "reception.scheduling@example.com", "password": PASSWORD, "account_context": "STAFF"},
        ))
        assert login.status_code == 200, login.text
        csrf = login.json()["data"]["csrf_token"]
        headers = {**origin, "X-CSRF-Token": csrf, "Idempotency-Key": "http-booking"}
        availability = client.get(
            "/api/v2/availability",
            params={
                "service_public_id": str(fixture.service_public_id),
                "location_public_id": str(fixture.location_public_id),
                "date_from": fixture.local_day.isoformat(),
                "date_to": fixture.local_day.isoformat(),
                "practitioner_public_id": str(fixture.practitioner_public_id),
            },
        )
        assert availability.status_code == 200, availability.text
        slot = availability.json()["items"][0]
        payload = {
            "patient_public_id": str(fixture.patient_public_id),
            "service_public_id": str(fixture.service_public_id),
            "location_public_id": str(fixture.location_public_id),
            "practitioner_public_id": str(fixture.practitioner_public_id),
            "starts_at": slot["starts_at"],
            "slot_id": slot["slot_id"],
        }
        created = client.post("/api/v2/appointments", headers=headers, json=payload)
        assert created.status_code == 201, created.text
        public_id = created.json()["data"]["public_id"]
        assert created.headers["etag"].startswith('"appointment:')
        replay = client.post("/api/v2/appointments", headers=headers, json=payload)
        assert replay.status_code == 201
        assert replay.headers["idempotency-replayed"] == "true"
        assert replay.json()["data"]["public_id"] == public_id
        missing = client.post(
            f"/api/v2/appointments/{public_id}/cancel",
            headers={**origin, "X-CSRF-Token": csrf},
            json={"reason_code": "PATIENT_REQUEST"},
        )
        assert (missing.status_code, missing.json()["code"]) == (428, "PRECONDITION_REQUIRED")
        malformed = client.post(
            f"/api/v2/appointments/{public_id}/cancel",
            headers={**origin, "X-CSRF-Token": csrf, "If-Match": '"appointment:wrong:1"'},
            json={"reason_code": "PATIENT_REQUEST"},
        )
        assert (malformed.status_code, malformed.json()["code"]) == (412, "PRECONDITION_FAILED")
        cancelled = client.post(
            f"/api/v2/appointments/{public_id}/cancel",
            headers={**origin, "X-CSRF-Token": csrf, "If-Match": created.headers["etag"]},
            json={"reason_code": "PATIENT_REQUEST"},
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["data"]["status"] == "CANCELLED"


def first_slot_or_none(factory, fixture):
    with factory() as db:
        return services()[0].first_available(
            db,
            fixture.principal,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            date_from=fixture.local_day,
            date_to=fixture.local_day,
            practitioner_public_id=fixture.practitioner_public_id,
            timezone_name="Europe/Rome",
        )
