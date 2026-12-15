"""C07 DEC-C07-17 / EXT-C07-03: server-side aggregates for the Health Manager overview (counts only).

- GET /api/v2/governance/appointment-counts?local_date=…: the five appointment statuses of one local day (organization
  timezone), with the same organization/site scope as GET /appointments, permission appointment.manage. Every status is
  present (0 included) and the total is their sum.
- GET /api/v2/governance/care-relationship-counts: ACTIVE LONGITUDINAL relationships ending within the next 30 days (server
  clock), in the relationship site scope of the principal, permission care_relationship.manage.
No names, dates of birth or patient identifiers are returned; no new permission exists (a role without the permission
gets 403).
"""
from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2.clinical.models import CareRelationship
from app.v2.identity.models import UserRole
from tests_v2.identity_support import NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book
from tests_v2.test_identity_api import ORIGIN, identity_app, login

SITE = "c07-counts-site@example.com"
ORG = "c07-counts-org@example.com"
RECEPTION = "c07-counts-reception@example.com"
AUDITOR = "c07-counts-auditor@example.com"


@pytest.fixture
def counts(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    for email, role, location in ((SITE, "HEALTH_MANAGER", fixture.location_id), (ORG, "HEALTH_MANAGER", None),
                                  (RECEPTION, "RECEPTION", fixture.location_id), (AUDITOR, "AUDITOR", None)):
        user_id = create_user(identity_database, email=email, roles=(role,))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id, assignment.location_id = fixture.organization_id, location
    return fixture


def _get(client, email, path):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return client.get(path, headers=ORIGIN)


def _relationship(factory, fixture, *, until, status="ACTIVE", scope="LONGITUDINAL", location_id=None):
    with factory.begin() as db:
        db.add(CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id,
                                practitioner_id=fixture.practitioner_id, location_id=location_id or fixture.location_id,
                                scope_level="LOCATION", source="MANUAL", scope=scope, status=status,
                                valid_from=NOW - timedelta(days=1), valid_until=until, reason_code="CONTINUITY_OF_CARE",
                                created_by=fixture.principal.user_id, version=1, created_at=NOW, updated_at=NOW))


def test_appointment_counts_match_the_list_semantics_and_carry_no_personal_data(counts, identity_database, runtime_settings):
    book(identity_database, counts)
    local_day = counts.local_day.isoformat()
    with TestClient(identity_app(runtime_settings)) as client:
        response = _get(client, SITE, f"/api/v2/governance/appointment-counts?local_date={local_day}")
        listed = client.get(f"/api/v2/appointments?local_date={local_day}&status=BOOKED&page_size=1", headers=ORIGIN).json()["total"]
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["local_date"] == local_day
    assert data["counts"] == {"BOOKED": listed, "CHECKED_IN": 0, "FULFILLED": 0, "CANCELLED": 0, "NO_SHOW": 0}
    assert listed == 1 and data["total"] == 1
    for forbidden in (str(counts.patient_public_id), "Luigia", "Verdi", "1985-05-06"):
        assert forbidden not in response.text


def test_appointment_counts_require_appointment_manage(counts, identity_database, runtime_settings):
    """AUDITOR has no appointment.manage: 403. RECEPTION holds it (it already lists the same appointments): allowed."""
    path = f"/api/v2/governance/appointment-counts?local_date={counts.local_day.isoformat()}"
    with TestClient(identity_app(runtime_settings)) as client:
        auditor = _get(client, AUDITOR, path)
        reception = _get(client, RECEPTION, path)
    assert auditor.status_code == 403, auditor.text
    assert reception.status_code == 200, reception.text


def test_appointment_counts_validate_the_date(counts, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        response = _get(client, SITE, "/api/v2/governance/appointment-counts?local_date=not-a-date")
    assert response.status_code == 422, response.text


def test_longitudinal_expiring_count_follows_the_30_day_horizon_and_scope(counts, identity_database, runtime_settings):
    _relationship(identity_database, counts, until=NOW + timedelta(days=10))                      # counted
    _relationship(identity_database, counts, until=NOW + timedelta(days=30))                      # counted (boundary)
    _relationship(identity_database, counts, until=NOW + timedelta(days=30, seconds=1))           # beyond the horizon
    _relationship(identity_database, counts, until=NOW - timedelta(seconds=1))                    # already ended
    _relationship(identity_database, counts, until=NOW + timedelta(days=5), status="REVOKED")     # not active
    _relationship(identity_database, counts, until=NOW + timedelta(days=5), scope="FOLLOW_UP")    # other scope
    with TestClient(identity_app(runtime_settings)) as client:
        site = _get(client, SITE, "/api/v2/governance/care-relationship-counts")
        org = _get(client, ORG, "/api/v2/governance/care-relationship-counts")
        reception = _get(client, RECEPTION, "/api/v2/governance/care-relationship-counts")
    assert site.status_code == 200, site.text
    assert site.json()["data"] == {"horizon_days": 30, "longitudinal_expiring": 2}
    assert org.json()["data"]["longitudinal_expiring"] == 2
    assert reception.status_code == 403
    assert str(counts.patient_public_id) not in site.text


def test_site_manager_does_not_count_relationships_of_another_site(counts, identity_database, runtime_settings):
    from app.v2.organization.models import Location
    with identity_database.begin() as db:
        other = Location(organization_id=counts.organization_id, code="C07-CNT", name="Altra sede", status="ACTIVE",
                         created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        other_id = other.id
    _relationship(identity_database, counts, until=NOW + timedelta(days=3), location_id=other_id)
    with TestClient(identity_app(runtime_settings)) as client:
        site = _get(client, SITE, "/api/v2/governance/care-relationship-counts")
        org = _get(client, ORG, "/api/v2/governance/care-relationship-counts")
    assert site.json()["data"]["longitudinal_expiring"] == 0
    assert org.json()["data"]["longitudinal_expiring"] == 1
