"""Phase 8 PatientAccountLink, portal ownership and concurrency tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from dataclasses import replace
from hashlib import sha256
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.v2.appointments.models import Appointment
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import BookingWindowClosedError
from app.v2.identity.models import AuditEvent, Invitation, Session, User, UserRole
from app.v2.main import create_app
from app.v2.organization.models import Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, complete_mfa_for_tests, create_user
from tests_v2.scheduling_support import build_scheduling_fixture


ORIGIN = {"Origin": "http://testserver"}
PATIENT_EMAIL = "portal.patient@example.com"


def _app(settings, delivery, clock=None):
    return create_app(
        settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=clock or FrozenClock(NOW),
        identity_delivery=delivery,
    )


def _login(client, email):
    context = "PATIENT" if "patient" in email else "STAFF"
    response = complete_mfa_for_tests(client, client.post(
        "/api/v2/auth/login",
        headers=ORIGIN,
        json={
            "email": email,
            "password": PASSWORD,
            "account_context": context,
        },
    ))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _prepare(factory):
    fixture = build_scheduling_fixture(factory)
    with factory.begin() as db:
        patient = db.get(Patient, fixture.patient_id)
        patient.email = PATIENT_EMAIL
    return fixture


def _invite_and_activate(factory, settings, fixture, delivery):
    application = _app(settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        invited = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
            headers=headers,
            json={"reason_code": "PORTAL_REQUEST"},
        )
        assert invited.status_code == 202, invited.text
    token = delivery.deliveries[-1].token
    with TestClient(application) as anonymous:
        activated = anonymous.post(
            "/api/v2/auth/invitations/activate",
            headers=ORIGIN,
            json={"token": token, "new_password": PASSWORD},
        )
        assert activated.status_code == 204, activated.text
    return application


def test_invite_reinvite_activation_profile_and_revocation_lifecycle(identity_database, runtime_settings) -> None:
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        first = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers, json={"reason_code": "FIRST"})
        second = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers, json={"reason_code": "REISSUE"})
        assert first.status_code == second.status_code == 202
        assert first.json()["data"]["patient_account_link_public_id"] == second.json()["data"]["patient_account_link_public_id"]
    with identity_database() as db:
        links = list(db.scalars(select(PatientAccountLink)))
        invitations = list(db.scalars(select(Invitation).where(Invitation.purpose == "PATIENT_PORTAL").order_by(Invitation.created_at, Invitation.id)))
        assert len(links) == 1 and links[0].status == "PENDING" and links[0].user_id is None
        assert [item.status for item in invitations] == ["REVOKED", "ISSUED"]
    with TestClient(application) as anonymous:
        old = anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN, json={"token": delivery.deliveries[0].token, "new_password": PASSWORD})
        good = anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN, json={"token": delivery.deliveries[1].token, "new_password": PASSWORD})
        assert (old.status_code, good.status_code) == (400, 204)
    with TestClient(application) as patient_client:
        patient_context = _login(patient_client, PATIENT_EMAIL)
        own = patient_client.get("/api/v2/patients/me")
        assert own.status_code == 200 and own.json()["data"]["public_id"] == str(fixture.patient_public_id)
        assert "clinical" not in own.text.lower()
        changed = patient_client.patch(
            "/api/v2/patients/me",
            headers={**ORIGIN, "X-CSRF-Token": patient_context["csrf_token"], "If-Match": own.headers["etag"]},
            json={"email": PATIENT_EMAIL, "phone": "+390612345", "address": "Roma"},
        )
        assert changed.status_code == 200 and changed.json()["data"]["version"] == 2
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        revoked = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]},
            json={"reason_code": "REQUESTED"},
        )
        assert revoked.status_code == 200 and revoked.json()["data"]["status"] == "REVOKED"
        again = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]},
            json={"reason_code": "NEW_BINDING"},
        )
        assert again.status_code == 202
    with identity_database() as db:
        assert [row.status for row in db.scalars(select(PatientAccountLink).order_by(PatientAccountLink.id))] == ["REVOKED", "PENDING"]
        assert {"PATIENT_ACCOUNT_LINK_CREATED", "PATIENT_ACCOUNT_LINK_ACTIVATED", "PATIENT_ACCOUNT_LINK_REVOKED"} <= set(db.scalars(select(AuditEvent.event_code)))


def test_patient_own_booking_derives_binding_and_masks_other_patient(identity_database, runtime_settings) -> None:
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    with identity_database.begin() as db:
        other = Patient(
            organization_id=fixture.organization_id,
            first_name="Other",
            last_name="Patient",
            date_of_birth=date(1990, 1, 1),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(other)
        db.flush()
        other_public_id = other.public_id
    with TestClient(application) as client:
        context = _login(client, PATIENT_EMAIL)
        slots = client.get(
            "/api/v2/availability",
            params={"service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id), "date_from": str(fixture.local_day), "date_to": str(fixture.local_day)},
        )
        slot = slots.json()["items"][0]
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"], "Idempotency-Key": "patient-own-booking"}
        created = client.post(
            "/api/v2/appointments",
            headers=headers,
            json={"service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id), "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]},
        )
        assert created.status_code == 201, created.text
        assert "room_public_id" not in created.json()["data"]
        cross = client.post(
            "/api/v2/appointments",
            headers={**headers, "Idempotency-Key": "patient-cross-booking"},
            json={"patient_public_id": str(other_public_id), "service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id), "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]},
        )
        assert cross.status_code == 403
        listed = client.get("/api/v2/appointments")
        assert listed.status_code == 200 and listed.json()["total"] == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 1


def test_patient_link_database_constraints_and_concurrent_redemption(identity_database, runtime_settings) -> None:
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        invited = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]},
            json={"reason_code": "CONCURRENCY"},
        )
        assert invited.status_code == 202
    token = delivery.deliveries[-1].token
    barrier = Barrier(2)

    def redeem():
        with TestClient(application) as client:
            barrier.wait()
            return client.post("/api/v2/auth/invitations/activate", headers=ORIGIN, json={"token": token, "new_password": PASSWORD}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _index: redeem(), range(2)))
    assert sorted(outcomes) == [204, 400]

    with identity_database() as db:
        active = db.scalar(select(PatientAccountLink).where(PatientAccountLink.status == "ACTIVE"))
        active_user_id = active.user_id
        duplicate = PatientAccountLink(patient_id=fixture.patient_id, user_id=None, status="PENDING", created_at=NOW, created_by=fixture.principal.user_id)
        db.add(duplicate)
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()

    second_user_id = create_user(identity_database, email="second.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        second = Patient(
            organization_id=fixture.organization_id,
            first_name="Second",
            last_name="Patient",
            date_of_birth=date(1992, 2, 2),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(second); db.flush(); second_patient_id = second.id
    with identity_database() as db:
        db.add(PatientAccountLink(patient_id=second_patient_id, user_id=active_user_id, status="ACTIVE", created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()
    with identity_database() as db:
        db.add(PatientAccountLink(patient_id=second_patient_id, user_id=second_user_id, status="ACTIVE", created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
        db.flush()
        third = Patient(
            organization_id=fixture.organization_id,
            first_name="Third",
            last_name="Patient",
            date_of_birth=date(1993, 3, 3),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(third); db.flush()
        db.add(PatientAccountLink(patient_id=third.id, user_id=second_user_id, status="ACTIVE", created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
        with pytest.raises(IntegrityError):
            db.flush()
        db.rollback()


def test_delivery_failure_persists_reissuable_pending_link(identity_database, runtime_settings) -> None:
    fixture = _prepare(identity_database)

    class FailOnce(InMemoryIdentityDelivery):
        def __init__(self):
            super().__init__(); self.failed = False
        def deliver(self, **kwargs):
            if not self.failed:
                self.failed = True
                raise RuntimeError("temporary")
            return super().deliver(**kwargs)

    delivery = FailOnce()
    application = _app(runtime_settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        first = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers, json={"reason_code": "FIRST"})
        second = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers, json={"reason_code": "REISSUE"})
        assert first.json()["data"]["delivery_succeeded"] is False
        assert second.json()["data"]["delivery_succeeded"] is True
        assert first.json()["data"]["patient_account_link_public_id"] == second.json()["data"]["patient_account_link_public_id"]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PatientAccountLink)) == 1
        assert db.scalar(select(func.count()).select_from(Invitation).where(Invitation.status == "ISSUED")) == 1


@pytest.mark.parametrize("existing_role", ["PATIENT", "DOCTOR", "SYSADMIN"])
def test_activation_rejects_any_existing_user_with_non_enumerative_error(
    identity_database, runtime_settings, existing_role,
) -> None:
    fixture = _prepare(identity_database)
    user_id = create_user(identity_database, email=PATIENT_EMAIL, roles=(existing_role,))
    with identity_database.begin() as db:
        other = Patient(
            organization_id=fixture.organization_id,
            first_name="Already",
            last_name="Bound",
            date_of_birth=date(1988, 4, 4),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(other)
        db.flush()
        db.add(PatientAccountLink(
            patient_id=other.id,
            user_id=user_id,
            status="ACTIVE",
            created_at=NOW,
            created_by=fixture.principal.user_id,
            activated_at=NOW,
        ))
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        invited = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]},
            json={"reason_code": "EXISTING_USER"},
        )
        assert invited.status_code == 202
    with TestClient(application) as anonymous:
        activation = anonymous.post(
            "/api/v2/auth/invitations/activate",
            headers=ORIGIN,
            json={"token": delivery.deliveries[-1].token, "new_password": PASSWORD},
        )
        assert (activation.status_code, activation.json()["code"]) == (400, "INVALID_OR_EXPIRED_TOKEN")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PatientAccountLink).where(PatientAccountLink.status == "ACTIVE")) == 1
        assert db.scalar(select(func.count()).select_from(PatientAccountLink).where(PatientAccountLink.status == "PENDING")) == 1


def test_patient_change_window_allows_exact_24h_and_rejects_inside(identity_database) -> None:
    from app.v2.appointments.service import AppointmentService
    from app.v2.identity.audit import AuditWriter
    from app.v2.scheduling.service import SchedulingService

    fixture = build_scheduling_fixture(identity_database)
    user_id = create_user(identity_database, email="window.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        role.organization_id = fixture.organization_id
        user = db.get(User, user_id)
        db.add(PatientAccountLink(
            patient_id=fixture.patient_id,
            user_id=user_id,
            status="ACTIVE",
            created_at=NOW,
            created_by=fixture.principal.user_id,
            activated_at=NOW,
        ))
        principal = replace(
            fixture.principal,
            user_id=user_id,
            user_public_id=user.public_id,
            active_user_role_id=role.id,
            active_role_code="PATIENT",
            location_id=None,
        )
    audit = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=bytes.fromhex("11" * 32))
    scheduling = SchedulingService(FrozenClock(NOW), audit)
    booking_service = AppointmentService(FrozenClock(NOW), audit, scheduling)
    with identity_database() as db:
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
    with identity_database() as db:
        appointment = booking_service.create(
            db,
            principal,
            patient_public_id=None,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            idempotency_key="patient-window",
            request_fingerprint=sha256(b"patient-window").digest(),
            timezone_name="Europe/Rome",
            request_id=None,
        ).appointment
    exact_clock = FrozenClock(appointment.starts_at - timedelta(hours=24))
    exact_service = AppointmentService(exact_clock, AuditWriter(exact_clock, audit_ip_hmac_key=bytes.fromhex("11" * 32)), SchedulingService(exact_clock, AuditWriter(exact_clock, audit_ip_hmac_key=bytes.fromhex("11" * 32))))
    with identity_database() as db:
        cancelled = exact_service.cancel(
            db,
            principal,
            appointment_public_id=appointment.public_id,
            expected_version=appointment.version,
            reason_code="PATIENT_REQUEST",
            request_id=None,
        )
        assert cancelled.status == "CANCELLED"

    with identity_database() as db:
        second = booking_service.create(
            db,
            principal,
            patient_public_id=None,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            starts_at=slot.starts_at,
            practitioner_public_id=fixture.practitioner_public_id,
            slot_id=slot.slot_id,
            idempotency_key="patient-window-inside",
            request_fingerprint=sha256(b"patient-window-inside").digest(),
            timezone_name="Europe/Rome",
            request_id=None,
        ).appointment
    inside_clock = FrozenClock(second.starts_at - timedelta(hours=24) + timedelta(microseconds=1))
    inside_audit = AuditWriter(inside_clock, audit_ip_hmac_key=bytes.fromhex("11" * 32))
    inside_service = AppointmentService(inside_clock, inside_audit, SchedulingService(inside_clock, inside_audit))
    with identity_database() as db:
        with pytest.raises(BookingWindowClosedError):
            inside_service.cancel(
                db,
                principal,
                appointment_public_id=second.public_id,
                expected_version=second.version,
                reason_code="PATIENT_REQUEST",
                request_id=None,
            )


def test_patient_own_update_etag_race_and_revoked_link_deny(identity_database, runtime_settings) -> None:
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    with TestClient(application) as client:
        context = _login(client, PATIENT_EMAIL)
        profile = client.get("/api/v2/patients/me")
        etag = profile.headers["etag"]
        original_email = profile.json()["data"]["email"]
        partial = client.patch(
            "/api/v2/patients/me",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag},
            json={"phone": "+39000"},
        )
        assert partial.status_code == 200
        assert partial.json()["data"]["email"] == original_email
        etag = partial.headers["etag"]
        barrier = Barrier(2)

        def update_phone(index):
            with TestClient(application) as contender:
                contender.cookies.update(client.cookies)
                barrier.wait()
                return contender.patch(
                    "/api/v2/patients/me",
                    headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag},
                    json={"email": PATIENT_EMAIL, "phone": f"+390{index}", "address": "Roma"},
                ).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(update_phone, range(2))) == [200, 412]
        reception_context = None
        with TestClient(application) as reception:
            reception_context = _login(reception, "reception.scheduling@example.com")
            assert reception.post(
                f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                headers={**ORIGIN, "X-CSRF-Token": reception_context["csrf_token"]},
                json={"reason_code": "SECURITY"},
            ).status_code == 200
        assert client.get("/api/v2/patients/me").status_code == 401
    with identity_database() as db:
        patient_user_id = db.scalar(
            select(PatientAccountLink.user_id).where(
                PatientAccountLink.patient_id == fixture.patient_id,
                PatientAccountLink.status == "REVOKED",
            )
        )
        assert db.scalar(
            select(func.count()).select_from(Session).where(
                Session.user_id == patient_user_id,
                Session.revoked_at.is_(None),
            )
        ) == 0


def test_patient_booking_concurrency_keeps_one_database_winner(identity_database) -> None:
    from dataclasses import replace
    from hashlib import sha256
    from app.v2.appointments.service import AppointmentService
    from app.v2.identity.audit import AuditWriter
    from app.v2.scheduling.service import SchedulingService
    from app.v2.shared.clock import FrozenClock

    fixture = build_scheduling_fixture(identity_database)
    patient_user_id = create_user(identity_database, email="concurrent.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        user_role = db.scalar(select(UserRole).where(UserRole.user_id == patient_user_id))
        user_role.organization_id = fixture.organization_id
        user = db.get(User, patient_user_id)
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient_user_id, status="ACTIVE", created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
        patient_principal = replace(fixture.principal, user_id=patient_user_id, user_public_id=user.public_id, active_user_role_id=user_role.id, active_role_code="PATIENT", location_id=None)
    audit = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=bytes.fromhex("11" * 32))
    scheduling = SchedulingService(FrozenClock(NOW), audit)
    appointments = AppointmentService(FrozenClock(NOW), audit, scheduling)
    with identity_database() as db:
        slot = scheduling.first_available(db, patient_principal, service_public_id=fixture.service_public_id, location_public_id=fixture.location_public_id, date_from=fixture.local_day, date_to=fixture.local_day, practitioner_public_id=fixture.practitioner_public_id, timezone_name="Europe/Rome")
    barrier = Barrier(12)

    def attempt(index):
        barrier.wait()
        with identity_database() as db:
            try:
                appointments.create(db, patient_principal, patient_public_id=None, service_public_id=fixture.service_public_id, location_public_id=fixture.location_public_id, starts_at=slot.starts_at, practitioner_public_id=fixture.practitioner_public_id, slot_id=slot.slot_id, idempotency_key=f"patient-race-{index}", request_fingerprint=sha256(f"patient-race-{index}".encode()).digest(), timezone_name="Europe/Rome", request_id=None)
                return "created"
            except Exception as exc:
                if getattr(exc, "code", None) == "SLOT_ALREADY_BOOKED":
                    return "conflict"
                raise

    with ThreadPoolExecutor(max_workers=12) as pool:
        outcomes = list(pool.map(attempt, range(12)))
    assert outcomes.count("created") == 1
    assert outcomes.count("conflict") == 11


def test_audit_failure_rolls_back_link_and_prevents_delivery(identity_database, runtime_settings, monkeypatch) -> None:
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    with TestClient(application) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        original = application.state.patient_service.audit.append
        failing_calls = []

        def failing_append(*args, **kwargs):
            failing_calls.append(1)
            raise RuntimeError("audit unavailable")

        monkeypatch.setattr(application.state.patient_service.audit, "append", failing_append)
        # Lotto 4 / L3-BL-17: an unhandled failure is answered with the generic 500 envelope instead of propagating
        # to the server (which logged SQL and values); the rollback and no-delivery guarantees below are unchanged.
        response = reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]},
            json={"reason_code": "ROLLBACK"},
        )
        assert response.status_code == 500 and response.json()["code"] == "INTERNAL_ERROR"
        assert len(failing_calls) == 1  # the 500 comes from the injected audit failure, after the link was written
        monkeypatch.setattr(application.state.patient_service.audit, "append", original)
    assert delivery.deliveries == []
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PatientAccountLink)) == 0
        assert db.scalar(select(func.count()).select_from(Invitation).where(Invitation.purpose == "PATIENT_PORTAL")) == 0
