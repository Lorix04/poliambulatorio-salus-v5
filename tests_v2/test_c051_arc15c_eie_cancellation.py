"""C05.1 ARC-15/BE-41 (c): invalidating a never-started encounter that cancels the appointment informs the Patient.

User decision C05.1 §7: the appointment cancellation derived from the Doctor's ENTERED_IN_ERROR of a PLANNED (never
started) encounter has the same administrative trail as any other cancellation: AppointmentHistory CANCELLED (already),
the audit event APPOINTMENT_CANCELLED and a product outbox event APPOINTMENT_CANCELLED for the Patient (recipient scope
PATIENT: the Doctor is the author, Reception sees the agenda). Atomic with the invalidation, idempotent (one logical
event per appointment version; a repeated command is refused before any write), never carrying the clinical reason.
(a) the history is unchanged (its reason stays hidden from Patient/Reception views); (b) a started visit still emits only
APPOINTMENT_CLOSURE_REQUIRED for Reception and keeps CHECKED_IN. No new state transition.
"""
from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.v2.appointments.models import AppointmentHistory
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.notifications.models import Notification, OutboxEvent
from app.v2.notifications.outbox import ProductOutbox
from app.v2.notifications.worker import OutboxWorker
from app.v2.patients.models import PatientAccountLink
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_c031_check_in_rectification import CHECK_IN_AT, World


def _world(factory):
    world = World(factory)
    world.appointments.outbox = ProductOutbox(world.clock)
    patient_user = create_user(factory, email="arc15c.patient@example.com", roles=("PATIENT",))
    with factory.begin() as db:
        db.add(PatientAccountLink(patient_id=world.fixture.patient_id, user_id=patient_user, status="ACTIVE", created_at=NOW,
                                  created_by=world.fixture.principal.user_id, activated_at=NOW))
    return world, patient_user


def _invalidate(world, factory, encounter, version):
    with factory() as db:
        return world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=version,
                                                 reason_code="WRONG_PATIENT", request_id="arc15c")


def _events(factory):
    with factory() as db:
        return [(e.event_type, e.recipient_scope, e.aggregate_version, dict(e.payload_json))
                for e in db.scalars(select(OutboxEvent).order_by(OutboxEvent.id))]


def _audits(factory, code):
    with factory() as db:
        return [(a.target_type, a.target_public_id, dict(a.metadata_json or {}))
                for a in db.scalars(select(AuditEvent).where(AuditEvent.event_code == code))]


def test_never_started_invalidation_cancels_with_audit_outbox_and_patient_notification(identity_database) -> None:
    world, patient_user = _world(identity_database)
    _appointment, encounter = world.check_in()
    _e, appointment = _invalidate(world, identity_database, encounter, 1)
    assert appointment.status == "CANCELLED"
    events = _events(identity_database)
    assert [(t, s, v) for t, s, v, _p in events] == [("APPOINTMENT_CANCELLED", "PATIENT", appointment.version)]
    assert set(events[0][3]) == {"schema_version", "starts_at", "service_name"}  # no clinical reason in the payload
    audits = _audits(identity_database, "APPOINTMENT_CANCELLED")
    assert audits == [("Appointment", appointment.public_id, {"reason_code": "ENCOUNTER_ENTERED_IN_ERROR"})]
    with identity_database() as db:
        history = list(db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == appointment.id)))
    assert history.count("CANCELLED") == 1
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    with identity_database() as db:
        rows = list(db.scalars(select(Notification)))
    assert [(n.recipient_user_id, n.notification_type, n.title, n.message) for n in rows] == [
        (patient_user, "APPOINTMENT_CANCELLED", "Visita annullata", "Una visita è stata annullata.")]
    assert "WRONG_PATIENT" not in rows[0].message and "WRONG_PATIENT" not in rows[0].title


def test_the_practitioner_who_invalidated_is_not_notified(identity_database) -> None:
    world, _patient_user = _world(identity_database)
    _appointment, encounter = world.check_in()
    _invalidate(world, identity_database, encounter, 1)
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    with identity_database() as db:
        recipients = set(db.scalars(select(Notification.recipient_user_id)))
    assert world.doctor.user_id not in recipients


def test_a_repeated_invalidation_never_duplicates_the_event_or_the_notification(identity_database) -> None:
    world, _patient_user = _world(identity_database)
    _appointment, encounter = world.check_in()
    _invalidate(world, identity_database, encounter, 1)
    # the first invalidation revoked this doctor's relationship (RV-CS CS-C05-06): a repeat is a masked 404, nothing written
    with pytest.raises(ResourceNotFoundError):
        _invalidate(world, identity_database, encounter, 1)
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    OutboxWorker(identity_database, FrozenClock(CHECK_IN_AT)).run_once()
    assert len(_events(identity_database)) == 1
    assert len(_audits(identity_database, "APPOINTMENT_CANCELLED")) == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Notification)) == 1


def test_rollback_of_the_invalidation_leaves_no_cancellation_trail(identity_database, monkeypatch) -> None:
    world, _patient_user = _world(identity_database)
    _appointment, encounter = world.check_in()
    original = world.encounters._audit

    def failing(db, principal, code, *args, **kwargs):
        if code == "ENCOUNTER_ENTERED_IN_ERROR":
            raise RuntimeError("simulated failure before commit")
        return original(db, principal, code, *args, **kwargs)

    monkeypatch.setattr(world.encounters, "_audit", failing)
    with pytest.raises(RuntimeError):
        _invalidate(world, identity_database, encounter, 1)
    assert _events(identity_database) == []
    assert _audits(identity_database, "APPOINTMENT_CANCELLED") == []
    with identity_database() as db:
        from app.v2.appointments.models import Appointment
        assert db.scalar(select(Appointment.status).where(Appointment.public_id == _appointment.public_id)) == "CHECKED_IN"


def test_started_visit_keeps_the_closure_path_and_emits_no_cancellation(identity_database) -> None:
    world, _patient_user = _world(identity_database)
    _appointment, encounter = world.check_in()
    with identity_database() as db:
        world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    _e, appointment = _invalidate(world, identity_database, encounter, 2)
    assert appointment.status == "CHECKED_IN"
    assert [(t, s) for t, s, _v, _p in _events(identity_database)] == [("APPOINTMENT_CLOSURE_REQUIRED", "RECEPTION")]
    assert _audits(identity_database, "APPOINTMENT_CANCELLED") == []
