"""Phase 7 Reception workflow regressions."""

from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256

from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.appointments.service import AppointmentService
from app.v2.organization.models import Patient
from app.v2.organization.service import OrganizationService
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from app.v2.identity.audit import AuditWriter


def _services(clock=None):
    active_clock = clock or FrozenClock(NOW)
    audit = AuditWriter(active_clock, audit_ip_hmac_key=AUDIT_HMAC_KEY)
    scheduling = SchedulingService(active_clock, audit)
    return scheduling, AppointmentService(active_clock, audit, scheduling)


def _book(factory, fixture):
    scheduling, appointments = _services()
    with factory() as db:
        slot = scheduling.first_available(
            db,
            fixture.principal,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            date_from=fixture.local_day,
            date_to=fixture.local_day,
            practitioner_public_id=fixture.practitioner_public_id,
            timezone_name="Europe/Rome",
        )
    with factory() as db:
        return appointments.create(
            db,
            fixture.principal,
            patient_public_id=fixture.patient_public_id,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            idempotency_key="reception-booking",
            request_fingerprint=sha256(b"reception-booking").digest(),
            timezone_name="Europe/Rome",
            request_id="reception-test",
        )


def test_reception_patient_search_is_scoped_and_deterministic(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database.begin() as db:
        db.add(
            Patient(
                organization_id=fixture.organization_id,
                first_name="Ada",
                last_name="Bianchi",
                date_of_birth=date(1970, 1, 1),
                email="ada@example.com",
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    service = OrganizationService(
        FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    )
    with identity_database() as db:
        rows, total = service.list_patients(db, fixture.principal, 1, 25, "verdi")
        assert total == 1
        assert [(row.last_name, row.first_name) for row in rows] == [("Verdi", "Luigia")]
        rows, total = service.list_patients(db, fixture.principal, 1, 25, "ada@example")
        assert total == 1 and rows[0].last_name == "Bianchi"


def test_reception_daily_agenda_filters_and_no_show_is_atomic(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    booked = _book(identity_database, fixture).appointment
    appointment_service = _services(FrozenClock(booked.starts_at + timedelta(minutes=15)))[1]
    with identity_database() as db:
        rows, total = appointment_service.list(
            db,
            fixture.principal,
            page=1,
            page_size=100,
            local_date=fixture.local_day,
            status="BOOKED",
            patient_public_id=fixture.patient_public_id,
            timezone_name="Europe/Rome",
        )
        assert total == 1 and rows[0].id == booked.id
    with identity_database() as db:
        row = appointment_service.mark_no_show(
            db,
            fixture.principal,
            appointment_public_id=booked.public_id,
            expected_version=1,
            reason_code="ABSENT",
            request_id="reception-test",
        )
        assert (row.status, row.version) == ("NO_SHOW", 2)
    with identity_database() as db:
        history = list(db.scalars(select(AppointmentHistory).order_by(AppointmentHistory.sequence)))
        assert [item.event_code for item in history] == ["BOOKED", "NO_SHOW"]
        assert db.get(Appointment, booked.id).status == "NO_SHOW"
