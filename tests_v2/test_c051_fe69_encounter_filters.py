"""C05.1 FE-69: server-side worklist filters on GET /encounters (date, status, site), real pagination, stable order.

Contract (api-contracts.md, C05.1): optional query parameters
- local_date=YYYY-MM-DD: encounters whose appointment starts on that local day (organization timezone, Europe/Rome:
  [00:00, 24:00) local, DST-aware);
- status=PLANNED&status=IN_PROGRESS…: encounter statuses (closed list, 422 otherwise);
- location_public_id: narrows to one site (never widens the caller's site scope; an unknown or foreign site gives an
  empty page, not an existence oracle);
- order=created (default, unchanged for existing callers such as the Nurse worklist) | starts_at | -starts_at, always
  with public_id as tie-breaker.
Authorization filters (organization, site, relationship / assignment) are applied BEFORE counting and paginating.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import CareRelationship, Encounter
from app.v2.identity.delivery import InMemoryIdentityDelivery
from tests_v2.l2_support import other_location
from tests_v2.test_encounters import checked_in
from tests_v2.test_patient_portal import ORIGIN, _app, _login

DAY = date(2026, 8, 31)  # the scheduling fixture day (CEST, UTC+2)


def _clone(db, row, **overrides):
    cls = type(row)
    data = {c.key: getattr(row, c.key) for c in cls.__mapper__.column_attrs if c.key not in ("id", "public_id")}
    data.update(overrides)
    copy = cls(**data); db.add(copy); db.flush(); return copy


def _add(factory, base, starts_utc, status="PLANNED", *, practitioner_id=None, location_id=None, relationship=True):
    appointment, encounter, relationship_row = base
    with factory.begin() as db:
        a, e, r = db.get(Appointment, appointment), db.get(Encounter, encounter), db.get(CareRelationship, relationship_row)
        duration = a.ends_at - a.starts_at
        extra = {} if practitioner_id is None else {"practitioner_id": practitioner_id}
        site = {} if location_id is None else {"location_id": location_id}
        na = _clone(db, a, starts_at=starts_utc, ends_at=starts_utc + duration, occupancy_starts_at=starts_utc,
                    occupancy_ends_at=starts_utc + duration, status="FULFILLED" if status == "COMPLETED" else "CHECKED_IN", **extra, **site)
        ne = _clone(db, e, appointment_id=na.id, status=status, started_at=starts_utc if status != "PLANNED" else None,
                    completed_at=starts_utc + duration if status == "COMPLETED" else None,
                    **({} if practitioner_id is None else {"responsible_practitioner_id": practitioner_id}), **site)
        if relationship:
            _clone(db, r, appointment_id=na.id, encounter_id=ne.id, **({} if practitioner_id is None else {"practitioner_id": practitioner_id}))
        return ne.public_id


def _world(factory):
    fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(factory)
    with factory() as db:
        rel = db.scalar(select(CareRelationship.id).where(CareRelationship.encounter_id == encounter.id))
    base = (appointment.id, encounter.id, rel)
    return fixture, doctor, encounters, base, encounter, appointment


def _list(encounters, factory, doctor, **filters):
    with factory() as db:
        rows, total = encounters.list(db, doctor, timezone_name="Europe/Rome", **{"page": 1, "page_size": 100, **filters})
        return [row.public_id for row in rows], total


def test_local_date_uses_the_rome_day_boundaries(identity_database) -> None:
    _f, doctor, encounters, base, encounter, _a = _world(identity_database)
    late_same_day = _add(identity_database, base, datetime(2026, 8, 31, 21, 30, tzinfo=timezone.utc))   # 23:30 Rome
    next_day = _add(identity_database, base, datetime(2026, 8, 31, 22, 15, tzinfo=timezone.utc))        # 00:15 Rome +1
    previous_day = _add(identity_database, base, datetime(2026, 8, 30, 21, 45, tzinfo=timezone.utc))    # 23:45 Rome -1
    ids, total = _list(encounters, identity_database, doctor, local_date=DAY)
    assert set(ids) == {encounter.public_id, late_same_day} and total == 2
    assert next_day not in ids and previous_day not in ids
    ids_next, _ = _list(encounters, identity_database, doctor, local_date=DAY + timedelta(days=1))
    assert ids_next == [next_day]


def test_status_filter_and_counts(identity_database) -> None:
    _f, doctor, encounters, base, encounter, _a = _world(identity_database)
    done = _add(identity_database, base, datetime(2026, 8, 31, 9, 0, tzinfo=timezone.utc), "COMPLETED")
    running = _add(identity_database, base, datetime(2026, 8, 31, 10, 0, tzinfo=timezone.utc), "IN_PROGRESS")
    ids, total = _list(encounters, identity_database, doctor, local_date=DAY, statuses=("PLANNED", "IN_PROGRESS"))
    assert set(ids) == {encounter.public_id, running} and total == 2
    ids, total = _list(encounters, identity_database, doctor, statuses=("COMPLETED",))
    assert ids == [done] and total == 1


def test_pagination_is_stable_and_ordered_by_start_then_public_id(identity_database) -> None:
    _f, doctor, encounters, base, encounter, appointment = _world(identity_database)
    same = datetime(2026, 8, 31, 12, 0, tzinfo=timezone.utc)
    # one practitioner cannot hold overlapping active appointments (GiST exclusion), so starts are distinct here; the
    # public_id tie-breaker only matters for equal starts (different practitioners), covered by the -starts_at reversal
    added = [_add(identity_database, base, same + timedelta(minutes=45 * ((i * 5) % 7))) for i in range(7)]
    with identity_database() as db:
        expected = [row.public_id for row in db.scalars(
            select(Encounter).join(Appointment, Appointment.id == Encounter.appointment_id)
            .where(Encounter.public_id.in_(added + [encounter.public_id])).order_by(Appointment.starts_at, Encounter.public_id))]
    pages = []
    for page in (1, 2, 3):
        with identity_database() as db:
            rows, total = encounters.list(db, doctor, page=page, page_size=3, local_date=DAY, order="starts_at", timezone_name="Europe/Rome")
        assert total == 8
        pages.extend(row.public_id for row in rows)
    assert pages == expected
    with identity_database() as db:
        rows, _ = encounters.list(db, doctor, page=1, page_size=100, local_date=DAY, order="-starts_at", timezone_name="Europe/Rome")
    assert [row.public_id for row in rows] == list(reversed(expected))


def test_authorization_is_applied_before_counting(identity_database) -> None:
    from tests_v2.l2_support import second_doctor
    fixture, doctor, encounters, base, encounter, _a = _world(identity_database)
    _other, other_practitioner = second_doctor(identity_database, fixture, email="doc.fe69@example.com", code="FE69", location_id=fixture.location_id)
    foreign = _add(identity_database, base, datetime(2026, 8, 31, 11, 0, tzinfo=timezone.utc), practitioner_id=other_practitioner)
    unrelated = _add(identity_database, base, datetime(2026, 8, 31, 11, 30, tzinfo=timezone.utc), relationship=False)
    ids, total = _list(encounters, identity_database, doctor, local_date=DAY, statuses=("PLANNED",))
    assert ids == [encounter.public_id] and total == 1
    assert foreign not in ids and unrelated not in ids


def test_site_filter_narrows_and_never_widens(identity_database) -> None:
    fixture, doctor, encounters, base, encounter, _a = _world(identity_database)
    _site_id, site_public_id = other_location(identity_database, fixture.organization_id, "FE69-SITE")
    with identity_database() as db:
        from app.v2.organization.models import Location
        own_public_id = db.scalar(select(Location.public_id).where(Location.id == fixture.location_id))
    ids, total = _list(encounters, identity_database, doctor, location_public_id=own_public_id)
    assert ids == [encounter.public_id] and total == 1
    ids, total = _list(encounters, identity_database, doctor, location_public_id=site_public_id)
    assert ids == [] and total == 0
    ids, total = _list(encounters, identity_database, doctor, location_public_id=__import__("uuid").uuid4())
    assert ids == [] and total == 0


# Review C051-S1: dates at the edge of the calendar overflowed into a 500 (now a 422 like any invalid filter).
@pytest.mark.parametrize("query", ["local_date=31-08-2026", "status=DONE", "order=random", "page_size=101",
                                   "local_date=9999-12-31", "local_date=0001-01-01"])
def test_invalid_filters_are_validation_errors(identity_database, runtime_settings, query) -> None:
    _f, _d, encounters, _b, _e, _a = _world(identity_database)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    with TestClient(app) as client:
        _login(client, "doctor.encounter@example.com")
        assert client.get(f"/api/v2/encounters?{query}").status_code == 422


def test_api_filters_return_one_page_for_today(identity_database, runtime_settings) -> None:
    _f, _d, encounters, base, encounter, _a = _world(identity_database)
    _add(identity_database, base, datetime(2026, 8, 30, 9, 0, tzinfo=timezone.utc), "COMPLETED")
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    with TestClient(app) as client:
        _login(client, "doctor.encounter@example.com")
        response = client.get("/api/v2/encounters?local_date=2026-08-31&status=PLANNED&status=IN_PROGRESS&order=starts_at&page_size=25")
        legacy = client.get("/api/v2/encounters?page_size=100")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == 1 and [row["public_id"] for row in body["items"]] == [str(encounter.public_id)]
    assert legacy.status_code == 200 and legacy.json()["total"] == 2  # no filter: unchanged behaviour


def test_api_list_cost_does_not_grow_with_the_page(identity_database, runtime_settings) -> None:
    """C05.1 review PF-01: the encounter header (patient, appointment, location) is loaded once per page, not per row."""
    from sqlalchemy import event
    _f, _d, encounters, base, _encounter, _a = _world(identity_database)
    for hour in range(5, 17):
        _add(identity_database, base, datetime(2026, 8, 31, hour, 0, tzinfo=timezone.utc) - timedelta(days=1), "COMPLETED")
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    counter = {"n": 0}

    def count(*_args, **_kwargs):
        counter["n"] += 1
    with TestClient(app) as client:
        _login(client, "doctor.encounter@example.com")
        event.listen(app.state.engine, "before_cursor_execute", count)
        try:
            one = client.get("/api/v2/encounters?page_size=1"); small = counter["n"]; counter["n"] = 0
            many = client.get("/api/v2/encounters?page_size=13"); large = counter["n"]
        finally:
            event.remove(app.state.engine, "before_cursor_execute", count)
    assert one.status_code == many.status_code == 200
    assert len(many.json()["items"]) == 13
    assert large == small, f"GET /encounters issued {large} statements for 13 rows vs {small} for 1 row"
