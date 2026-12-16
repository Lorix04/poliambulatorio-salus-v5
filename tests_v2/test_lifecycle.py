"""Phase 15 history-preserving lifecycle and scheduling race coverage."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import time, timedelta
from hashlib import sha256
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.appointments.service import AppointmentService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import InvalidStateError, LifecycleImpactChangedError, ResourceNotFoundError, SlotAlreadyBookedError
from app.v2.identity.models import AuditEvent
from app.v2.lifecycle.service import LifecycleService
from app.v2.main import create_app
from app.v2.organization.models import HealthcareService, Location, Patient, Practitioner, Room
from app.v2.organization.service import OrganizationService
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import first_slot
from tests_v2.identity_support import complete_mfa_for_tests


# R01-C: what the operator confirmed on this fixture, which has no activity when the preview is read.
NO_ACTIVITY = dict.fromkeys(("future_appointments", "open_encounters", "active_care_relationships", "nurse_assignments", "own_participations"), 0)


def services():
    clock = FrozenClock(NOW)
    audit = AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY)
    locks = SchedulingLockManager()
    scheduling = SchedulingService(clock, audit, locks)
    return (
        LifecycleService(clock, audit, locks),
        AppointmentService(clock, audit, scheduling, locks),
        OrganizationService(clock, audit, locks),
    )


def test_inactive_service_blocks_new_booking_but_preserves_history(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    lifecycle, appointments, _organization = services()
    slot = first_slot(identity_database, fixture)
    with identity_database() as db:
        created = appointments.create(
            db,
            fixture.principal,
            patient_public_id=fixture.patient_public_id,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            idempotency_key="lifecycle-history",
            request_fingerprint=sha256(b"lifecycle-history").digest(),
            timezone_name="Europe/Rome",
            request_id="lifecycle",
        ).appointment
    with identity_database() as db:
        lifecycle.transition(
            db,
            replace(fixture.principal, location_id=None),  # C07 DEC-C07-01 (setup only): org-wide manager
            resource_type="services",
            public_id=fixture.service_public_id,
            action="inactivate",
            expected_version=1,
            reason_code="CATALOG_REVIEW",
            request_id="lifecycle",
        )
    with identity_database() as db:
        assert db.get(Appointment, created.id).status == "BOOKED"
        assert db.scalar(select(func.count()).select_from(AppointmentHistory)) == 1
        assert db.get(HealthcareService, fixture.service_id).status == "INACTIVE"
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED")) == 1
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        services()[1].scheduling.first_available(
            db,
            fixture.principal,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            date_from=fixture.local_day,
            date_to=fixture.local_day,
            practitioner_public_id=fixture.practitioner_public_id,
            timezone_name="Europe/Rome",
        )


def test_patient_archive_blocks_portal_and_updates_but_preserves_row(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    lifecycle, _appointments, organization = services()
    with identity_database() as db:
        lifecycle.transition(
            db,
            fixture.principal,
            resource_type="patients",
            public_id=fixture.patient_public_id,
            action="archive",
            expected_version=1,
            reason_code="DUPLICATE_RECORD",
            request_id=None,
        )
    with identity_database() as db:
        patient = db.get(Patient, fixture.patient_id)
        assert (patient.status, patient.version) == ("ARCHIVED", 2)
    with identity_database() as db, pytest.raises(InvalidStateError):
        organization.update_patient(
            db,
            fixture.principal,
            patient_public_id=fixture.patient_public_id,
            email="changed@example.test",
            phone=None,
            address=None,
            expected_version=2,
            request_id=None,
        )
    with identity_database() as db:
        restored = lifecycle.transition(
            db,
            fixture.principal,
            resource_type="patients",
            public_id=fixture.patient_public_id,
            action="restore",
            expected_version=2,
            reason_code="ARCHIVE_REVERSED",
            request_id=None,
        )
        assert restored.status == "ACTIVE"


@pytest.mark.parametrize(
    "resource_type,model,id_attribute,public_id_attribute",
    [
        ("services", HealthcareService, "service_id", "service_public_id"),
        ("practitioners", Practitioner, "practitioner_id", "practitioner_public_id"),
        ("locations", Location, "location_id", "location_public_id"),
        ("rooms", Room, "room_id", "room_public_id"),
    ],
)
def test_deactivation_race_with_booking_has_only_coherent_outcomes(
    identity_database, resource_type, model, id_attribute, public_id_attribute
):
    fixture = build_scheduling_fixture(identity_database)
    lifecycle, appointments, _organization = services()
    slot = first_slot(identity_database, fixture)
    barrier = Barrier(2)
    target_public_id = getattr(fixture, public_id_attribute)

    def deactivate():
        barrier.wait()
        with identity_database() as db:
            try:
                lifecycle.transition(
                    db,
                    replace(fixture.principal, location_id=None),  # C07 DEC-C07-01 (setup only): org-wide manager
                    resource_type=resource_type,
                    public_id=target_public_id,
                    action="inactivate",
                    expected_version=1,
                    # C07 final closure I7: a practitioner deactivation takes a reason of the closed list
                    reason_code="TEMPORARY_SUSPENSION" if resource_type == "practitioners" else "OPERATIONS_HOLD",
                    request_id=None,
                    expected_counts=NO_ACTIVITY if resource_type == "practitioners" else None,
                )
            except LifecycleImpactChangedError:
                return "impact changed"
        return "inactive"

    def book():
        barrier.wait()
        with identity_database() as db:
            try:
                appointments.create(
                    db,
                    fixture.principal,
                    patient_public_id=fixture.patient_public_id,
                    service_public_id=fixture.service_public_id,
                    location_public_id=fixture.location_public_id,
                    starts_at=slot.starts_at,
                    practitioner_public_id=fixture.practitioner_public_id,
                    slot_id=slot.slot_id,
                    idempotency_key=f"race-{resource_type}",
                    request_fingerprint=sha256(resource_type.encode()).digest(),
                    timezone_name="Europe/Rome",
                    request_id=None,
                )
                return "booked"
            except (InvalidStateError, ResourceNotFoundError, SlotAlreadyBookedError):
                return "blocked"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = {pool.submit(deactivate), pool.submit(book)}
        values = {future.result() for future in outcomes}
    with identity_database() as db:
        target = db.get(model, getattr(fixture, id_attribute))
        booked = db.scalar(select(func.count()).select_from(Appointment))
    if resource_type == "practitioners":
        # R01-C: exactly two outcomes. The booking first changes the impact and the deactivation is refused; the deactivation
        # first refuses the booking. Never an inactive practitioner with a booking the operator did not confirm.
        assert (values, target.status, booked) in (({"impact changed", "booked"}, "ACTIVE", 1), ({"inactive", "blocked"}, "INACTIVE", 0))
        return
    assert "inactive" in values
    assert target.status == "INACTIVE"
    assert booked in {0, 1}


def test_archive_vs_update_has_one_versioned_winner(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    lifecycle, _appointments, organization = services()
    barrier = Barrier(2)

    def archive():
        barrier.wait()
        try:
            with identity_database() as db:
                lifecycle.transition(
                    db, fixture.principal, resource_type="patients",
                    public_id=fixture.patient_public_id, action="archive",
                    expected_version=1, reason_code="DUPLICATE_RECORD", request_id=None,
                )
            return "archived"
        except Exception as exc:
            return type(exc).__name__

    def update():
        barrier.wait()
        try:
            with identity_database() as db:
                organization.update_patient(
                    db, fixture.principal, patient_public_id=fixture.patient_public_id,
                    email="race@example.test", phone=None, address=None,
                    expected_version=1, request_id=None,
                )
            return "updated"
        except Exception as exc:
            return type(exc).__name__

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = [pool.submit(archive), pool.submit(update)]
        values = [future.result() for future in outcomes]
    assert sum(value in {"archived", "updated"} for value in values) == 1
    with identity_database() as db:
        patient = db.get(Patient, fixture.patient_id)
        assert patient.version == 2
        assert (patient.status, patient.email) in {
            ("ARCHIVED", None),
            ("ACTIVE", "race@example.test"),
        }


def test_lifecycle_http_requires_if_match_and_uses_governance_permission(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database, role="HEALTH_MANAGER")
    # C07 DEC-C07-01 (setup only): organization-level services are managed by an organization-wide Health Manager.
    from app.v2.identity.models import UserRole
    with identity_database.begin() as db:
        db.get(UserRole, fixture.principal.active_user_role_id).location_id = None
    app = create_app(
        runtime_settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=FrozenClock(NOW),
        identity_delivery=InMemoryIdentityDelivery(),
    )
    with TestClient(app) as client:
        login = complete_mfa_for_tests(client, client.post(
            "/api/v2/auth/login",
            headers={"Origin": "http://testserver"},
            json={"email": "health_manager.scheduling@example.com", "password": PASSWORD, "account_context": "STAFF"},
        ))
        assert login.status_code == 200
        csrf = login.json()["data"]["csrf_token"]
        headers = {"Origin": "http://testserver", "X-CSRF-Token": csrf}
        missing = client.post(
            f"/api/v2/admin/lifecycle/services/{fixture.service_public_id}/inactivate",
            headers=headers,
            json={"reason_code": "CATALOG_REVIEW"},
        )
        assert missing.status_code == 428
        changed = client.post(
            f"/api/v2/admin/lifecycle/services/{fixture.service_public_id}/inactivate",
            headers={**headers, "If-Match": f'"service:{fixture.service_public_id}:1"'},
            json={"reason_code": "CATALOG_REVIEW"},
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["data"]["status"] == "INACTIVE"


@pytest.mark.parametrize(
    "resource_type,public_id_attribute,writer",
    [
        ("services", "service_public_id", "exception"),
        ("practitioners", "practitioner_public_id", "exception"),
        ("locations", "location_public_id", "exception"),
        ("rooms", "room_public_id", "block"),
    ],
)
def test_inactive_master_cannot_receive_new_scheduling_references(
    identity_database, resource_type, public_id_attribute, writer
):
    fixture = build_scheduling_fixture(identity_database)
    lifecycle, _appointments, _organization = services()
    scheduling = _appointments.scheduling
    with identity_database() as db:
        lifecycle.transition(
            db,
            replace(fixture.principal, location_id=None),  # C07 DEC-C07-01 (setup only): org-wide manager
            resource_type=resource_type,
            public_id=getattr(fixture, public_id_attribute),
            action="inactivate",
            expected_version=1,
            # C07 final closure I7: a practitioner deactivation takes a reason of the closed list
            reason_code="TEMPORARY_SUSPENSION" if resource_type == "practitioners" else "OPERATIONS_HOLD",
            request_id=None,
            expected_counts=NO_ACTIVITY if resource_type == "practitioners" else None,
        )
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        if writer == "exception":
            scheduling.create_exception(
                db,
                fixture.principal,
                practitioner_public_id=fixture.practitioner_public_id,
                location_public_id=fixture.location_public_id,
                service_public_id=fixture.service_public_id,
                local_date=fixture.local_day + timedelta(days=1),
                local_start=time(14, 0),
                local_end=time(15, 0),
                kind="ADD",
                reason="synthetic lifecycle test",
                request_id=None,
            )
        else:
            starts_at = NOW + timedelta(days=2)
            scheduling.create_block(
                db,
                fixture.principal,
                practitioner_public_id=None,
                room_public_id=fixture.room_public_id,
                starts_at=starts_at,
                ends_at=starts_at + timedelta(hours=1),
                reason="synthetic lifecycle test",
                timezone_name="Europe/Rome",
                request_id=None,
            )
