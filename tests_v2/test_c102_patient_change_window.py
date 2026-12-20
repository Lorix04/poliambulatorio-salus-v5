"""C10.2 A (D-C101-01 option B): the server clock alone decides the Patient 24-hour change window.

The window is open while starts_at - now >= 24 effective hours (UTC instants, no rounding, no tolerance). The read model
(GET /appointments/{id} for the PATIENT role) exposes the same rule the commands enforce, evaluated with the injected clock,
so the browser never needs its own clock. The ETag stays version-only: a re-read after the threshold reports the new
outcome with the same ETag and version.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.main import create_app
from tests_v2.identity_support import NOW, PASSWORD
from tests_v2.mfa_support import StepClock
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _login, _prepare

DAY = timedelta(hours=24)
RESIDUALS = {"24h-1s": DAY - timedelta(seconds=1), "24h": DAY, "24h+1s": DAY + timedelta(seconds=1)}


def _activated_app(factory, settings):
    """Same invitation/activation flow as test_patient_portal._invite_and_activate, on a settable clock."""
    fixture = _prepare(factory)
    clock = StepClock(NOW)
    delivery = InMemoryIdentityDelivery()
    app = create_app(settings.model_copy(update={"trusted_origins": "http://testserver"}), clock=clock, identity_delivery=delivery)
    with TestClient(app) as reception:
        context = _login(reception, "reception.scheduling@example.com")
        invited = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
                                 headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]}, json={"reason_code": "PORTAL_REQUEST"})
        assert invited.status_code == 202, invited.text
    with TestClient(app) as anonymous:
        activated = anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                                   json={"token": delivery.deliveries[-1].token, "new_password": PASSWORD})
        assert activated.status_code == 204, activated.text
    return fixture, clock, app


def _slots(client, fixture):
    response = client.get("/api/v2/availability", params={
        "service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
        "date_from": str(fixture.local_day), "date_to": str(fixture.local_day)})
    assert response.status_code == 200, response.text
    unique, seen = [], set()
    for slot in response.json()["items"]:
        if slot["starts_at"] not in seen:
            seen.add(slot["starts_at"]); unique.append(slot)
    return unique


def _book(client, context, fixture, slot, key):
    created = client.post("/api/v2/appointments", headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "Idempotency-Key": key},
                          json={"service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
                                "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]})
    assert created.status_code == 201, created.text
    return created.json()["data"]


def _booked(factory, settings, count):
    fixture, clock, app = _activated_app(factory, settings)
    client = TestClient(app)
    client.__enter__()
    context = _login(client, PATIENT_EMAIL)
    rows = []
    for index in range(count):              # re-read availability after each booking: neighbouring slots overlap
        slots = _slots(client, fixture)
        assert len(slots) >= 2, len(slots)
        rows.append(_book(client, context, fixture, slots[0], f"c102-window-{index}"))
    return fixture, clock, client, rows


def _state(factory, public_id):
    with factory() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == public_id))
        events = db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == row.id)).all()
        return row.status, row.version, row.starts_at, list(events)


def _at(clock, client, instant):
    clock.instant = instant
    return _login(client, PATIENT_EMAIL)       # a fresh session at the new server instant (idle limits are server time too)


@pytest.mark.parametrize("label", list(RESIDUALS))
def test_patient_detail_reports_the_server_window_at_the_threshold(identity_database, runtime_settings, label):
    _fixture, clock, client, [row] = _booked(identity_database, runtime_settings, 1)
    try:
        starts = datetime.fromisoformat(row["starts_at"])
        _at(clock, client, starts - RESIDUALS[label])
        detail = client.get(f"/api/v2/appointments/{row['public_id']}")
        assert detail.status_code == 200, detail.text
        window = detail.json()["data"]["patient_change_window"]
        assert window == {"open": label != "24h-1s", "closes_at": (starts - DAY).isoformat(), "evaluated_at": clock.instant.isoformat()}
        assert detail.headers["etag"].endswith(f':{row["version"]}"'), detail.headers["etag"]
    finally:
        client.__exit__(None, None, None)


def test_one_microsecond_inside_the_window_is_closed(identity_database, runtime_settings):
    _fixture, clock, client, [row] = _booked(identity_database, runtime_settings, 1)
    try:
        starts = datetime.fromisoformat(row["starts_at"])
        _at(clock, client, starts - DAY + timedelta(microseconds=1))
        assert client.get(f"/api/v2/appointments/{row['public_id']}").json()["data"]["patient_change_window"]["open"] is False
    finally:
        client.__exit__(None, None, None)


def test_a_reread_after_the_threshold_reports_the_new_outcome_with_the_same_version(identity_database, runtime_settings):
    _fixture, clock, client, [row] = _booked(identity_database, runtime_settings, 1)
    try:
        starts = datetime.fromisoformat(row["starts_at"])
        _at(clock, client, starts - DAY - timedelta(seconds=1))
        before = client.get(f"/api/v2/appointments/{row['public_id']}")
        clock.advance(seconds=2)                       # same session: two seconds of server time, no write in between
        after = client.get(f"/api/v2/appointments/{row['public_id']}")
        assert before.status_code == after.status_code == 200
        assert before.json()["data"]["patient_change_window"]["open"] is True
        assert after.json()["data"]["patient_change_window"]["open"] is False
        assert before.headers["etag"] == after.headers["etag"]
        assert before.json()["data"]["version"] == after.json()["data"]["version"] == row["version"]
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize("operation", ["cancel", "reschedule"])
def test_read_and_write_apply_the_same_rule(identity_database, runtime_settings, operation):
    fixture, clock, client, rows = _booked(identity_database, runtime_settings, 3)
    try:
        for (label, residual), row in zip(RESIDUALS.items(), sorted(rows, key=lambda item: item["starts_at"])):
            starts = datetime.fromisoformat(row["starts_at"])
            context = _at(clock, client, starts - residual)
            detail = client.get(f"/api/v2/appointments/{row['public_id']}")
            expected_open = label != "24h-1s"
            assert detail.json()["data"]["patient_change_window"]["open"] is expected_open, label
            headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": detail.headers["etag"]}
            before = _state(identity_database, row["public_id"])
            if operation == "cancel":
                result = client.post(f"/api/v2/appointments/{row['public_id']}/cancel", headers=headers, json={"reason_code": "PATIENT_REQUEST"})
            else:
                target = next(slot for slot in _slots(client, fixture) if slot["starts_at"] not in {item["starts_at"] for item in rows})
                result = client.post(f"/api/v2/appointments/{row['public_id']}/reschedule", headers=headers, json={
                    "starts_at": target["starts_at"], "practitioner_public_id": target["practitioner_public_id"], "reason_code": "PATIENT_REQUEST"})
            if expected_open:
                assert result.status_code == 200, (label, result.text)
                status, version, _starts, events = _state(identity_database, row["public_id"])
                assert version == before[1] + 1 and events[-1] == ("CANCELLED" if operation == "cancel" else "RESCHEDULED"), (label, events)
            else:
                assert (result.status_code, result.json()["code"]) == (409, "BOOKING_WINDOW_CLOSED"), label
                assert _state(identity_database, row["public_id"]) == before, label      # nothing written
    finally:
        client.__exit__(None, None, None)


def test_other_states_carry_no_window_and_staff_never_see_it(identity_database, runtime_settings):
    _fixture, clock, client, [row] = _booked(identity_database, runtime_settings, 1)
    try:
        starts = datetime.fromisoformat(row["starts_at"])
        context = _at(clock, client, starts - DAY - timedelta(hours=1))
        current = client.get(f"/api/v2/appointments/{row['public_id']}")
        cancelled = client.post(f"/api/v2/appointments/{row['public_id']}/cancel", json={"reason_code": "PATIENT_REQUEST"},
                                headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": current.headers["etag"]})
        assert cancelled.status_code == 200 and cancelled.json()["data"]["patient_change_window"] is None
        assert client.get(f"/api/v2/appointments/{row['public_id']}").json()["data"]["patient_change_window"] is None
        _login(client, "reception.scheduling@example.com")
        assert "patient_change_window" not in client.get(f"/api/v2/appointments/{row['public_id']}").json()["data"]
    finally:
        client.__exit__(None, None, None)


ROME_DST = [
    # (visit start, server instant, open?) — 24 effective hours, not «same local time on the previous day».
    ("2027-03-28T10:00:00+02:00", "2027-03-27T09:00:00+01:00", True),    # spring forward: exactly 24 h (08:00Z)
    ("2027-03-28T10:00:00+02:00", "2027-03-27T09:00:01+01:00", False),
    ("2027-03-28T10:00:00+02:00", "2027-03-27T09:30:00+01:00", False),   # a calendar rule (10:00 previous day) would say open
    ("2026-10-25T10:00:00+01:00", "2026-10-24T11:00:00+02:00", True),    # fall back: exactly 24 h (09:00Z)
    ("2026-10-25T10:00:00+01:00", "2026-10-24T10:30:00+02:00", True),    # a calendar rule (10:00 previous day) would say closed
    ("2026-10-25T10:00:00+01:00", "2026-10-24T11:00:01+02:00", False),
    ("2026-12-21T00:10:00+01:00", "2026-12-20T00:10:00+01:00", True),    # day change at local midnight
    ("2026-12-21T00:10:00+01:00", "2026-12-20T00:10:00.000001+01:00", False),
]


@pytest.mark.parametrize(("starts", "now", "expected"), ROME_DST)
def test_the_rule_counts_effective_hours_across_dst_and_day_changes(starts, now, expected):
    from app.v2.appointments.service import patient_change_open

    assert patient_change_open(datetime.fromisoformat(starts), datetime.fromisoformat(now)) is expected
    assert patient_change_open(datetime.fromisoformat(starts).astimezone(timezone.utc), datetime.fromisoformat(now).astimezone(timezone.utc)) is expected



@pytest.mark.parametrize(("starts", "now", "expected"), ROME_DST)
def test_the_rule_holds_with_a_named_zone(starts, now, expected):
    """Review F5: psycopg may return timestamptz with a named zone; two datetimes with the same tzinfo subtract on the wall
    clock in Python, so the rule must compare UTC instants."""
    from zoneinfo import ZoneInfo
    from app.v2.appointments.service import patient_change_open

    rome = ZoneInfo("Europe/Rome")
    assert patient_change_open(datetime.fromisoformat(starts).astimezone(rome), datetime.fromisoformat(now).astimezone(rome)) is expected


@pytest.mark.parametrize("starts", sorted({row[0] for row in ROME_DST}))
def test_closes_at_is_the_utc_instant_24_effective_hours_before(starts):
    """Review F5: `closes_at` is the last open instant, 24 effective hours before the start, expressed in UTC."""
    from zoneinfo import ZoneInfo
    from app.v2.appointments.service import patient_change_closes_at, patient_change_open

    start = datetime.fromisoformat(starts).astimezone(ZoneInfo("Europe/Rome"))
    closes = patient_change_closes_at(start)
    assert closes.utcoffset() == timedelta(0) and start.astimezone(timezone.utc) - closes == timedelta(hours=24)
    assert patient_change_open(start, closes) is True
    assert patient_change_open(start, closes + timedelta(microseconds=1)) is False
