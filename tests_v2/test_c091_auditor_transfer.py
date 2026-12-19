"""C09.1 decision C09-Q05 and AUD-14 (mandate C09.1 §3): an Auditor moved from one site to another, measured with two sites and a
real reassignment (the old assignment closed, a new current one at the other site, a new sign-in). This file RECORDS the current
behaviour; it does not change the temporal policy, which needs an explicit rule (external audit, separate decision):

* the perimeter is the current assignment, without a time bound: after the move the Auditor reads the events of the new site
  recorded BEFORE the assignment, and no longer reads those of the old site, including the ones recorded while it worked there;
* the attribution follows the resource of origin (the room), never the actor's site.

AUD-14 is not closed on the attribution of the resource alone: the rule for the history before an assignment stays open."""
from __future__ import annotations

from datetime import timedelta
from sqlalchemy import select

from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import Location, Room
from tests_v2.identity_support import NOW
from tests_v2.test_c09_refusal_audit import WATCH, _signed, office  # noqa: F401  (pytest fixture)


def _event(factory, room, minutes):
    with factory.begin() as db:
        row = AuditEvent(occurred_at=NOW + timedelta(minutes=minutes), event_code="RESOURCE_LIFECYCLE_CHANGED", outcome="SUCCESS",
                         target_type="Room", target_public_id=room, request_id="c091-q05", metadata_json={}, schema_version=1)
        db.add(row); db.flush()
        return str(row.public_id)


def _assign(factory, location_public_id, at):
    """Close the Auditor's current assignment and open a new current one at the site (what a reassignment leaves in user_roles)."""
    with factory.begin() as db:
        user_id = db.scalar(select(User.id).where(User.email == WATCH))
        current = db.scalar(select(UserRole).where(UserRole.user_id == user_id, UserRole.is_current.is_(True)))
        location = db.scalar(select(Location).where(Location.public_id == location_public_id))
        if current.location_id is None and current.valid_from is None:      # the fixture's organization-wide role becomes the first site
            current.location_id = location.id; current.valid_from = at
            return
        current.is_current = False; current.valid_until = at; db.flush()
        db.add(UserRole(user_id=user_id, role_id=current.role_id, active=True, is_current=True, valid_from=at, valid_until=None,
                        organization_id=current.organization_id, location_id=location.id))


def _seen(client):
    session = _signed(client, WATCH)
    answer = client.get("/api/v2/audit-events", params={"event_code": "RESOURCE_LIFECYCLE_CHANGED", "page_size": 100}, headers=session)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    client.post("/api/v2/auth/logout", headers=session)
    return body["total"], {item["public_id"] for item in body["items"]}


def test_q05_an_auditor_moved_to_another_site_reads_the_history_of_the_new_site_only(office, identity_database):
    refs, client = office
    with identity_database() as db:
        own_room = db.scalar(select(Room.public_id).join(Location, Location.id == Room.location_id).where(Location.public_id == refs["own_site"]).limit(1))
    assert own_room is not None and refs["sister_room"] is not None
    first_before = _event(identity_database, own_room, -120)          # first site, before the first assignment
    second_before = _event(identity_database, refs["sister_room"], -110)   # second site, long before the move
    _assign(identity_database, refs["own_site"], NOW - timedelta(minutes=100))
    first_during = _event(identity_database, own_room, -60)            # first site, while the Auditor works there
    assert _seen(client) == (2, {first_before, first_during})          # before the move: the first site, its whole history
    _assign(identity_database, refs["sister"], NOW - timedelta(minutes=30))
    second_after = _event(identity_database, refs["sister_room"], -10)
    total, seen = _seen(client)
    # Recorded behaviour after the move: the second site's whole history, the event before the assignment included; nothing of
    # the first site, not even what was recorded while the Auditor worked there.
    assert (total, seen) == (2, {second_before, second_after})
    assert not seen & {first_before, first_during}


def test_q05_the_attribution_follows_the_resource_not_the_actor(office, identity_database):
    refs, client = office
    _assign(identity_database, refs["own_site"], NOW - timedelta(minutes=100))
    elsewhere = _event(identity_database, refs["sister_room"], -5)     # recorded by anybody: the room decides
    total, seen = _seen(client)
    assert elsewhere not in seen and total == 0
