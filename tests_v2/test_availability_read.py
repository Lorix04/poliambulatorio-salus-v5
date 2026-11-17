"""Read-back of persisted scheduling rules with the runtime PostgreSQL role."""

from datetime import date, datetime, time, timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2.identity.models import UserRole
from app.v2.organization.models import Location, Room
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_manager_availability_browser import MANAGER, RECEPTION, scheduling_admin


PATH = "/api/v2/governance/availability-rules"
ROW_FIELDS = {
    "template": {"practitioner", "service_name", "weekday", "local_start", "local_end", "valid_from", "valid_until"},
    "exception": {"practitioner", "service_name", "effect", "local_date", "local_start", "local_end"},
    "closure": {"closed_date"},
    "block": {"room", "starts_at", "ends_at"},
}


def mutation_headers(client, email=MANAGER):
    signed_in = login(client, email)
    assert signed_in.status_code == 200
    return {**ORIGIN, "X-CSRF-Token": signed_in.json()["data"]["csrf_token"]}


@pytest.mark.parametrize("kind,command", [
    ("template", "availability-templates"), ("exception", "availability-exceptions"),
    ("closure", "closure-days"), ("block", "schedule-blocks"),
])
def test_reads_own_persisted_rule_after_post(kind, command, scheduling_admin, runtime_settings):
    scenario, _, _, _, _ = scheduling_admin
    site, doctor, room = map(str, (scenario.location_public_id, scenario.practitioner_public_id, scenario.room_public_id))
    civil = {"location_public_id": site, "practitioner_public_id": doctor, "local_start": "15:00", "local_end": "18:00"}
    payloads = {
        "template": {**civil, "weekday": 1, "valid_from": "2026-09-01", "valid_until": "2026-09-30"},
        "exception": {**civil, "local_date": "2026-09-01", "kind": "REMOVE", "reason": "Synthetic private reason"},
        "closure": {"location_public_id": site, "closed_date": "2026-09-01", "reason": "Synthetic private reason"},
        "block": {"room_public_id": room, "starts_at": "2026-09-01T15:00:00+02:00",
                  "ends_at": "2026-09-01T18:00:00+02:00", "reason": "Synthetic private reason"},
    }
    with TestClient(identity_app(runtime_settings)) as client:
        saved = client.post("/api/v2/admin/" + command, json=payloads[kind], headers=mutation_headers(client))
        assert saved.status_code == 201
        filters = {"kind": kind, "location_public_id": site, "date_from": "2026-09-01"}
        if kind in {"template", "exception"}:
            filters["practitioner_public_id"] = doctor
        result = client.get(PATH, params=filters)
        assert result.status_code == 200
        assert result.headers["cache-control"] == "no-store"
        page = result.json()
        assert page["timezone"] == "Europe/Rome"
        created_id = saved.json()["data"]["public_id"]
        row = next(item for item in page["items"] if item["public_id"] == created_id)
        assert set(row) == {"kind", "public_id", "location", "status"} | ROW_FIELDS[kind]
        assert row["location"] == {"public_id": site, "name": "Roma"}
        assert row["status"] == "ACTIVE"
        assert "Synthetic private reason" not in result.text


