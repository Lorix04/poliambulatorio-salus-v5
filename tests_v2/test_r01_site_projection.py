"""R01-E (F24): the Health Manager of a site reads only the practitioners pertinent to that site, and only the minimum data.

Pertinent = at least one live link with the site: PractitionerRole (site or organization-wide), PractitionerService of the
site, availability template not ended, ADD exception not past, DOCTOR assignment (site or organization-wide), current or
future. Never: expired/revoked/historical links, links of other sites, care relationships. The organization-wide Health
Manager keeps the full projection. Total, pagination, credential counts and structure counts use the same perimeter, a
shared practitioner counts once. Archived professionals leave the ordinary list and stay reachable with archived=true.
Synthetic data: organization A (sites A1, A2), organization B (site B1).
"""
from __future__ import annotations

from datetime import date, time, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import (HealthcareService, Practitioner, PractitionerRole, PractitionerService,
                                        ProfessionalCredential, StaffMember)
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate
from tests_v2.identity_support import NOW, create_user
from tests_v2.l2_support import longitudinal, other_location, other_organization
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login

HM = {"org": "r01e-hm-org@example.com", "a1": "r01e-hm-a1@example.com", "a2": "r01e-hm-a2@example.com",
      "b1": "r01e-hm-b1@example.com"}
TODAY = date(2026, 8, 27)
PAST, FUTURE = NOW - timedelta(days=30), NOW + timedelta(days=30)
LIST = "/api/v2/governance/practitioners"
SITE_KEYS = {"public_id", "display_name", "employee_code", "status", "staff_status", "membership", "membership_from",
             "also_at_other_sites", "credentials", "roles", "services"}


@pytest.fixture
def world(identity_database):
    base = build_scheduling_fixture(identity_database)
    a2, a2_public = other_location(identity_database, base.organization_id, "R01E-A2")
    org_b, b1 = other_organization(identity_database, "R01E-B")
    for key, organization, location in (("org", base.organization_id, None), ("a1", base.organization_id, base.location_id),
                                        ("a2", base.organization_id, a2), ("b1", org_b, b1)):
        user_id = create_user(identity_database, email=HM[key], roles=("HEALTH_MANAGER",))
        with identity_database.begin() as db:
            row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            row.organization_id, row.location_id = organization, location
    with identity_database() as db:
        specialty = db.get(HealthcareService, base.service_id).specialty_id
    return SimpleNamespace(base=base, a1=base.location_id, a2=a2, b1=b1, org=base.organization_id, org_b=org_b,
                           service=base.service_id, specialty=specialty, factory=identity_database)


