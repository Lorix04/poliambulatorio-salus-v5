"""C03.1 F15 (C03 missing-features alternative C): rescheduling a BOOKED visit after its start time is allowed only with a
dedicated reason from a closed list, enforced server-side; never an automatic no-show; visible in the staff-only
administrative history of the appointment. Synthetic data, guarded test DB.

Fixture visit: Mon 31 Aug 2026 08:00 Europe/Rome (06:00Z); availability Mondays 08:00-12:00 Rome.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.identity.errors import (
    InvalidStateError,
    PreconditionFailedError,
    RescheduleReasonRequiredError,
)
from app.v2.identity.models import AuditEvent
from tests_v2.test_c031_check_in_rectification import World

AFTER_START = datetime(2026, 8, 31, 6, 20, tzinfo=timezone.utc)        # 08:20 Rome, visit started at 08:00
AFTER_THRESHOLD = datetime(2026, 8, 31, 6, 40, tzinfo=timezone.utc)    # 08:40 Rome, beyond start + 15 min
BEFORE_START = datetime(2026, 8, 31, 5, 0, tzinfo=timezone.utc)        # 07:00 Rome
NEXT_MONDAY = date(2026, 9, 7)


def _slot(world, day):
    with world.factory() as db:
        slot = world.appointments.scheduling.first_available(
            db, world.fixture.principal, service_public_id=world.fixture.service_public_id,
            location_public_id=world.fixture.location_public_id, date_from=day, date_to=day,
            practitioner_public_id=world.fixture.practitioner_public_id, timezone_name="Europe/Rome")
    assert slot is not None
    return slot


def _reschedule(world, reason, *, at=AFTER_START, day=date(2026, 8, 31), version=1, principal=None):
    world.clock.instant = at
    slot = _slot(world, day)
    with world.factory() as db:
        return world.appointments.reschedule(
            db, principal or world.fixture.principal, appointment_public_id=world.booked.public_id, expected_version=version,
            starts_at=slot.starts_at, practitioner_public_id=world.fixture.practitioner_public_id, slot_id=slot.slot_id,
            reason_code=reason, timezone_name="Europe/Rome", request_id="c031-f15")


def _row(world):
    with world.factory() as db:
        return db.get(Appointment, world.booked.id)


def test_after_start_a_generic_reason_is_refused_without_effects(identity_database) -> None:
    world = World(identity_database)
    with pytest.raises(RescheduleReasonRequiredError):
        _reschedule(world, "PATIENT_REQUEST")
    row = _row(world)
    assert (row.status, row.version, row.starts_at) == ("BOOKED", 1, world.booked.starts_at)


@pytest.mark.parametrize("reason", ["LATE_ARRIVAL", "PATIENT_REQUEST_AFTER_START", "ORGANIZATIONAL_DELAY"])
def test_after_start_a_dedicated_reason_moves_the_visit_with_history_and_audit(identity_database, reason) -> None:
    world = World(identity_database)
    moved = _reschedule(world, reason)
    assert (moved.status, moved.version) == ("BOOKED", 2) and moved.starts_at > AFTER_START
    with identity_database() as db:
        history = db.scalar(select(AppointmentHistory).where(AppointmentHistory.appointment_id == world.booked.id,
                                                             AppointmentHistory.event_code == "RESCHEDULED"))
        assert history.reason_code == reason
        assert history.before_json["starts_at"] == world.booked.starts_at.isoformat()
        audit = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "APPOINTMENT_RESCHEDULED",
                                                   AuditEvent.target_public_id == world.booked.public_id))
        assert audit.metadata_json == {"reason_code": reason}


def test_before_start_any_reason_is_still_accepted(identity_database) -> None:
    world = World(identity_database)
    assert _reschedule(world, "Richiesta telefonica", at=BEFORE_START).version == 2


def test_rescheduling_after_start_is_never_an_automatic_no_show(identity_database) -> None:
    world = World(identity_database)
    world.clock.instant = AFTER_THRESHOLD
    assert _row(world).status == "BOOKED"  # nothing changes by itself after start + 15 min
    moved = _reschedule(world, "LATE_ARRIVAL", at=AFTER_THRESHOLD)
    with identity_database() as db, pytest.raises(InvalidStateError):  # the new time has not passed: no no-show
        world.appointments.mark_no_show(db, world.fixture.principal, appointment_public_id=moved.public_id,
                                        expected_version=moved.version, reason_code="NO_SHOW", request_id=None)
    with identity_database() as db:
        events = list(db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == moved.id)
                                 .order_by(AppointmentHistory.sequence)))
    assert events == ["BOOKED", "RESCHEDULED"]


def test_day_change_moves_the_visit_between_rome_agenda_days(identity_database) -> None:
    world = World(identity_database)
    moved = _reschedule(world, "LATE_ARRIVAL", day=NEXT_MONDAY)
    assert moved.starts_at.astimezone(ZoneInfo("Europe/Rome")).date() == NEXT_MONDAY
    with identity_database() as db:
        old_day, old_total = world.appointments.list(db, world.fixture.principal, page=1, page_size=25, local_date=date(2026, 8, 31))
        new_day, _new_total = world.appointments.list(db, world.fixture.principal, page=1, page_size=25, local_date=NEXT_MONDAY)
    assert (old_total, [r.public_id for r in new_day]) == (0, [world.booked.public_id])
    assert not [r for r in old_day if r.status == "NO_SHOW"]


def test_stale_version_after_start_is_a_precondition_failure(identity_database) -> None:
    world = World(identity_database)
    _reschedule(world, "LATE_ARRIVAL")
    with pytest.raises(PreconditionFailedError):
        _reschedule(world, "LATE_ARRIVAL", version=1)


# ------------------------------------------------------------------------------------------- administrative history

def test_staff_detail_exposes_the_administrative_history_and_the_patient_does_not(identity_database, runtime_settings) -> None:
    from tests_v2.test_f32_projections import application, login
    world = World(identity_database)
    first = _reschedule(world, "Richiesta telefonica", at=BEFORE_START)
    _reschedule(world, "LATE_ARRIVAL", at=first.starts_at + timedelta(minutes=5), version=2)  # after the moved start
    with TestClient(application(runtime_settings, world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        data = client.get(f"/api/v2/appointments/{world.booked.public_id}").json()["data"]
    history = data["administrative_history"]
    assert [(h["event_code"], h["reason_code"], h["after_start"]) for h in history] == [
        ("BOOKED", None, False), ("RESCHEDULED", "Richiesta telefonica", False), ("RESCHEDULED", "LATE_ARRIVAL", True)]
    assert history[2]["before_starts_at"] < history[2]["occurred_at"] < history[2]["after_starts_at"]
    assert set(history[0]) == {"sequence", "event_code", "occurred_at", "reason_code", "before_starts_at", "after_starts_at", "after_start"}
    from dataclasses import replace
    from app.v2.appointments.api import _detail
    with identity_database() as db:
        patient_view = _detail(db, db.get(Appointment, world.booked.id), replace(world.fixture.principal, active_role_code="PATIENT"),
                               world.appointments)
    assert "administrative_history" not in patient_view and "administratively_closed_at" not in patient_view


def test_history_hides_the_clinical_reason_of_an_invalidation_cancel(identity_database) -> None:
    from app.v2.appointments.api import _administrative_history
    world = World(identity_database)
    _appointment, encounter = world.check_in()
    with identity_database() as db:
        world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=1,
                                          reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        history = _administrative_history(db, db.get(Appointment, world.booked.id))
    assert [(h["event_code"], h["reason_code"]) for h in history] == [("BOOKED", None), ("CHECKED_IN", None), ("CANCELLED", None)]


def test_http_reason_required_contract(identity_database, runtime_settings) -> None:
    from tests_v2.test_f32_projections import ORIGIN, application, login
    world = World(identity_database)
    world.clock.instant = AFTER_START
    slot = _slot(world, date(2026, 8, 31))
    with TestClient(application(runtime_settings, world.clock)) as client:
        context = login(client, "reception.scheduling@example.com")
        path = f"/api/v2/appointments/{world.booked.public_id}"
        etag = client.get(path).headers["ETag"]
        body = {"starts_at": slot.starts_at.isoformat(), "slot_id": slot.slot_id, "reason_code": "PATIENT_REQUEST",
                "practitioner_public_id": str(world.fixture.practitioner_public_id)}
        refused = client.post(path + "/reschedule", json=body, headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag})
        assert (refused.status_code, refused.json()["code"]) == (422, "RESCHEDULE_REASON_REQUIRED")
        accepted = client.post(path + "/reschedule", json={**body, "reason_code": "LATE_ARRIVAL"},
                               headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag})
        assert accepted.status_code == 200


# ------------------------------------------------------------------------------------------------ concurrency (§3)

def _pause_first_locker(monkeypatch, service):
    """The first command that locks the appointment row pauses while holding the lock; the other one must wait."""
    import threading
    locked, release, first = threading.Event(), threading.Event(), [True]
    original = service._locked_appointment

    def paused(*args, **kwargs):
        row = original(*args, **kwargs)
        if first:
            first.pop()
            locked.set()
            release.wait(10)
        return row

    monkeypatch.setattr(service, "_locked_appointment", paused)
    return locked, release


@pytest.mark.parametrize("first", ["reschedule", "no_show"])
def test_reschedule_after_start_racing_with_no_show_has_exactly_one_winner(identity_database, monkeypatch, first) -> None:
    import threading
    import time
    from tests_v2.test_c031_check_in_rectification import REJECTED
    world = World(identity_database)
    world.clock.instant = AFTER_THRESHOLD
    slot = _slot(world, date(2026, 8, 31))
    locked, release = _pause_first_locker(monkeypatch, world.appointments)
    results = {}

    def run(name, call):
        def target():
            try:
                with identity_database() as db:
                    call(db)
                results[name] = "ok"
            except REJECTED as exc:
                results[name] = type(exc).__name__
        return target

    reschedule = run("reschedule", lambda db: world.appointments.reschedule(
        db, world.fixture.principal, appointment_public_id=world.booked.public_id, expected_version=1, starts_at=slot.starts_at,
        practitioner_public_id=world.fixture.practitioner_public_id, slot_id=slot.slot_id, reason_code="LATE_ARRIVAL",
        timezone_name="Europe/Rome", request_id=None))
    no_show = run("no_show", lambda db: world.appointments.mark_no_show(
        db, world.fixture.principal, appointment_public_id=world.booked.public_id, expected_version=1,
        reason_code="NO_SHOW", request_id=None))
    ordered = (reschedule, no_show) if first == "reschedule" else (no_show, reschedule)
    t1 = threading.Thread(target=ordered[0]); t1.start()
    assert locked.wait(10)
    t2 = threading.Thread(target=ordered[1]); t2.start()
    time.sleep(1.0)
    release.set()
    t1.join(20); t2.join(20)
    assert results[first] == "ok" and results["no_show" if first == "reschedule" else "reschedule"] == "PreconditionFailedError"
    with identity_database() as db:
        events = list(db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == world.booked.id)
                                 .order_by(AppointmentHistory.sequence)))
        status = db.get(Appointment, world.booked.id).status
    assert events == ["BOOKED", "RESCHEDULED" if first == "reschedule" else "NO_SHOW"]
    assert status == ("BOOKED" if first == "reschedule" else "NO_SHOW")
