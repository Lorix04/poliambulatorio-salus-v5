"""C04.1 F61 (+F28): first availability across the sites that offer a service, and no inactive service for the Patient.

`first_available` without a site scans fixed windows (FIRST_SEARCH_WINDOW_DAYS) in date order up to the documented
horizon (FIRST_SEARCH_HORIZON_DAYS) and asks `compute_slots(limit=1)` of every offering site per window: the earliest
slot wins and the cost is bounded by sites x windows. Sites are only those that offer the service (active site, active
practitioner assignment, active template, a compatible active room). The slot is only a proposal: booking still goes
through the normal atomic create. F28: GET /services/{id} gives 404 to the Patient for a non-ACTIVE service.
Synthetic data, guarded test database.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, select, update

from app.v2.identity.errors import InvalidStateError, ResourceNotFoundError
from app.v2.organization.models import HealthcareService, PractitionerService
from app.v2.organization.service import OrganizationService
from app.v2.scheduling.models import AvailabilityTemplate, ScheduleBlock
from app.v2.scheduling.service import SchedulingService
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import services
from tests_v2.test_c04_patient_multisite import world  # noqa: F401  (pytest fixture)

ROME = ZoneInfo("Europe/Rome")


def _first(world, *, practitioner=None, date_to=None, location=None):
    scheduling, _ = services()
    day = world.fixture.local_day
    with world.factory() as db:
        return scheduling.first_available(
            db, world.patient, service_public_id=world.fixture.service_public_id, location_public_id=location,
            date_from=day, date_to=date_to or day + timedelta(days=SchedulingService.FIRST_SEARCH_HORIZON_DAYS - 1),
            practitioner_public_id=practitioner, timezone_name="Europe/Rome")


def _block_site_a_day(world):
    day = world.fixture.local_day
    start = datetime.combine(day, datetime.min.time(), ROME)
    with world.factory.begin() as db:
        for room_id in (world.fixture.room_id, world.fixture.second_room_id):
            db.add(ScheduleBlock(organization_id=world.fixture.organization_id, room_id=room_id, starts_at=start,
                                 ends_at=start + timedelta(days=1), reason="C04.1 F61 site A busy", status="ACTIVE",
                                 created_at=NOW, updated_at=NOW))


def test_the_offering_sites_are_both_sites_and_lose_one_without_an_assignment(world):
    scheduling, _ = services()
    with world.factory() as db:
        sites = scheduling.offering_locations(db, world.patient, world.fixture.service_public_id)
    assert {row.public_id for row in sites} == {world.fixture.location_public_id, world.site_b_public_id}
    with world.factory.begin() as db:
        db.execute(update(PractitionerService).where(PractitionerService.location_id == world.site_b_id).values(status="REVOKED"))
    with world.factory() as db:
        sites = scheduling.offering_locations(db, world.patient, world.fixture.service_public_id)
    assert [row.public_id for row in sites] == [world.fixture.location_public_id]


def test_the_earliest_slot_wins_across_sites(world):
    slot = _first(world)
    assert slot.location_public_id == world.fixture.location_public_id  # site A opens at 08:00
    assert slot.starts_at.astimezone(ROME).hour == 8


def test_a_later_site_wins_when_the_earlier_one_is_full_that_day(world):
    _block_site_a_day(world)
    slot = _first(world)
    assert slot.location_public_id == world.site_b_public_id
    assert slot.starts_at.astimezone(ROME).date() == world.fixture.local_day
    assert slot.starts_at.astimezone(ROME).hour == 14


def test_the_practitioner_preference_is_honoured(world):
    assert _first(world, practitioner=world.fixture.practitioner_public_id) is not None
    assert _first(world, practitioner=uuid4()) is None


def test_no_slot_within_the_horizon_is_none(world):
    with world.factory.begin() as db:
        db.execute(update(AvailabilityTemplate).values(status="INACTIVE"))
    assert _first(world) is None


def test_the_search_span_is_bounded(world):
    day = world.fixture.local_day
    with pytest.raises(InvalidStateError):
        _first(world, date_to=day + timedelta(days=SchedulingService.FIRST_SEARCH_HORIZON_DAYS))


def test_the_query_count_is_bounded_by_sites_and_windows(world):
    with world.factory.begin() as db:
        db.execute(update(AvailabilityTemplate).values(status="INACTIVE"))  # worst case: every window of every site
    scheduling, _ = services()
    statements = []
    day = world.fixture.local_day
    count = lambda *args: statements.append(1)  # noqa: E731
    with world.factory() as db:
        event.listen(db.get_bind(), "before_cursor_execute", count)
        try:
            scheduling.first_available(
                db, world.patient, service_public_id=world.fixture.service_public_id, location_public_id=None,
                date_from=day, date_to=day + timedelta(days=SchedulingService.FIRST_SEARCH_HORIZON_DAYS - 1),
                practitioner_public_id=None, timezone_name="Europe/Rome")
        finally:
            event.remove(db.get_bind(), "before_cursor_execute", count)
    windows = -(-SchedulingService.FIRST_SEARCH_HORIZON_DAYS // SchedulingService.FIRST_SEARCH_WINDOW_DAYS)
    assert len(statements) <= 2 * windows * 12 + 4


def test_f28_an_inactive_service_is_hidden_from_the_patient_on_every_path(world):
    with world.factory.begin() as db:
        db.execute(update(HealthcareService).where(HealthcareService.id == world.fixture.service_id).values(status="INACTIVE"))
    scheduling, _ = services()
    with world.factory() as db:
        with pytest.raises(ResourceNotFoundError):
            OrganizationService.read_service(db, world.patient, world.fixture.service_public_id)
        assert OrganizationService.read_service(db, world.fixture.principal, world.fixture.service_public_id).status == "INACTIVE"
    with world.factory() as db, pytest.raises(ResourceNotFoundError):
        scheduling.offering_locations(db, world.patient, world.fixture.service_public_id)
    with pytest.raises(ResourceNotFoundError):
        _first(world)


def test_http_offering_sites_and_first_availability_without_a_site(world, runtime_settings):
    from fastapi.testclient import TestClient

    from tests_v2.identity_support import PASSWORD
    from tests_v2.test_c04_patient_multisite import PATIENT_EMAIL
    from tests_v2.test_f32_projections import ORIGIN, application

    service = str(world.fixture.service_public_id)
    day = world.fixture.local_day
    with TestClient(application(runtime_settings)) as client:
        assert client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": PATIENT_EMAIL, "password": PASSWORD, "account_context": "PATIENT"}).status_code == 200
        sites = client.get("/api/v2/availability/locations", params={"service_public_id": service})
        assert sites.status_code == 200
        assert {row["public_id"] for row in sites.json()["items"]} == {str(world.fixture.location_public_id), str(world.site_b_public_id)}
        assert set(sites.json()["items"][0]) == {"public_id", "name"}
        first = client.get("/api/v2/availability/first", params={
            "service_public_id": service, "date_from": str(day), "date_to": str(day + timedelta(days=59))})
        assert first.status_code == 200
        body = first.json()
        assert body["data"]["location_public_id"] == str(world.fixture.location_public_id)
        assert body["search"] == {"date_from": str(day), "date_to": str(day + timedelta(days=59)),
                                  "horizon_days": SchedulingService.FIRST_SEARCH_HORIZON_DAYS}
        too_long = client.get("/api/v2/availability/first", params={
            "service_public_id": service, "date_from": str(day), "date_to": str(day + timedelta(days=60))})
        assert too_long.status_code == 409
        assert client.get("/api/v2/availability/locations", params={"service_public_id": str(uuid4())}).status_code == 404