def person(world, code, *, organization=None, credential=True):
    with world.factory.begin() as db:
        staff = StaffMember(organization_id=organization or world.org, employee_code=code, first_name="Prova", last_name=code,
                            email=f"staff-{code.lower()}@example.com", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(staff); db.flush()
        row = Practitioner(staff_member_id=staff.id, registration_scheme="OMCEO", registration_number=f"REG-{code}",
                           status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        if credential:
            db.add(ProfessionalCredential(practitioner_id=row.id, issuer="ISSUER-R01E", credential_number=f"NUM-{code}",
                                          valid_from=date(2020, 1, 1), valid_until=date(2030, 1, 1), verified_at=NOW,
                                          status="VALID", created_at=NOW, updated_at=NOW))
        return row.id


def add(world, row):
    row.created_at = row.updated_at = NOW
    with world.factory.begin() as db:
        db.add(row)


def role(world, pid, location, *, start=None, end=None, status="ACTIVE", code="SPECIALIST"):
    add(world, PractitionerRole(practitioner_id=pid, code=code, specialty_id=world.specialty, location_id=location,
                                valid_from=start, valid_until=end, status=status))


def service(world, pid, location, *, start=None, end=None, status="ACTIVE"):
    add(world, PractitionerService(practitioner_id=pid, healthcare_service_id=world.service, location_id=location,
                                   valid_from=start, valid_until=end, status=status))


def template(world, pid, location, start, end, *, status="ACTIVE"):
    add(world, AvailabilityTemplate(practitioner_id=pid, location_id=location, healthcare_service_id=None, weekday=1,
                                    local_start=time(8), local_end=time(9), valid_from=start, valid_until=end, status=status))


def exception(world, pid, location, day, *, kind="ADD", status="ACTIVE"):
    add(world, AvailabilityException(practitioner_id=pid, location_id=location, healthcare_service_id=None, local_date=day,
                                     local_start=time(8), local_end=time(9), kind=kind, reason="Prova", status=status))


def doctor(world, pid, code, location, *, start=None, end=None, role_code="DOCTOR", active=True):
    user_id = create_user(world.factory, email=f"{code.lower()}@example.com", roles=(role_code,))
    with world.factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id, row.location_id, row.valid_from, row.valid_until = world.org, location, start, end
        row.active = row.is_current = active
        db.get(StaffMember, db.get(Practitioner, pid).staff_member_id).user_id = user_id


# code -> (link builder, visible at A1, membership at A1)
CASES = {
    "ROLE-A1": (lambda w, p, c: role(w, p, w.a1), "CURRENT"),
    "ROLE-ORG": (lambda w, p, c: role(w, p, None), "CURRENT"),
    "ROLE-A2": (lambda w, p, c: role(w, p, w.a2), None),
    "ROLE-FUT": (lambda w, p, c: role(w, p, w.a1, start=FUTURE), "FUTURE"),
    "ROLE-OLD": (lambda w, p, c: role(w, p, w.a1, start=PAST, end=NOW), None),
    "ROLE-REV": (lambda w, p, c: role(w, p, w.a1, status="REVOKED"), None),
    "SERV-A1": (lambda w, p, c: service(w, p, w.a1), "CURRENT"),
    "SERV-A2": (lambda w, p, c: service(w, p, w.a2), None),
    "SERV-FUT": (lambda w, p, c: service(w, p, w.a1, start=FUTURE), "FUTURE"),
    "SERV-OLD": (lambda w, p, c: service(w, p, w.a1, end=NOW), None),
    "SERV-ORG": (lambda w, p, c: service(w, p, None), None),
    "SERV-EXP": (lambda w, p, c: service(w, p, w.a1, status="EXPIRED"), None),
    "TEMP-A1": (lambda w, p, c: template(w, p, w.a1, TODAY - timedelta(days=9), TODAY), "CURRENT"),
    "TEMP-A2": (lambda w, p, c: template(w, p, w.a2, TODAY, TODAY), None),
    "TEMP-FUT": (lambda w, p, c: template(w, p, w.a1, TODAY + timedelta(days=1), TODAY + timedelta(days=9)), "FUTURE"),
    "TEMP-END": (lambda w, p, c: template(w, p, w.a1, TODAY - timedelta(days=9), TODAY - timedelta(days=1)), None),
    "TEMP-OFF": (lambda w, p, c: template(w, p, w.a1, TODAY, TODAY, status="INACTIVE"), None),
    "EXC-TODAY": (lambda w, p, c: exception(w, p, w.a1, TODAY), "CURRENT"),
    "EXC-FUT": (lambda w, p, c: exception(w, p, w.a1, TODAY + timedelta(days=3)), "FUTURE"),
    "EXC-PAST": (lambda w, p, c: exception(w, p, w.a1, TODAY - timedelta(days=1)), None),
    "EXC-REM": (lambda w, p, c: exception(w, p, w.a1, TODAY + timedelta(days=3), kind="REMOVE"), None),
    "EXC-A2": (lambda w, p, c: exception(w, p, w.a2, TODAY), None),
    "DOC-A1": (lambda w, p, c: doctor(w, p, c, w.a1), "CURRENT"),
    "DOC-ORG": (lambda w, p, c: doctor(w, p, c, None), "CURRENT"),
    "DOC-A2": (lambda w, p, c: doctor(w, p, c, w.a2), None),
    "DOC-FUT": (lambda w, p, c: doctor(w, p, c, w.a1, start=FUTURE), "FUTURE"),
    "DOC-OLD": (lambda w, p, c: doctor(w, p, c, w.a1, start=PAST, end=NOW), None),
    "DOC-OFF": (lambda w, p, c: doctor(w, p, c, w.a1, active=False), None),
    "DOC-NURSE": (lambda w, p, c: doctor(w, p, c, w.a1, role_code="NURSE"), None),
    "NO-LINK": (lambda w, p, c: None, None),
    "CARE-ONLY": (lambda w, p, c: longitudinal(w.factory, w.base, p), None),
}


def rows_of(client, email, path=LIST + "?page_size=100"):
    assert login(client, email).status_code == 200
    response = client.get(path, headers=ORIGIN)
    assert response.status_code == 200, response.text
    return {item["employee_code"]: item for item in response.json()["items"]}, response


@pytest.mark.parametrize("code", CASES)
def test_membership_of_a_site_follows_the_live_links(world, runtime_settings, code):
    build, expected = CASES[code]
    build(world, person(world, code), code)
    with TestClient(identity_app(runtime_settings)) as client:
        site, _ = rows_of(client, HM["a1"])
        org, _ = rows_of(client, HM["org"])
        foreign, _ = rows_of(client, HM["b1"])
    assert code in org and code not in foreign
    assert (code in site) is (expected is not None)
    if expected:
        assert site[code]["membership"] == expected
        assert (site[code]["membership_from"] is not None) is (expected == "FUTURE")


def test_a_current_link_wins_over_a_future_one_and_the_earliest_future_start_is_shown(world, runtime_settings):
    both = person(world, "BOTH"); role(world, both, world.a1); template(world, both, world.a1, TODAY + timedelta(days=5), TODAY + timedelta(days=9))
    later = person(world, "LATER"); role(world, later, world.a1, start=FUTURE)
    template(world, later, world.a1, TODAY + timedelta(days=5), TODAY + timedelta(days=9))
    with TestClient(identity_app(runtime_settings)) as client:
        site, _ = rows_of(client, HM["a1"])
    assert (site["BOTH"]["membership"], site["BOTH"]["membership_from"]) == ("CURRENT", None)
    assert (site["LATER"]["membership"], site["LATER"]["membership_from"]) == ("FUTURE", (TODAY + timedelta(days=5)).isoformat())


def test_the_site_projection_is_minimal_and_never_names_the_other_site(world, runtime_settings):
    shared = person(world, "SHARED")
    role(world, shared, world.a1); role(world, shared, world.a2, code="SECRET-A2-ROLE")
    service(world, shared, world.a1); service(world, shared, world.a2)
    old = person(world, "OLDROLE"); role(world, old, world.a1); role(world, old, world.a1, start=PAST, end=NOW, code="HISTORICAL")
    with TestClient(identity_app(runtime_settings)) as client:
        a1, response = rows_of(client, HM["a1"])
        a2, _ = rows_of(client, HM["a2"])
        org, _ = rows_of(client, HM["org"])
    for row in a1.values():
        assert set(row) == SITE_KEYS
        assert all(set(item) == {"status", "verified", "valid_until"} for item in row["credentials"])
    for hidden in ("R01E-A2", "SECRET-A2-ROLE", "HISTORICAL", "REG-", "NUM-", "ROMA-1", "CRED-1", "OMCEO", "ISSUER-R01E", "staff_public_id", "patient"):
        assert hidden not in response.text, hidden
    assert a1["SHARED"]["also_at_other_sites"] is True and a1["OLDROLE"]["also_at_other_sites"] is False
    assert len(a1["SHARED"]["roles"]) == len(a1["SHARED"]["services"]) == 1
    assert "SHARED" in a2 and a2["SHARED"]["also_at_other_sites"] is True and "OLDROLE" not in a2
    assert a1["SHARED"]["credentials"] == [{"status": "VALID", "verified": True, "valid_until": "2030-01-01"}]
    # organization projection unchanged
    assert {"staff_public_id", "registration_scheme", "registration_number"} <= set(org["SHARED"])
    assert org["SHARED"]["credentials"][0]["credential_number"] == "NUM-SHARED" and len(org["SHARED"]["roles"]) == 2


def test_other_sites_count_only_when_in_force(world, runtime_settings):
    """RV-R01-04 F5: «active elsewhere» is a present fact; a link of another site that starts later does not make it true."""
    later = person(world, "LATER-A2"); role(world, later, world.a1); role(world, later, world.a2, start=FUTURE)
    template(world, later, world.a2, TODAY + timedelta(days=5), TODAY + timedelta(days=9))
    now = person(world, "NOW-A2"); role(world, now, world.a1, start=FUTURE); role(world, now, world.a2)
    with TestClient(identity_app(runtime_settings)) as client:
        site, _ = rows_of(client, HM["a1"])
    assert site["LATER-A2"]["also_at_other_sites"] is False
    assert (site["NOW-A2"]["also_at_other_sites"], site["NOW-A2"]["membership"]) == (True, "FUTURE")


def test_a_future_role_or_service_is_distinguishable_from_a_current_one(world, runtime_settings):
    """RV-R01-04 F4: membership CURRENT may come with links that start later: each item carries its own start."""
    pid = person(world, "MIXED"); role(world, pid, world.a1, code="NOW"); role(world, pid, world.a1, code="LATER", start=FUTURE)
    service(world, pid, world.a1, start=FUTURE)
    with TestClient(identity_app(runtime_settings)) as client:
        site, _ = rows_of(client, HM["a1"])
    assert site["MIXED"]["membership"] == "CURRENT"
    assert {item["code"]: item["valid_from"] for item in site["MIXED"]["roles"]} == {"NOW": None, "LATER": FUTURE.isoformat()}
    assert [item["valid_from"] for item in site["MIXED"]["services"]] == [FUTURE.isoformat()]


def test_a_link_to_a_location_of_another_organization_says_nothing(world, runtime_settings):
    """RV-R01-04 F13: no constraint ties a role to the organization of its location; such a row gives neither membership
    nor «active elsewhere», and the manager of that location does not see the professional."""
    pid = person(world, "CROSSED"); role(world, pid, world.a1); role(world, pid, world.b1, code="CROSS-ORG")
    with TestClient(identity_app(runtime_settings)) as client:
        site, response = rows_of(client, HM["a1"])
        foreign, _ = rows_of(client, HM["b1"])
    assert site["CROSSED"]["also_at_other_sites"] is False and "CROSS-ORG" not in response.text
    assert "CROSSED" not in foreign


def _auditor(world, email, location):
    user_id = create_user(world.factory, email=email, roles=("AUDITOR",))
    with world.factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id, row.location_id = world.org, location
    return email


def test_the_site_auditor_reads_the_site_projection(world, runtime_settings):
    """C09.1 Q02 (replaces RV-R01-04 F13 «the site Auditor keeps the previous projection»): the Auditor of a site reads the
    perimeter and the minimal projection of the Health Manager of that site: no registration or credential numbers."""
    pid = person(world, "ONLY-A2"); role(world, pid, world.a2)
    shared = person(world, "SHARED"); role(world, shared, world.a1); role(world, shared, world.a2, code="SECRET-A2-ROLE")
    email = _auditor(world, "r01e-auditor@example.com", world.a1)
    with TestClient(identity_app(runtime_settings)) as client:
        rows, response = rows_of(client, email)
        credential, structure = counts(client, email)
        manager = rows_of(client, HM["a1"])[0]
        locations = client.get("/api/v2/governance/locations", headers=ORIGIN) if login(client, email).status_code == 200 else None
        rooms = client.get("/api/v2/governance/rooms", headers=ORIGIN)
    assert "ONLY-A2" not in rows and "SHARED" in rows
    assert set(rows) == set(manager)
    assert all(set(r) == SITE_KEYS for r in rows.values())
    assert all(set(i) == {"status", "verified", "valid_until"} for r in rows.values() for i in r["credentials"])
    for hidden in ("SECRET-A2-ROLE", "registration_number", "credential_number", "issuer", "staff_public_id"):
        assert hidden not in response.text, hidden
    assert rows["SHARED"]["membership"] == "CURRENT" and rows["SHARED"]["also_at_other_sites"] is True
    assert response.json()["total"] == len(rows) == credential["total"] == structure["practitioners"]
    # Regression guards only (review F13): locations and rooms were already site-filtered before C09.1; the Q02 checks are the
    # practitioner and staff assertions above.
    assert locations.status_code == 200 and len(locations.json()["items"]) == 1
    assert rooms.status_code == 200 and len({r["location_name"] for r in rooms.json()["items"]}) <= 1


def test_the_organization_auditor_keeps_the_organization_projection(world, runtime_settings):
    """The previous assertions of RV-R01-04 F13, now for the organization Auditor (whole organization, full projection).
    C09.1: the numbers stay visible to the organization Auditor; whether to remove them too is an open decision."""
    pid = person(world, "ONLY-A2"); role(world, pid, world.a2)
    email = _auditor(world, "r01e-auditor-org@example.com", None)
    with TestClient(identity_app(runtime_settings)) as client:
        rows, response = rows_of(client, email)
        credential, structure = counts(client, email)
    assert "ONLY-A2" in rows and {"staff_public_id", "registration_number"} <= set(rows["ONLY-A2"]) and "membership" not in rows["ONLY-A2"]
    assert response.json()["total"] == credential["total"] == structure["practitioners"]


def counts(client, email):
    assert login(client, email).status_code == 200
    credential = client.get("/api/v2/governance/credential-counts", headers=ORIGIN).json()["data"]
    structure = client.get("/api/v2/governance/structure-counts", headers=ORIGIN).json()["data"]
    return credential, structure


def test_totals_pages_and_aggregates_share_the_perimeter_of_the_list_without_double_counting(world, runtime_settings):
    for index in range(3):
        pid = person(world, f"MANY-{index}", credential=False)
        role(world, pid, world.a1); role(world, pid, None, code="GENERAL"); service(world, pid, world.a1)
        template(world, pid, world.a1, TODAY, TODAY)
    only_a2 = person(world, "ONLY-A2", credential=False); role(world, only_a2, world.a2)
    nowhere = person(world, "NOWHERE", credential=False)
    foreign = person(world, "FOREIGN", organization=world.org_b, credential=False); role(world, foreign, world.b1)
    assert nowhere
    with TestClient(identity_app(runtime_settings)) as client:
        for key, missing, total in (("a1", 3, 4), ("a2", 4, 4), ("org", 5, 6), ("b1", 1, 1)):
            rows, response = rows_of(client, HM[key])
            credential, structure = counts(client, HM[key])
            assert response.json()["total"] == len(rows) == credential["total"] == structure["practitioners"] == total, key
            assert credential["counts"]["without"] == missing, key
        seen = []
        for page in range(1, 5):
            items = client.get(f"{LIST}?page={page}&page_size=1", headers=ORIGIN).json()["items"] if login(client, HM["a1"]).status_code == 200 else []
            seen += [item["employee_code"] for item in items]
        assert len(seen) == len(set(seen)) == 4


@pytest.mark.parametrize("model", [Practitioner, StaffMember])
def test_archived_professionals_leave_the_ordinary_list_and_stay_reachable_for_the_organization_manager(world, runtime_settings, model):
    pid = person(world, "GONE"); role(world, pid, world.a1)
    with world.factory.begin() as db:
        target = pid if model is Practitioner else db.get(Practitioner, pid).staff_member_id
        db.execute(update(model).where(model.id == target).values(status="ARCHIVED"))
    with TestClient(identity_app(runtime_settings)) as client:
        for key in ("a1", "org"):
            rows, response = rows_of(client, HM[key])
            assert "GONE" not in rows
            credential, structure = counts(client, HM[key])
            assert response.json()["total"] == credential["total"] == structure["practitioners"]
        archived, _ = rows_of(client, HM["org"], LIST + "?archived=true")
        site_archived, _ = rows_of(client, HM["a1"], LIST + "?archived=true")
    assert set(archived) == {"GONE"}
    assert archived["GONE"]["public_id"] and archived["GONE"]["staff_public_id"]
    assert set(site_archived) <= {"GONE"} and all(set(row) == SITE_KEYS for row in site_archived.values())


def test_inactive_professionals_stay_in_the_list(world, runtime_settings):
    pid = person(world, "PAUSED"); role(world, pid, world.a1)
    with world.factory.begin() as db:
        db.get(Practitioner, pid).status = "INACTIVE"
    with TestClient(identity_app(runtime_settings)) as client:
        rows, _ = rows_of(client, HM["a1"])
    assert rows["PAUSED"]["status"] == "INACTIVE"


def test_a_manipulated_identifier_gives_the_site_manager_nothing_about_another_site(world, runtime_settings):
    pid = person(world, "ELSEWHERE"); role(world, pid, world.a2)
    with world.factory() as db:
        public_id = db.get(Practitioner, pid).public_id
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, HM["a1"]).status_code == 200
        impact = client.get(f"/api/v2/admin/lifecycle/practitioners/{public_id}/impact", headers=ORIGIN)
        with world.factory() as db:
            denied = db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.event_code == "ACCESS_DENIED", AuditEvent.target_public_id == public_id))
        filtered = client.get(f"{LIST}?location_public_id={world.base.location_public_id}&organization_id={world.org_b}", headers=ORIGIN)
    assert (impact.status_code, denied) == (403, 1) and "ELSEWHERE" not in impact.text
    assert filtered.status_code == 200 and "ELSEWHERE" not in filtered.text and "FOREIGN" not in filtered.text


def test_the_operational_directory_of_reception_is_unchanged(world, runtime_settings):
    """F24 concerns the governance projection only: the appointment directory keeps its own contract."""
    email = "r01e-reception@example.com"
    user_id = create_user(world.factory, email=email, roles=("RECEPTION",))
    with world.factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id, row.location_id = world.org, world.a1
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client, email).status_code == 200
        assert client.get(LIST, headers=ORIGIN).status_code == 403
        directory = client.get("/api/v2/practitioners", headers=ORIGIN)
    assert directory.status_code == 200 and directory.json()["items"]
