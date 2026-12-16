"""C07 final closure: Health Manager overview indicators as server-side aggregates (counts only, existing permissions).

EXT-C07-05: GET /api/v2/governance/credential-counts (staff.read, the permission of GET /governance/practitioners) gives the
five credential categories of the overview without downloading names, employee codes, registration or credential numbers,
roles or services. The definitions are exactly the overview's (frontend/v2/js/manager-logic.mjs credentialSummary) and
the "in force" rule is the booking one (scheduling/service.py credential_is_bookable): one case table
(tests_v2/c07f_credential_cases.json) is checked against both implementations.
GET /api/v2/governance/structure-counts: the totals of the structure indicator (sites, rooms, services, practitioners)
for the permissions the principal already holds, in the same scope as the list projections (no list downloaded).
EXT-C07-08: the expiring-relationship count includes only relationships already in force (valid_from <= now); a
relationship that has not started yet is not counted as expiring.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.clinical.models import CareRelationship
from app.v2.identity.models import UserRole
from app.v2.organization.models import Location, ProfessionalCredential, Room
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, create_user
from tests_v2.l2_support import second_doctor
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login

TABLE = json.loads((Path(__file__).parent / "c07f_credential_cases.json").read_text(encoding="utf-8"))
ORG = "c07f-kpi-org@example.com"
SITE = "c07f-kpi-site@example.com"
RECEPTION = "c07f-kpi-reception@example.com"
CATEGORIES = {"expired", "expiring", "not_in_force", "unverified", "without"}


def _rows(credentials):
    return [SimpleNamespace(valid_from=date.fromisoformat(c["valid_from"]), valid_until=date.fromisoformat(c["valid_until"]),
                            status=c["status"], verified_at=NOW if c["verified"] else None) for c in credentials]


@pytest.mark.parametrize("case", TABLE["cases"], ids=[case["name"] for case in TABLE["cases"]])
def test_server_category_matches_the_shared_case_table(case):
    from app.v2.governance.kpis import credential_category
    assert credential_category(_rows(case["credentials"]), date.fromisoformat(TABLE["today"]), TABLE["horizon_days"]) == case["expected"]


@pytest.fixture
def kpi(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    for email, role, location in ((ORG, "HEALTH_MANAGER", None), (SITE, "HEALTH_MANAGER", fixture.location_id),
                                  (RECEPTION, "RECEPTION", fixture.location_id)):
        user_id = create_user(identity_database, email=email, roles=(role,))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id, assignment.location_id = fixture.organization_id, location
    return fixture


def _get(client, email, path):
    assert login(client, email).status_code == 200
    return client.get(path, headers=ORIGIN)


def _add_practitioner(factory, fixture, code, credentials):
    _principal, practitioner_id = second_doctor(factory, fixture, email=f"c07f-kpi-{code.lower()}@example.com", code=code,
                                                location_id=fixture.location_id)
    with factory.begin() as db:
        for index, row in enumerate(_rows(credentials)):
            db.add(ProfessionalCredential(practitioner_id=practitioner_id, issuer="OMCEO", credential_number=f"{code}-{index}",
                                          valid_from=row.valid_from, valid_until=row.valid_until, status=row.status,
                                          verified_at=row.verified_at, created_at=NOW, updated_at=NOW))


def test_credential_counts_follow_the_case_table_and_carry_no_personal_data(kpi, identity_database, runtime_settings):
    clock = FrozenClock(datetime(2026, 12, 13, 10, 0, tzinfo=timezone.utc))       # Rome day = the table's today
    picks = {case["expected"]: case for case in TABLE["cases"]}
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        before = _get(client, ORG, "/api/v2/governance/credential-counts").json()["data"]
    for index, expected in enumerate(sorted(CATEGORIES)):
        _add_practitioner(identity_database, kpi, f"KPI{index}", picks[expected]["credentials"])
    with TestClient(app) as client:
        response = _get(client, ORG, "/api/v2/governance/credential-counts")
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert set(data) == {"local_date", "horizon_days", "counts", "total"}
    assert data["local_date"] == TABLE["today"] and data["horizon_days"] == 30
    assert set(data["counts"]) == CATEGORIES
    for category in CATEGORIES:
        assert data["counts"][category] == before["counts"][category] + 1, category
    assert data["total"] == before["total"] + len(CATEGORIES)
    for forbidden in ("Dora", "Seconda", "KPI0", "L2-KPI", "OMCEO", "employee_code", "credential_number", "registration"):
        assert forbidden not in response.text


def test_credential_counts_use_the_permission_of_the_practitioners_list(kpi, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        reception = _get(client, RECEPTION, "/api/v2/governance/credential-counts")
        site = _get(client, SITE, "/api/v2/governance/credential-counts")
    assert reception.status_code == 403
    assert site.status_code == 200            # same perimeter as GET /governance/practitioners (the site, F24: test_r01_site_projection.py)


def test_structure_counts_equal_the_list_totals_without_downloading_the_lists(kpi, identity_database, runtime_settings):
    lists = {"locations": "/api/v2/governance/locations?page=1", "rooms": "/api/v2/governance/rooms?page=1",
             "services": "/api/v2/governance/services?page=1", "practitioners": "/api/v2/governance/practitioners?page=1"}
    with TestClient(identity_app(runtime_settings)) as client:
        for email in (ORG, SITE):
            counts = _get(client, email, "/api/v2/governance/structure-counts")
            assert counts.status_code == 200, counts.text
            data = counts.json()["data"]
            assert set(data) == set(lists)
            for key, path in lists.items():
                assert data[key] == client.get(path, headers=ORIGIN).json()["total"], (email, key)
            assert all(isinstance(value, int) and value >= 0 for value in data.values())   # totals only, no rows
        refused = _get(client, RECEPTION, "/api/v2/governance/structure-counts")
    assert refused.status_code == 403


def test_structure_counts_of_a_site_manager_cover_only_its_site(kpi, identity_database, runtime_settings):
    """Mutation-test follow-up (FM13): with a second site in the organization the site-bound manager counts only its own
    site and rooms, the organization-wide manager counts both; each total still equals its list."""
    with identity_database.begin() as db:
        other = Location(organization_id=kpi.organization_id, code="C07F-KPI-B", name="Sede KPI B", status="ACTIVE",
                         created_at=NOW, updated_at=NOW)
        db.add(other); db.flush()
        db.add(Room(location_id=other.id, code="C07F-KPI-B1", name="Stanza B1", room_type="GENERAL", capacity=1, status="ACTIVE",
                    created_at=NOW, updated_at=NOW))
    with TestClient(identity_app(runtime_settings)) as client:
        site = _get(client, SITE, "/api/v2/governance/structure-counts").json()["data"]
        site_lists = {key: client.get(f"/api/v2/governance/{key}?page=1", headers=ORIGIN).json()["total"] for key in ("locations", "rooms")}
        org = _get(client, ORG, "/api/v2/governance/structure-counts").json()["data"]
        org_lists = {key: client.get(f"/api/v2/governance/{key}?page=1", headers=ORIGIN).json()["total"] for key in ("locations", "rooms")}
    assert (site["locations"], site["rooms"]) == (site_lists["locations"], site_lists["rooms"])
    assert (org["locations"], org["rooms"]) == (org_lists["locations"], org_lists["rooms"])
    assert org["locations"] == site["locations"] + 1 and org["rooms"] == site["rooms"] + 1


def _relationship(factory, fixture, *, start, until):
    with factory.begin() as db:
        db.add(CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id,
                                practitioner_id=fixture.practitioner_id, location_id=fixture.location_id, scope_level="LOCATION",
                                source="MANUAL", scope="LONGITUDINAL", status="ACTIVE", valid_from=start, valid_until=until,
                                reason_code="CONTINUITY_OF_CARE", created_by=fixture.principal.user_id, version=1,
                                created_at=NOW, updated_at=NOW))


def test_expiring_relationships_exclude_those_not_started_yet(kpi, identity_database, runtime_settings):
    """EXT-C07-08 with a controlled clock: start inclusive (valid_from == now counts), a future start does not."""
    _relationship(identity_database, kpi, start=NOW - timedelta(days=1), until=NOW + timedelta(days=10))   # in force
    _relationship(identity_database, kpi, start=NOW, until=NOW + timedelta(days=11))                      # starts now
    _relationship(identity_database, kpi, start=NOW + timedelta(seconds=1), until=NOW + timedelta(days=12))  # not started
    _relationship(identity_database, kpi, start=NOW + timedelta(days=5), until=NOW + timedelta(days=20))  # scheduled
    with TestClient(identity_app(runtime_settings, clock=FrozenClock(NOW))) as client:
        now = _get(client, ORG, "/api/v2/governance/care-relationship-counts").json()["data"]
    with TestClient(identity_app(runtime_settings, clock=FrozenClock(NOW + timedelta(days=6)))) as client:
        later = _get(client, ORG, "/api/v2/governance/care-relationship-counts").json()["data"]
    assert now["longitudinal_expiring"] == 2
    assert later["longitudinal_expiring"] == 4
