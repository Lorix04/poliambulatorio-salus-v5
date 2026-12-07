"""C03.1 S6: server-side queue of visits awaiting administrative closure (ADR-043 D3), today and backlog.

Security review R02 S1: Reception only (403 otherwise); EXISTS predicates applied before count and pagination; a site
filter may narrow the authorized scope, never widen it; bounded date range. Synthetic data, guarded test DB.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError
from app.v2.organization.models import Location
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import book
from tests_v2.test_c031_check_in_rectification import CHECK_IN_AT, World

DAY = date(2026, 8, 31)


def _visit(world, key):
    return book(world.factory, world.fixture, key=key, service=world.appointments).appointment


def _started_and_invalidated(world, appointment):
    _appointment, encounter = world.check_in(appointment)
    with world.factory() as db:
        world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    with world.factory() as db:
        _e, row = world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=2,
                                                    reason_code="WRONG_PATIENT", request_id=None)
    return row


def _queue(world, principal=None, **filters):
    with world.factory() as db:
        rows, total = world.appointments.list(db, principal or world.fixture.principal, page=filters.pop("page", 1),
                                              page_size=filters.pop("page_size", 25), closure_state="TO_CLOSE", **filters)
        return [row.public_id for row in rows], total


@pytest.fixture
def queue_world(identity_database):
    world = World(identity_database)
    first = _started_and_invalidated(world, world.booked)                     # to close
    second = _started_and_invalidated(world, _visit(world, "s6-second"))      # to close, later slot
    closed = _started_and_invalidated(world, _visit(world, "s6-closed"))
    with identity_database() as db:
        world.appointments.close_administratively(db, world.fixture.principal, appointment_public_id=closed.public_id,
                                                  expected_version=closed.version, reason_code="CHIUSA", request_id=None)
    plain = _visit(world, "s6-plain")
    world.check_in(plain)                                                    # CHECKED_IN, not invalidated
    never_started = _visit(world, "s6-never")
    _a, encounter = world.check_in(never_started)
    with identity_database() as db:                                          # invalidated before start: CANCELLED
        world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=1,
                                          reason_code="WRONG_PATIENT", request_id=None)
    rectified = _visit(world, "s6-rectified")
    checked, _e = world.check_in(rectified)
    world.rectify(checked, at=CHECK_IN_AT)                                    # encounter CANCELLED, appointment BOOKED
    world.to_close = [first.public_id, second.public_id]
    return world


def test_queue_lists_only_unclosed_invalidated_started_visits_in_chronological_order(queue_world) -> None:
    ids, total = _queue(queue_world, local_date=DAY)
    assert (ids, total) == (queue_world.to_close, 2)


def test_queue_total_is_computed_before_pagination(queue_world) -> None:
    assert _queue(queue_world, local_date=DAY, page_size=1) == ([queue_world.to_close[0]], 2)
    assert _queue(queue_world, local_date=DAY, page=2, page_size=1) == ([queue_world.to_close[1]], 2)


def test_backlog_range_is_inclusive_in_rome_days_and_bounded(queue_world) -> None:
    assert _queue(queue_world, date_from=date(2026, 8, 1), date_to=date(2026, 8, 30)) == ([], 0)
    assert _queue(queue_world, date_from=date(2026, 8, 1), date_to=DAY)[1] == 2


@pytest.mark.parametrize("role", ["PATIENT", "HEALTH_MANAGER", "DOCTOR", "NURSE", "AUDITOR", "SYSADMIN"])
def test_closure_state_filter_is_reception_only(queue_world, role) -> None:
    with pytest.raises(ForbiddenError):
        _queue(queue_world, principal=replace(queue_world.fixture.principal, active_role_code=role), local_date=DAY)


def test_site_filter_narrows_but_never_widens_the_authorized_scope(queue_world, identity_database) -> None:
    world = queue_world
    with identity_database.begin() as db:
        other = Location(organization_id=world.fixture.organization_id, code="MI2", name="Milano 2", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        other_public_id, other_id = other.public_id, other.id
    own = world.fixture.location_public_id
    assert _queue(world, local_date=DAY, location_public_id=own)[1] == 2
    # a site-bound Reception asking for another site gets nothing (not the other site's queue)
    assert _queue(world, local_date=DAY, location_public_id=other_public_id) == ([], 0)
    # a Reception bound to the other site does not see this site's queue, with or without the filter
    elsewhere = replace(world.fixture.principal, location_id=other_id)
    assert _queue(world, principal=elsewhere, local_date=DAY) == ([], 0)
    assert _queue(world, principal=elsewhere, local_date=DAY, location_public_id=own) == ([], 0)
    # an organization-wide Reception may narrow to one site
    org_wide = replace(world.fixture.principal, location_id=None)
    assert _queue(world, principal=org_wide, local_date=DAY, location_public_id=other_public_id) == ([], 0)
    assert _queue(world, principal=org_wide, local_date=DAY, location_public_id=own)[1] == 2


def test_unknown_or_foreign_site_filter_is_not_found(queue_world) -> None:
    from uuid import uuid4
    with pytest.raises(ResourceNotFoundError):
        _queue(queue_world, local_date=DAY, location_public_id=uuid4())


# ------------------------------------------------------------------------------------------------ HTTP contract

def test_http_queue_contract(queue_world, identity_database, runtime_settings) -> None:
    """The queue is served by the Reception agenda projection (patient name and date of birth, no per-row reads)."""
    from tests_v2.test_f32_projections import application, login
    world = queue_world
    agenda = "/api/v2/appointments/agenda"
    with TestClient(application(runtime_settings, world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        ok = client.get(agenda, params={"closure_state": "TO_CLOSE", "local_date": "2026-08-31", "page_size": 1})
        assert ok.status_code == 200
        assert (ok.json()["total"], [item["public_id"] for item in ok.json()["items"]]) == (2, [str(world.to_close[0])])
        item = ok.json()["items"][0]
        assert set(item["patient"]) == {"first_name", "last_name", "date_of_birth"} and item["clinical_access_invalidated"] is True
        backlog = client.get(agenda, params={"closure_state": "TO_CLOSE", "date_from": "2026-08-01", "date_to": "2026-08-31",
                                             "location_public_id": str(world.fixture.location_public_id)})
        assert backlog.status_code == 200 and backlog.json()["total"] == 2
        assert client.get(agenda, params={"closure_state": "TO_CLOSE"}).status_code == 422  # a day or a range is required
        for params in ({"closure_state": "CLOSED", "local_date": "2026-08-31"},
                       {"closure_state": "TO_CLOSE", "date_from": "2026-08-31", "date_to": "2026-08-01"},
                       {"closure_state": "TO_CLOSE", "date_from": "2025-08-01", "date_to": "2026-08-31"},
                       {"closure_state": "TO_CLOSE", "date_from": "2026-08-01"},
                       {"closure_state": "TO_CLOSE", "local_date": "2026-08-31", "date_from": "2026-08-01", "date_to": "2026-08-31"}):
            assert client.get(agenda, params=params).status_code == 422, params


def test_http_range_bound_is_date_to_minus_date_from_at_most_366_days(queue_world, runtime_settings) -> None:
    """Independent review C031-R4: the bound is on the difference date_to - date_from (366 days -> 200, 367 -> 422);
    the dashboard counter asks exactly today-366 .. today."""
    from tests_v2.test_f32_projections import application, login
    agenda = "/api/v2/appointments/agenda"
    with TestClient(application(runtime_settings, queue_world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        edge = client.get(agenda, params={"closure_state": "TO_CLOSE", "date_from": "2025-08-30", "date_to": "2026-08-31"})
        assert (date(2026, 8, 31) - date(2025, 8, 30)).days == 366 and edge.status_code == 200 and edge.json()["total"] == 2
        over = client.get(agenda, params={"closure_state": "TO_CLOSE", "date_from": "2025-08-29", "date_to": "2026-08-31"})
        assert over.status_code == 422