def test_scope_and_stable_pagination(scheduling_admin, identity_database, runtime_settings):
    scenario, _, other_site, foreign_site, other_room = scheduling_admin
    org_manager = create_user(identity_database, email="availability-org@example.com", roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == org_manager))
        assignment.organization_id = scenario.organization_id
        foreign = db.scalar(select(Location).where(Location.public_id == foreign_site))
        second = db.scalar(select(Location).where(Location.public_id == other_site))
        second_room = db.scalar(select(Room).where(Room.public_id == other_room))
        values = [(scenario.organization_id, scenario.location_id), (scenario.organization_id, second.id),
                  (scenario.organization_id, None), (foreign.organization_id, foreign.id)]
        for i, (organization_id, location_id) in enumerate(values):
            db.add(ClosureDay(organization_id=organization_id, location_id=location_id,
                              closed_date=date(2026, 9, 2) + timedelta(days=i), reason="QA",
                              status="ACTIVE", created_at=NOW, updated_at=NOW))
        db.add(ScheduleBlock(organization_id=scenario.organization_id, practitioner_id=scenario.practitioner_id,
                             starts_at=NOW + timedelta(hours=1), ends_at=NOW + timedelta(hours=2), reason="QA",
                             status="ACTIVE", created_at=NOW, updated_at=NOW))
        db.add(ScheduleBlock(organization_id=scenario.organization_id, room_id=second_room.id,
                             starts_at=NOW + timedelta(hours=1), ends_at=NOW + timedelta(hours=2), reason="QA",
                             status="ACTIVE", created_at=NOW, updated_at=NOW))
        other_rule = dict(location_id=second.id, practitioner_id=scenario.practitioner_id, local_start=time(9),
                          local_end=time(10), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(AvailabilityTemplate(**other_rule, weekday=1, valid_from=date(2026, 9, 1), valid_until=date(2026, 9, 30)))
        db.add(AvailabilityException(**other_rule, kind="ADD", local_date=date(2026, 9, 1), reason="QA"))
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        assert client.get(PATH, params={"kind": "closure"}).status_code == 401
        mutation_headers(client, RECEPTION)
        assert client.get(PATH, params={"kind": "closure"}).status_code == 403
    with TestClient(app) as client:
        mutation_headers(client)
        assert client.get(PATH, params={"kind": "closure"}).json()["total"] == 1
        for site in (other_site, foreign_site, "00000000-0000-4000-8000-000000000099"):
            page = client.get(PATH, params={"kind": "closure", "location_public_id": str(site)}).json()
            assert page["items"] == [] and page["total"] == 0
        assert client.get(PATH, params={"kind": "block", "room_public_id": str(other_room)}).json()["items"] == []
        assert client.get(PATH, params={"kind": "block"}).json()["items"] == []
        assert client.get(PATH, params={"kind": "template"}).json()["total"] == 1
        assert client.get(PATH, params={"kind": "exception"}).json()["total"] == 0
    with TestClient(app) as client:
        mutation_headers(client, "availability-org@example.com")
        params = {"kind": "closure", "page_size": 1}
        first = client.get(PATH, params=params).json()
        assert first["total"] == 2
        second = client.get(first["links"]["next"]).json()
        assert first["items"][0]["closed_date"] == "2026-09-03"
        assert second["items"][0]["closed_date"] == "2026-09-02"
        assert second["links"]["next"] is None
        assert client.get(PATH, params=params).json()["items"] == first["items"]
        assert client.get(PATH, params={**params, "location_public_id": str(other_site)}).json()["total"] == 1
        assert client.get(PATH, params={**params, "page": 10**20}).json()["items"] == []
        for filters in ({"page_size": 101}, {"date_from": "2026-10-01", "date_to": "2026-09-01"},
                        {"practitioner_public_id": str(scenario.practitioner_public_id)}, {"organization_id": 1}):
            assert client.get(PATH, params={**params, **filters}).status_code == 422


@pytest.mark.parametrize("day,before,end", [
    ("2026-03-29", "2026-03-28T23:00:00+00:00", "2026-03-29T22:00:00+00:00"),
    ("2026-10-25", "2026-10-24T22:00:00+00:00", "2026-10-25T23:00:00+00:00"),
])
def test_block_period_is_rome_civil_day(day, before, end, scheduling_admin, identity_database, runtime_settings):
    scenario, _, _, _, _ = scheduling_admin
    start, stop = datetime.fromisoformat(before), datetime.fromisoformat(end)
    with identity_database.begin() as db:
        for starts_at, ends_at in (
            (start - timedelta(minutes=15), start), (start, start + timedelta(minutes=15)),
            (stop - timedelta(minutes=15), stop), (stop, stop + timedelta(minutes=15)),
        ):
            db.add(ScheduleBlock(organization_id=scenario.organization_id, room_id=scenario.room_id,
                                 starts_at=starts_at, ends_at=ends_at, reason="QA", status="ACTIVE",
                                 created_at=NOW, updated_at=NOW))
    with TestClient(identity_app(runtime_settings)) as client:
        mutation_headers(client)
        params = {"kind": "block", "date_from": day, "date_to": day,
                  "room_public_id": str(scenario.room_public_id)}
        result = client.get(PATH, params=params)
        assert result.status_code == 200
        rows = result.json()["items"]
        assert {datetime.fromisoformat(row["starts_at"]) for row in rows} == {start, stop - timedelta(minutes=15)}
        params["room_public_id"] = str(scenario.second_room_public_id)
        assert client.get(PATH, params=params).json()["items"] == []
