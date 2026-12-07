"""C03.1 F26: Reception in-app notifications (Patient booking/cancel/reschedule, visit needing administrative closure).

Security review R02: N1 (scope branch, no Patient/practitioner recipient for RECEPTION scope), N2 (role validity, user
status, organization and site resolved at processing time), N3 (types, fixed texts, stale closure skipped).
Synthetic data, guarded test database.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from hashlib import sha256

from sqlalchemy import func, select

from app.v2.appointments.service import AppointmentService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import User, UserRole
from app.v2.notifications.models import Notification, OutboxEvent, PRODUCT_EVENT_TYPES
from app.v2.notifications.outbox import ProductOutbox
from app.v2.notifications.worker import OutboxWorker
from app.v2.organization.models import Location, Organization, Practitioner, StaffMember
from app.v2.patients.models import PatientAccountLink
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book, first_slot
from tests_v2.test_c031_check_in_rectification import CHECK_IN_AT, World

RECEPTION_TEXTS = {
    "APPOINTMENT_BOOKED": ("Prenotazione dal portale", "Un paziente ha prenotato una visita dal portale."),
    "APPOINTMENT_CANCELLED": ("Disdetta dal portale", "Un paziente ha annullato una visita dal portale."),
    "APPOINTMENT_RESCHEDULED": ("Spostamento dal portale", "Un paziente ha spostato una visita dal portale."),
    "APPOINTMENT_CLOSURE_REQUIRED": ("Visita da chiudere", "Una visita avviata richiede la chiusura amministrativa."),
}


class Portal:
    """Scheduling fixture + Patient portal principal + AppointmentService wired to the real ProductOutbox."""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.fixture = build_scheduling_fixture(factory)
        self.reception_user = self.fixture.principal.user_id
        self.patient_user = create_user(factory, email="portal.patient@example.com", roles=("PATIENT",))
        with factory.begin() as db:
            role = db.scalar(select(UserRole).where(UserRole.user_id == self.patient_user))
            role.organization_id = self.fixture.organization_id
            user = db.get(User, self.patient_user)
            db.add(PatientAccountLink(patient_id=self.fixture.patient_id, user_id=self.patient_user, status="ACTIVE",
                                      created_at=NOW, created_by=self.reception_user, activated_at=NOW))
            self.patient = replace(self.fixture.principal, user_id=self.patient_user, user_public_id=user.public_id,
                                   active_user_role_id=role.id, active_role_code="PATIENT", location_id=None)
        self.doctor_user = create_user(factory, email="portal.doctor@example.com", roles=("DOCTOR",))
        with factory.begin() as db:
            practitioner = db.get(Practitioner, self.fixture.practitioner_id)
            db.get(StaffMember, practitioner.staff_member_id).user_id = self.doctor_user
        audit = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
        self.appointments = AppointmentService(FrozenClock(NOW), audit, SchedulingService(FrozenClock(NOW), audit),
                                               outbox=ProductOutbox(FrozenClock(NOW)))

    def book(self, principal=None, key="portal-1"):
        principal = principal or self.patient
        slot = first_slot(self.factory, self.fixture)
        with self.factory() as db:
            return self.appointments.create(
                db, principal, patient_public_id=None if principal.active_role_code == "PATIENT" else self.fixture.patient_public_id,
                service_public_id=self.fixture.service_public_id, location_public_id=self.fixture.location_public_id,
                starts_at=slot.starts_at, practitioner_public_id=self.fixture.practitioner_public_id, slot_id=slot.slot_id,
                idempotency_key=key, request_fingerprint=sha256(key.encode()).digest(), timezone_name="Europe/Rome",
                request_id="c031-f26").appointment

    def deliver(self, clock_at=NOW):
        worker = OutboxWorker(self.factory, FrozenClock(clock_at))
        while worker.run_once():
            pass

    def inbox(self, user_id):
        with self.factory() as db:
            return [(n.notification_type, n.title, n.message, n.resource_public_id) for n in db.scalars(
                select(Notification).where(Notification.recipient_user_id == user_id).order_by(Notification.id))]


def _events(factory):
    with factory() as db:
        return [(e.event_type, e.recipient_scope, e.aggregate_version) for e in db.scalars(select(OutboxEvent).order_by(OutboxEvent.id))]


def _reception_user(factory, fixture, email, *, location_id="same", organization_id=None, status="ACTIVE",
                    role="RECEPTION", valid_until=None, active=True):
    user_id = create_user(factory, email=email, roles=(role,), status=status, valid_until=valid_until)
    with factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id = organization_id or fixture.organization_id
        row.location_id = fixture.location_id if location_id == "same" else location_id
        row.active = active
    return user_id


# ------------------------------------------------------------------------------------------ emission (who triggers)

def test_patient_booking_emits_a_reception_event_and_notifies_the_site_reception_once(identity_database) -> None:
    portal = Portal(identity_database)
    appointment = portal.book()
    assert _events(identity_database) == [("APPOINTMENT_BOOKED", "PATIENT_AND_STAFF", 1), ("APPOINTMENT_BOOKED", "RECEPTION", 1)]
    portal.deliver()
    assert portal.inbox(portal.reception_user) == [("APPOINTMENT_BOOKED", *RECEPTION_TEXTS["APPOINTMENT_BOOKED"], appointment.public_id)]
    # the Patient author keeps the pre-existing confirmation only, never the Reception copy
    assert [n[1] for n in portal.inbox(portal.patient_user)] == ["Visita prenotata"]
    # idempotent: a second pass and a replayed event add nothing
    with identity_database.begin() as db:
        for event in db.scalars(select(OutboxEvent)):
            event.status, event.available_at = "PENDING", NOW
    portal.deliver()
    assert len(portal.inbox(portal.reception_user)) == 1 and len(portal.inbox(portal.patient_user)) == 1


def test_reception_actions_emit_no_reception_event_and_never_notify_the_author(identity_database) -> None:
    portal = Portal(identity_database)
    appointment = portal.book(principal=portal.fixture.principal, key="desk-1")
    with identity_database() as db:
        portal.appointments.cancel(db, portal.fixture.principal, appointment_public_id=appointment.public_id,
                                   expected_version=1, reason_code="PATIENT_REQUEST", request_id=None)
    assert {scope for _t, scope, _v in _events(identity_database)} == {"PATIENT_AND_STAFF"}
    portal.deliver()
    assert portal.inbox(portal.reception_user) == []


def test_patient_cancel_and_reschedule_notify_reception(identity_database) -> None:
    portal = Portal(identity_database)
    appointment = portal.book()
    slot = first_slot(identity_database, portal.fixture)
    with identity_database() as db:
        moved = portal.appointments.reschedule(
            db, portal.patient, appointment_public_id=appointment.public_id, expected_version=1, starts_at=slot.starts_at,
            practitioner_public_id=portal.fixture.practitioner_public_id, slot_id=slot.slot_id, reason_code="PATIENT_REQUEST",
            timezone_name="Europe/Rome", request_id=None)
    with identity_database() as db:
        portal.appointments.cancel(db, portal.patient, appointment_public_id=appointment.public_id,
                                   expected_version=moved.version, reason_code="PATIENT_REQUEST", request_id=None)
    assert [e for e in _events(identity_database) if e[1] == "RECEPTION"] == [
        ("APPOINTMENT_BOOKED", "RECEPTION", 1), ("APPOINTMENT_RESCHEDULED", "RECEPTION", 2), ("APPOINTMENT_CANCELLED", "RECEPTION", 3)]
    portal.deliver()
    assert [n[0] for n in portal.inbox(portal.reception_user)] == ["APPOINTMENT_BOOKED", "APPOINTMENT_RESCHEDULED", "APPOINTMENT_CANCELLED"]
    assert [n[1:3] for n in portal.inbox(portal.reception_user)] == [RECEPTION_TEXTS[t] for t in
                                                                     ("APPOINTMENT_BOOKED", "APPOINTMENT_RESCHEDULED", "APPOINTMENT_CANCELLED")]


# ------------------------------------------------------------------------------------------ N1: scope branch

def test_reception_scope_never_reaches_the_patient_or_the_practitioner(identity_database) -> None:
    portal = Portal(identity_database)
    portal.book()
    portal.deliver()
    with identity_database() as db:
        reception_event = db.scalar(select(OutboxEvent.public_id).where(OutboxEvent.recipient_scope == "RECEPTION"))
        recipients = set(db.scalars(select(Notification.recipient_user_id).where(Notification.source_event_public_id == reception_event)))
        staff_event = db.scalar(select(OutboxEvent.public_id).where(OutboxEvent.recipient_scope == "PATIENT_AND_STAFF"))
        staff_recipients = set(db.scalars(select(Notification.recipient_user_id).where(Notification.source_event_public_id == staff_event)))
    assert recipients == {portal.reception_user}
    assert portal.reception_user not in staff_recipients and staff_recipients == {portal.patient_user, portal.doctor_user}


# ------------------------------------------------------------------------------------------ N2: who is a recipient

def test_reception_recipients_are_resolved_at_processing_time_with_role_validity_and_site_scope(identity_database) -> None:
    portal = Portal(identity_database)
    fixture = portal.fixture
    with identity_database.begin() as db:
        other_site = Location(organization_id=fixture.organization_id, code="MI", name="Milano", status="ACTIVE", created_at=NOW, updated_at=NOW)
        other_org = Organization(code="SALUS-OTHER", name="Altra", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([other_site, other_org])
        db.flush()
        other_org_site = Location(organization_id=other_org.id, code="TO", name="Torino", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other_org_site)
        db.flush()
        other_site_id, other_org_id, other_org_site_id = other_site.id, other_org.id, other_org_site.id
    org_wide = _reception_user(identity_database, fixture, "r.orgwide@example.com", location_id=None)
    excluded = {
        "other site": _reception_user(identity_database, fixture, "r.othersite@example.com", location_id=other_site_id),
        "other org": _reception_user(identity_database, fixture, "r.otherorg@example.com", organization_id=other_org_id, location_id=other_org_site_id),
        "suspended user": _reception_user(identity_database, fixture, "r.suspended@example.com", status="SUSPENDED"),
        "inactive role": _reception_user(identity_database, fixture, "r.inactive@example.com", active=False),
        "expired role": _reception_user(identity_database, fixture, "r.expired@example.com", valid_until=NOW - timedelta(days=1)),
        "nurse same site": _reception_user(identity_database, fixture, "n.same@example.com", role="NURSE"),
    }
    revoked_later = _reception_user(identity_database, fixture, "r.revoked@example.com")
    portal.book()
    with identity_database.begin() as db:  # role revoked between the event and its processing
        db.scalar(select(UserRole).where(UserRole.user_id == revoked_later)).active = False
    portal.deliver()
    assert len(portal.inbox(portal.reception_user)) == 1 and len(portal.inbox(org_wide)) == 1
    for label, user_id in {**excluded, "revoked before processing": revoked_later}.items():
        assert portal.inbox(user_id) == [], label


# ------------------------------------------------------------------------------------------ N3: closure required

def _started_and_invalidated(factory):
    world = World(factory)
    world.appointments.outbox = ProductOutbox(world.clock)
    appointment, encounter = world.check_in()
    with factory() as db:
        world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    with factory() as db:
        _e, appointment = world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=2,
                                                            reason_code="WRONG_PATIENT", request_id=None)
    return world, appointment


def test_invalidating_a_started_visit_notifies_reception_that_it_needs_closure(identity_database) -> None:
    world, appointment = _started_and_invalidated(identity_database)
    assert appointment.status == "CHECKED_IN"
    assert _events(identity_database) == [("APPOINTMENT_CLOSURE_REQUIRED", "RECEPTION", appointment.version)]
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    with identity_database() as db:
        rows = list(db.scalars(select(Notification)))
    assert [(n.recipient_user_id, n.notification_type, n.title, n.message) for n in rows] == [
        (world.fixture.principal.user_id, "APPOINTMENT_CLOSURE_REQUIRED", *RECEPTION_TEXTS["APPOINTMENT_CLOSURE_REQUIRED"])]
    assert "WRONG_PATIENT" not in rows[0].message  # never the clinical reason


def test_invalidating_a_never_started_visit_emits_no_closure_event(identity_database) -> None:
    world = World(identity_database)
    world.appointments.outbox = ProductOutbox(world.clock)
    _appointment, encounter = world.check_in()
    with identity_database() as db:
        _e, appointment = world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=1,
                                                            reason_code="WRONG_PATIENT", request_id=None)
    assert appointment.status == "CANCELLED"
    assert [e for e in _events(identity_database) if e[0] == "APPOINTMENT_CLOSURE_REQUIRED"] == []


def test_a_closure_completed_before_processing_produces_no_stale_notification(identity_database) -> None:
    world, appointment = _started_and_invalidated(identity_database)
    with identity_database() as db:
        world.appointments.close_administratively(db, world.fixture.principal, appointment_public_id=appointment.public_id,
                                                  expected_version=appointment.version, reason_code="VISIT_INVALIDATED", request_id=None)
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == 0
        assert db.scalar(select(OutboxEvent.status)) == "PROCESSED"


def test_product_event_types_and_texts_cover_every_reception_notification() -> None:
    assert "APPOINTMENT_CLOSURE_REQUIRED" in PRODUCT_EVENT_TYPES
    for event_type, texts in RECEPTION_TEXTS.items():
        assert OutboxWorker._content(event_type, "RECEPTION") == texts
    assert OutboxWorker._content("APPOINTMENT_BOOKED", "PATIENT_AND_STAFF") == ("Visita prenotata", "Una visita è stata prenotata.")


def test_reception_event_retry_after_a_crash_delivers_exactly_once(identity_database) -> None:
    portal = Portal(identity_database)
    portal.book()
    failures = [True, True]

    def crash_once(_event):
        if failures.pop():
            raise RuntimeError("simulated crash before acknowledgement")

    OutboxWorker(identity_database, FrozenClock(NOW), after_notifications=crash_once).run_once()
    assert portal.inbox(portal.reception_user) == []
    later = NOW + timedelta(hours=2)
    portal.deliver(clock_at=later)
    portal.deliver(clock_at=later)
    assert len(portal.inbox(portal.reception_user)) == 1
    with identity_database() as db:
        assert set(db.scalars(select(OutboxEvent.status))) == {"PROCESSED"}


# ------------------------------------------------------------------------------------------ runtime privileges

def _run_as_runtime(runtime_settings, clock_at):
    from app.v2.platform.database import create_session_factory, create_v2_engine
    engine = create_v2_engine(runtime_settings)
    try:
        worker = OutboxWorker(create_session_factory(engine), FrozenClock(clock_at))
        while worker.run_once():
            pass
    finally:
        engine.dispose()


def test_runtime_worker_delivers_reception_events_with_effective_privileges(identity_database, runtime_settings) -> None:
    portal = Portal(identity_database)
    portal.book()
    _run_as_runtime(runtime_settings, NOW)
    assert len(portal.inbox(portal.reception_user)) == 1
    with identity_database() as db:
        assert set(db.scalars(select(OutboxEvent.status))) == {"PROCESSED"}


def test_runtime_worker_delivers_closure_events_with_effective_privileges(identity_database, runtime_settings) -> None:
    world, _appointment = _started_and_invalidated(identity_database)
    _run_as_runtime(runtime_settings, CHECK_IN_AT)
    with identity_database() as db:
        assert [n.notification_type for n in db.scalars(select(Notification))] == ["APPOINTMENT_CLOSURE_REQUIRED"]
        assert set(db.scalars(select(OutboxEvent.status))) == {"PROCESSED"}


# ------------------------------------------------------------------ security review SEC-C031-01 (badge poll and idle)

class _MovableClock:
    def __init__(self, instant) -> None:
        self.instant = instant

    def now(self):
        return self.instant


def _poll_for_31_minutes(identity_database, runtime_settings, headers):
    from fastapi.testclient import TestClient
    from tests_v2.test_f32_projections import application, login
    build_scheduling_fixture(identity_database)
    clock = _MovableClock(NOW)
    path = "/api/v2/notifications?state=UNREAD&page=1&page_size=1"
    with TestClient(application(runtime_settings, clock)) as client:
        login(client, "reception.scheduling@example.com")
        for minute in (10, 20, 29):
            clock.instant = NOW + timedelta(minutes=minute)
            assert client.get(path, headers=headers).status_code == 200
        clock.instant = NOW + timedelta(minutes=31)
        return client.get(path, headers=headers)


def test_background_badge_polls_never_extend_the_idle_expiry(identity_database, runtime_settings) -> None:
    """ADR-045 D6 / SEC-C031-01: the unattended 60 s badge refresh must not keep an idle staff session alive."""
    expired = _poll_for_31_minutes(identity_database, runtime_settings, {"X-Salus-Background": "1"})
    assert (expired.status_code, expired.json()["code"]) == (401, "SESSION_EXPIRED")


def test_a_foreground_read_still_extends_the_idle_expiry(identity_database, runtime_settings) -> None:
    assert _poll_for_31_minutes(identity_database, runtime_settings, {}).status_code == 200
