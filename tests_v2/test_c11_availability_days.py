"""C11 D-FIG-09 / calendar (owner authorization 2026-12-20): GET /api/v2/availability/days.

The month calendar of the Reception booking and of the Patient «Sposta appuntamento» marks the days that have at least one
free slot. One call returns those dates for at most AVAILABLE_DAYS_MAX_RANGE days (the 6 weeks of a month grid); the
server reuses compute_slots, so a marked day is exactly a day where /availability lists slots (same permission
appointment.search, organization and site scope, horizon, past and occupied time excluded). The answer carries dates
only: no times, practitioners or rooms. Synthetic data, guarded test database.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2.identity.errors import InvalidStateError, ResourceNotFoundError
from app.v2.identity.models import UserRole
from app.v2.scheduling.models import ScheduleBlock
from app.v2.scheduling.service import SchedulingService
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.test_appointments import services
from tests_v2.test_c04_patient_multisite import PATIENT_EMAIL, world  # noqa: F401  (pytest fixture)
from tests_v2.test_f32_projections import ORIGIN, application, login

ROME = ZoneInfo("Europe/Rome")
PATH = "/api/v2/availability/days"


def _days(world, principal=None, *, location=None, span=13):
    scheduling, _ = services()
    day = world.fixture.local_day
    with world.factory() as db:
        return scheduling.available_days(
            db, principal or world.patient, service_public_id=world.fixture.service_public_id,
            location_public_id=location or world.fixture.location_public_id, date_from=day, date_to=day + timedelta(days=span),
            practitioner_public_id=None, timezone_name="Europe/Rome")


def _slot_days(world, *, span=13):
    scheduling, _ = services()
    day = world.fixture.local_day
    with world.factory() as db:
        slots = scheduling.compute_slots(
            db, world.patient, service_public_id=world.fixture.service_public_id,
            location_public_id=world.fixture.location_public_id, date_from=day, date_to=day + timedelta(days=span),
            practitioner_public_id=None, timezone_name="Europe/Rome", limit=10000)
    return sorted({slot.starts_at.astimezone(ROME).date() for slot in slots})


def test_the_marked_days_are_exactly_the_days_with_slots(world):
    days = _days(world)
    assert days and days == _slot_days(world)
    assert world.fixture.local_day in days


def test_a_fully_occupied_day_is_not_marked(world):
    day = world.fixture.local_day
    start = datetime.combine(day, datetime.min.time(), ROME)
    with world.factory.begin() as db:
        for room_id in (world.fixture.room_id, world.fixture.second_room_id):
            db.add(ScheduleBlock(organization_id=world.fixture.organization_id, room_id=room_id, starts_at=start,
                                 ends_at=start + timedelta(days=1), reason="C11 days: site A busy", status="ACTIVE",
                                 created_at=NOW, updated_at=NOW))
    days = _days(world)
    assert day not in days and days == _slot_days(world)


def test_the_range_is_at_most_the_six_weeks_of_a_month_grid(world):
    assert SchedulingService.AVAILABLE_DAYS_MAX_RANGE == 42
    assert _days(world, span=41) is not None
    with pytest.raises(InvalidStateError):
        _days(world, span=42)


def test_a_site_bound_staff_member_gets_not_found_for_another_site(world):
    staff_on_a = replace(world.patient, active_role_code="RECEPTION", location_id=world.fixture.location_id)
    assert _days(world, staff_on_a)
    with pytest.raises(ResourceNotFoundError):
        _days(world, staff_on_a, location=world.site_b_public_id)


def test_http_contract_dates_only_and_permission(world, runtime_settings):
    day = world.fixture.local_day
    params = {"service_public_id": str(world.fixture.service_public_id), "location_public_id": str(world.fixture.location_public_id),
              "date_from": str(day), "date_to": str(day + timedelta(days=13))}
    auditor = create_user(world.factory, email="c11.auditor.days@example.com", roles=("AUDITOR",))
    with world.factory.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == auditor)).organization_id = world.fixture.organization_id
    with TestClient(application(runtime_settings)) as client:
        assert client.get(PATH, params=params).status_code == 401
        assert client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": PATIENT_EMAIL, "password": PASSWORD, "account_context": "PATIENT"}).status_code == 200
        response = client.get(PATH, params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        assert set(body) == {"days"}
        assert body["days"] == [str(value) for value in _slot_days(world)]
    with TestClient(application(runtime_settings)) as client:
        login(client, "c11.auditor.days@example.com")
        assert client.get(PATH, params=params).status_code == 403
