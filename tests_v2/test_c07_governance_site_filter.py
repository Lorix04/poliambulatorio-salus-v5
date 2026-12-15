"""C07 DEC-C07-10 (B): real site filter for the organization-wide Health Manager overview (narrowing only).

Both aggregate endpoints accept an optional ``location_public_id``:
- organization-wide principal: the count is restricted to that site of its own organization;
- site-bound principal: its own site gives the same answer as no filter; any other site is 404 (never a widening);
- a site that does not exist or belongs to another organization is 404 (no enumeration, no cross-organization count).
The care-relationship filter uses the same relationship site rule a site-bound manager has (``relationship_scope``).
Isolated fixtures only: the shared QA accounts are not touched. Arbitrary site subsets are C08.
"""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.organization.models import Location, Organization
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import book
from tests_v2.test_c07_governance_counts import ORG, SITE, _relationship, counts  # noqa: F401 (pytest fixture)
from tests_v2.test_identity_api import ORIGIN, identity_app, login

APPOINTMENTS = "/api/v2/governance/appointment-counts"
CARE = "/api/v2/governance/care-relationship-counts"


def _second_site(factory, fixture, *, organization_id=None, code="C07-SITE-B"):
    with factory.begin() as db:
        if organization_id is None:
            organization_id = fixture.organization_id
        row = Location(organization_id=organization_id, code=code, name="Seconda sede sintetica", status="ACTIVE",
                       created_at=NOW, updated_at=NOW)
        db.add(row)
        db.flush()
        return row.id, row.public_id


def _foreign_site(factory, fixture):
    with factory.begin() as db:
        org = Organization(code="C07-FOREIGN", name="Organizzazione sintetica estranea", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(org)
        db.flush()
        org_id = org.id
    return _second_site(factory, fixture, organization_id=org_id, code="C07-FOREIGN-SITE")


def test_organization_manager_narrows_care_counts_to_one_site(counts, identity_database, runtime_settings):
    other_id, other_public_id = _second_site(identity_database, counts)
    _relationship(identity_database, counts, until=NOW + timedelta(days=2))
    _relationship(identity_database, counts, until=NOW + timedelta(days=3), location_id=other_id)
    _relationship(identity_database, counts, until=NOW + timedelta(days=4), location_id=other_id)
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, ORG).status_code == 200
        everything = client.get(CARE, headers=ORIGIN)
        main = client.get(f"{CARE}?location_public_id={counts.location_public_id}", headers=ORIGIN)
        other = client.get(f"{CARE}?location_public_id={other_public_id}", headers=ORIGIN)
    assert everything.json()["data"]["longitudinal_expiring"] == 3
    assert main.status_code == 200, main.text
    assert main.json()["data"]["longitudinal_expiring"] == 1
    assert other.json()["data"]["longitudinal_expiring"] == 2


def test_organization_manager_narrows_appointment_counts_to_one_site(counts, identity_database, runtime_settings):
    _, other_public_id = _second_site(identity_database, counts)
    book(identity_database, counts)
    day = counts.local_day.isoformat()
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, ORG).status_code == 200
        everything = client.get(f"{APPOINTMENTS}?local_date={day}", headers=ORIGIN)
        main = client.get(f"{APPOINTMENTS}?local_date={day}&location_public_id={counts.location_public_id}", headers=ORIGIN)
        other = client.get(f"{APPOINTMENTS}?local_date={day}&location_public_id={other_public_id}", headers=ORIGIN)
    assert everything.json()["data"]["total"] == 1
    assert main.status_code == 200, main.text
    assert main.json()["data"]["total"] == 1
    assert other.status_code == 200, other.text
    assert other.json()["data"]["total"] == 0 and set(other.json()["data"]["counts"].values()) == {0}


def test_site_manager_filter_can_only_narrow_never_widen(counts, identity_database, runtime_settings):
    other_id, other_public_id = _second_site(identity_database, counts)
    _relationship(identity_database, counts, until=NOW + timedelta(days=3), location_id=other_id)
    day = counts.local_day.isoformat()
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, SITE).status_code == 200
        own = client.get(f"{CARE}?location_public_id={counts.location_public_id}", headers=ORIGIN)
        plain = client.get(CARE, headers=ORIGIN)
        widened_care = client.get(f"{CARE}?location_public_id={other_public_id}", headers=ORIGIN)
        widened_appointments = client.get(f"{APPOINTMENTS}?local_date={day}&location_public_id={other_public_id}", headers=ORIGIN)
    assert own.status_code == 200 and own.json() == plain.json()
    assert widened_care.status_code == 404, widened_care.text
    assert widened_appointments.status_code == 404, widened_appointments.text
    assert widened_care.json()["code"] == "RESOURCE_NOT_FOUND"


def test_unknown_or_foreign_site_is_404_without_counting(counts, identity_database, runtime_settings):
    foreign_id, foreign_public_id = _foreign_site(identity_database, counts)
    _relationship(identity_database, counts, until=NOW + timedelta(days=3))
    day = counts.local_day.isoformat()
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, ORG).status_code == 200
        for target in (foreign_public_id, uuid4()):
            care = client.get(f"{CARE}?location_public_id={target}", headers=ORIGIN)
            appointments = client.get(f"{APPOINTMENTS}?local_date={day}&location_public_id={target}", headers=ORIGIN)
            assert care.status_code == 404, care.text
            assert appointments.status_code == 404, appointments.text
        malformed = client.get(f"{CARE}?location_public_id=not-a-uuid", headers=ORIGIN)
    assert malformed.status_code == 422, malformed.text
    with identity_database() as db:
        assert db.scalar(select(Location.organization_id).where(Location.id == foreign_id)) != counts.organization_id
