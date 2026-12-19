"""C08.1 (C08-Q10): the lifecycle of a site belongs to the Health Manager of the organization. A site-bound one is refused on
every transition, the own site included, with the refusal and the audit record of the other organization-level resources, before
any lock and whatever the site is: the answer tells nothing. The rooms of the own site stay under the site manager."""
from __future__ import annotations

from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Location, Room
from tests_v2.test_c08_site_perimeter import signed_in
from tests_v2.test_identity_api import identity_app
from tests_v2.test_r01_site_projection import HM, world  # noqa: F401

ACTIONS = ("inactivate", "archive", "restore", "activate")


def command(client, headers, resource, public_id, action, version, reason="OPERATIONS_HOLD"):
    tag = {"locations": "location", "rooms": "room"}[resource]
    return client.post(f"/api/v2/admin/lifecycle/{resource}/{public_id}/{action}", json={"reason_code": reason},
                       headers={**headers, "If-Match": f'"{tag}:{public_id}:{version}"'})


def events(world, code):
    with world.factory() as db:
        return db.execute(select(AuditEvent.target_type, AuditEvent.target_public_id, AuditEvent.outcome, AuditEvent.metadata_json).where(AuditEvent.event_code == code)
                          .order_by(AuditEvent.id)).all()


def site(world, location_id):
    with world.factory() as db:
        row = db.get(Location, location_id)
        return row.public_id, row.status, row.version


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("status", ["ACTIVE", "INACTIVE", "ARCHIVED"])
def test_a_site_manager_never_changes_the_lifecycle_of_the_own_site(world, runtime_settings, action, status):  # noqa: F811
    with world.factory.begin() as db:
        db.get(Location, world.a1).status = status
    before = site(world, world.a1)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        answer = command(client, headers, "locations", before[0], action, before[2])
    assert (answer.status_code, answer.json()["code"]) == (403, "FORBIDDEN"), answer.text
    assert site(world, world.a1) == before and not events(world, "RESOURCE_LIFECYCLE_CHANGED")
    (target, public_id, outcome, metadata), = events(world, "ACCESS_DENIED")
    assert (target, public_id, outcome) == ("Location", before[0], "DENIED")
    assert (metadata["reason_code"], metadata["permission_code"]) == ("OUT_OF_SCOPE", "organization.manage")


def test_the_refusal_is_the_same_for_any_site_and_for_an_unknown_one(world, runtime_settings):  # noqa: F811
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        answers = [command(client, headers, "locations", public_id, "inactivate", version)
                   for public_id, version in ((site(world, world.a1)[0], 1), (site(world, world.a1)[0], 99), (site(world, world.a2)[0], 1),
                                              (site(world, world.b1)[0], 1), (uuid4(), 1))]
    assert {(a.status_code, a.text) for a in answers} == {(403, answers[0].text)}
    assert len(events(world, "ACCESS_DENIED")) == len(answers)


def test_the_organization_manager_keeps_the_whole_cycle(world, runtime_settings):  # noqa: F811
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["org"])
        for version, (action, status) in enumerate((("inactivate", "INACTIVE"), ("activate", "ACTIVE"), ("archive", "ARCHIVED"), ("restore", "INACTIVE")), 1):
            public_id = site(world, world.a2)[0]
            answer = command(client, headers, "locations", public_id, action, version)
            assert answer.status_code == 200 and site(world, world.a2)[1] == status, answer.text
        assert events(world, "ACCESS_DENIED") == []
        assert command(client, headers, "locations", site(world, world.b1)[0], "inactivate", 1).status_code == 404
    # C09: the site of another organization is refused with the same 404 and is now recorded (before: no event).
    assert events(world, "ACCESS_DENIED") == [
        ("Location", site(world, world.b1)[0], "DENIED", {"permission_code": "organization.manage", "reason_code": "OUT_OF_SCOPE"})]


def test_the_rooms_of_the_own_site_stay_under_its_manager(world, runtime_settings):  # noqa: F811
    with world.factory() as db:
        room = db.scalar(select(Room).where(Room.location_id == world.a1).limit(1))
        assert db.scalar(select(func.count()).select_from(Room).where(Room.location_id == world.a1)) and room.status == "ACTIVE"
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        for version, action in enumerate(("inactivate", "archive", "restore", "activate"), room.version):
            answer = command(client, headers, "rooms", room.public_id, action, version)
            assert answer.status_code == 200, (action, answer.text)
