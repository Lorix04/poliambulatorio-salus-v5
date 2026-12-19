"""C08-B (Q03, Q04): the perimeter of a site-bound Health Manager on the staff directory and on the practitioner writes.

Q04: GET /staff and GET /practitioners give a site manager only the pertinent people, filtered before totals and pages.
Q03: the first link between a practitioner and a site belongs to the organization manager: a site manager writes only on a
practitioner already pertinent to the site; a foreign one is the same 404 as an unknown one, audited as ACCESS_DENIED, with
nothing written. Everything goes through the API. Synthetic data: organization A (A1, A2), organization B (B1).
"""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.clinical.models import CareRelationship
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import (HealthcareService, Location, Practitioner, PractitionerRole, PractitionerService,
                                        StaffMember)
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_r01_site_projection import FUTURE, HM, PAST, TODAY, doctor, exception, person, role, service, template, world  # noqa: F401

STAFF, DIRECTORY = "/api/v2/staff", "/api/v2/practitioners"


def employee(world, code, *, role_code=None, location=None, organization=None, start=None, end=None, current=True,
             user_status=None, staff_status="ACTIVE"):
    """A StaffMember without a Practitioner, with or without an account."""
    user_id = None
    if role_code:
        user_id = create_user(world.factory, email=f"c08-{code.lower()}@example.com", roles=(role_code,))
    with world.factory.begin() as db:
        if user_id:
            row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            row.organization_id, row.location_id = organization or world.org, location
            row.valid_from, row.valid_until, row.active, row.is_current = start, end, current, current
            if user_status:
                db.get(User, user_id).status = user_status
        db.add(StaffMember(organization_id=organization or world.org, user_id=user_id, employee_code=code, first_name="Prova",
                           last_name=code, email=f"staff-{code.lower()}@example.com", status=staff_status, created_at=NOW, updated_at=NOW))


def codes(client, email, url=STAFF, key="employee_code", size=100):
    assert login(client, email).status_code == 200
    body = client.get(f"{url}?page_size={size}", headers=ORIGIN)
    assert body.status_code == 200, body.text
    return {row[key] for row in body.json()["items"]}, body.json()


# code -> (builder, visible at A1)
PEOPLE = {
    "REC-A1": (dict(role_code="RECEPTION", location="a1"), True),
    "REC-A2": (dict(role_code="RECEPTION", location="a2"), False),
    "REC-ORG": (dict(role_code="RECEPTION", location=None), True),
    "NUR-A1": (dict(role_code="NURSE", location="a1"), True),
    "NUR-A2": (dict(role_code="NURSE", location="a2"), False),
    "NUR-OLD": (dict(role_code="NURSE", location="a1", start=PAST, end=NOW), False),
    "NUR-FUT": (dict(role_code="NURSE", location="a1", start=FUTURE), False),
    "NUR-END": (dict(role_code="NURSE", location="a1", current=False), False),
    "NUR-SUSP": (dict(role_code="NURSE", location="a1", user_status="SUSPENDED"), True),
    "NUR-B1": (dict(role_code="NURSE", location="b1", organization="org_b"), False),
    "NO-USER": (dict(), False),
    "ARCHIVED": (dict(role_code="NURSE", location="a1", staff_status="ARCHIVED"), False),
}


def populate(world):
    for code, (options, _) in PEOPLE.items():
        options = {key: getattr(world, value) if key in ("location", "organization") and value else value for key, value in options.items()}
        employee(world, code, **options)


def test_the_site_manager_reads_only_the_pertinent_staff_and_total_and_pages_follow(world, runtime_settings):
    populate(world)
    role(world, person(world, "PRA-A1"), world.a1)
    role(world, person(world, "PRA-A2"), world.a2)
    person(world, "PRA-NONE")
    expected = {code for code, (_, visible) in PEOPLE.items() if visible} | {"PRA-A1", "DOC-1"}
    with TestClient(identity_app(runtime_settings)) as client:
        found, body = codes(client, HM["a1"])
        assert found == expected
        assert body["total"] == len(expected)
        paged = set()
        for page in range(1, 10):
            part = client.get(f"{STAFF}?page_size=2&page={page}", headers=ORIGIN).json()
            assert part["total"] == len(expected)
            paged |= {row["employee_code"] for row in part["items"]}
            if not part["items"]:
                break
        assert paged == expected
        other, _ = codes(client, HM["a2"])
    assert {"REC-A2", "NUR-A2", "PRA-A2", "REC-ORG"} <= other and not {"REC-A1", "NUR-A1", "PRA-A1", "DOC-1"} & other


def _auditor(world, email, location):
    user_id = create_user(world.factory, email=email, roles=("AUDITOR",))
    with world.factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id, row.location_id = world.org, location
    return email


def test_the_organization_manager_and_the_organization_auditor_keep_the_whole_staff(world, runtime_settings):
    """C09.1 Q02: before C09.1 this test used an Auditor bound to A1; the whole organization is now the read of the
    organization Auditor only (the site Auditor is in the next test). Same assertions as before."""
    populate(world)
    auditor = _auditor(world, "c08-auditor@example.com", None)
    expected = {code for code in PEOPLE if code not in ("NUR-B1", "ARCHIVED")} | {"DOC-1"}
    with TestClient(identity_app(runtime_settings)) as client:
        for email in (HM["org"], auditor):
            found, body = codes(client, email)
            assert found == expected and body["total"] == len(expected), email
        assert codes(client, HM["b1"])[0] == {"NUR-B1"}


def test_the_site_auditor_reads_the_staff_and_the_directory_of_the_site_manager(world, runtime_settings):
    """C09.1 Q02: the Auditor of a site has the perimeter of the Health Manager of the same site, on totals and pages too.
    Mutation N16 (C09.1 review) survived the first version: PRA-A2 had no enabled service, so the directory left it out
    whatever the site filter. It now has an organization-wide service (not pertinent to A1, R01 «SERV-ORG») and the
    organization manager's directory is the positive control."""
    populate(world)
    role(world, person(world, "PRA-A1"), world.a1)
    pra_a2 = person(world, "PRA-A2")
    role(world, pra_a2, world.a2)
    service(world, pra_a2, None)
    auditor = _auditor(world, "c08-auditor-a1@example.com", world.a1)
    expected = {code for code, (_, visible) in PEOPLE.items() if visible} | {"PRA-A1", "DOC-1"}
    with TestClient(identity_app(runtime_settings)) as client:
        found, body = codes(client, auditor)
        assert found == expected and body["total"] == len(expected)
        paged = set()
        for page in range(1, 10):
            part = client.get(f"{STAFF}?page_size=2&page={page}", headers=ORIGIN).json()
            assert part["total"] == len(expected)
            paged |= {row["employee_code"] for row in part["items"]}
            if not part["items"]:
                break
        assert paged == expected
        assert not {"REC-A2", "NUR-A2", "PRA-A2", "NUR-B1", "ARCHIVED"} & found
        directory = codes(client, auditor, url=DIRECTORY, key="last_name")[0]
        assert codes(client, HM["a1"])[0] == found
        assert codes(client, HM["a1"], url=DIRECTORY, key="last_name")[0] == directory
        assert "PRA-A2" not in directory
        assert "PRA-A2" in codes(client, HM["org"], url=DIRECTORY, key="last_name")[0]      # positive control


def test_the_archived_staff_is_a_separate_list_in_the_same_perimeter(world, runtime_settings):
    """RV1-1: an archived person leaves the ordinary list and is still found, or nobody could restore them."""
    employee(world, "ARC-A1", role_code="NURSE", location=world.a1, staff_status="ARCHIVED")
    employee(world, "ARC-A2", role_code="NURSE", location=world.a2, staff_status="ARCHIVED")
    employee(world, "LIVE-A1", role_code="NURSE", location=world.a1)
    for code, site in (("ARC-P1", world.a1), ("ARC-P2", world.a2)):      # practitioners, known to a site only through their links
        pid = person(world, code); service(world, pid, site)
        with world.factory.begin() as db:
            db.get(StaffMember, db.get(Practitioner, pid).staff_member_id).status = "ARCHIVED"
    with TestClient(identity_app(runtime_settings)) as client:
        for email, expected in ((HM["org"], {"ARC-A1", "ARC-A2", "ARC-P1", "ARC-P2"}), (HM["a1"], {"ARC-A1", "ARC-P1"}), (HM["b1"], set())):
            assert login(client, email).status_code == 200
            body = client.get(f"{STAFF}?archived=true&page_size=100", headers=ORIGIN).json()
            assert {row["employee_code"] for row in body["items"]} == expected and body["total"] == len(expected), email
            assert not expected & codes(client, email)[0]


def test_the_publishable_directory_of_the_site_manager_has_only_pertinent_practitioners(world, runtime_settings):
    """A service without a site makes a practitioner publishable but is not membership (R01-D06)."""
    service(world, person(world, "SERV-ORG"), None)
    service(world, person(world, "SERV-A2"), world.a2)
    both = person(world, "BOTH")
    service(world, both, world.a1); service(world, both, world.a2)
    reception = "c08-reception@example.com"                # bound to the same site, and not narrowed (api-contracts.md)
    user_id = create_user(world.factory, email=reception, roles=("RECEPTION",))
    with world.factory.begin() as db:
        row = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        row.organization_id, row.location_id = world.org, world.a1
    with TestClient(identity_app(runtime_settings)) as client:
        site, body = codes(client, HM["a1"], DIRECTORY, "last_name")
        whole, _ = codes(client, HM["org"], DIRECTORY, "last_name")
        # whoever offers a service without a site is still bookable at the desk: the reading the Reception already had
        assert codes(client, reception, DIRECTORY, "last_name")[0] == whole - {"SERV-A2"}
    assert site == {"BOTH", "Lovelace"} and body["total"] == 2
    assert whole == {"BOTH", "SERV-ORG", "SERV-A2", "Lovelace"}


# ---------------------------------------------------------------------------------------------------------------- Q03

WRITES = ("role", "service", "template", "exception-ADD", "exception-REMOVE")
TABLES = (PractitionerRole, PractitionerService, AvailabilityTemplate, AvailabilityException)


def request_of(world, kind, practitioner_public_id, location_id):
    with world.factory() as db:
        place = str(db.get(Location, location_id).public_id)
        # A second service: the fixture practitioner already holds the first one at A1 (unique scope).
        offered = str(db.get(HealthcareService, world.service).public_id)
    base = {"practitioner_public_id": str(practitioner_public_id), "location_public_id": place}
    if kind == "role":
        return "/api/v2/admin/practitioner-roles", {**base, "code": "C08_QA"}
    if kind == "service":
        return "/api/v2/admin/practitioner-services", {**base, "service_public_id": offered}
    if kind == "template":
        return "/api/v2/admin/availability-templates", {
            **base, "weekday": 5, "local_start": "14:00", "local_end": "16:00", "valid_from": str(TODAY), "valid_until": str(TODAY + timedelta(days=60))}
    return "/api/v2/admin/availability-exceptions", {
        **base, "local_date": str(TODAY + timedelta(days=3)), "local_start": "14:00", "local_end": "15:00",
        "kind": kind.split("-")[1], "reason": "Prova sintetica"}


def signed_in(client, email):
    answer = login(client, email)
    assert answer.status_code == 200, answer.text
    return {**ORIGIN, "X-CSRF-Token": answer.json()["data"]["csrf_token"]}


def public(world, pid):
    with world.factory() as db:
        return db.get(Practitioner, pid).public_id


def state(world, target=None):
    with world.factory() as db:
        rows = tuple(db.scalar(select(func.count()).select_from(table)) for table in TABLES)
        denied = select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED")
        return rows, db.scalar(denied.where(AuditEvent.target_public_id == target) if target else denied)


FOREIGN = {
    "none": lambda world, pid: None,
    "other-site": lambda world, pid: role(world, pid, world.a2),
    "ended": lambda world, pid: role(world, pid, world.a1, start=PAST, end=NOW),
    "revoked": lambda world, pid: role(world, pid, world.a1, status="REVOKED"),
    "service-without-site": lambda world, pid: service(world, pid, None),
    "remove-exception-only": lambda world, pid: exception(world, pid, world.a1, TODAY + timedelta(days=3), kind="REMOVE"),
}


@pytest.mark.parametrize("kind", WRITES)
@pytest.mark.parametrize("link", FOREIGN)
def test_a_site_manager_cannot_create_the_first_link_of_a_practitioner(world, runtime_settings, kind, link):
    pid = person(world, "FOREIGN-Q03")
    FOREIGN[link](world, pid)
    target = public(world, pid)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        rows, denied = state(world, target)
        url, payload = request_of(world, kind, target, world.a1)
        refused = client.post(url, json=payload, headers=headers)
        unknown_id = uuid4()
        unknown = client.post(url, json={**payload, "practitioner_public_id": str(unknown_id)}, headers=headers)
        assert state(world, unknown_id)[1] == 1, "an unknown identifier leaves the same trace: no oracle in the timing or in the audit"
    assert (refused.status_code, refused.json()["code"]) == (404, "RESOURCE_NOT_FOUND"), refused.text
    assert unknown.status_code == 404
    same = lambda body: {key: value for key, value in body.items() if key not in ("request_id", "instance", "timestamp")}
    assert same(refused.json()) == same(unknown.json())
    assert state(world, target) == (rows, denied + 1)


@pytest.mark.parametrize("kind", WRITES)
def test_the_organization_manager_creates_the_first_link_and_then_the_site_manager_may_write(world, runtime_settings, kind):
    pid = person(world, "SHARED-Q03")
    target = public(world, pid)
    with TestClient(identity_app(runtime_settings)) as client:
        url, payload = request_of(world, "role", target, world.a1)
        headers = signed_in(client, HM["org"])
        assert client.post(url, json={**payload, "code": "FIRST"}, headers=headers).status_code == 201
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, kind, target, world.a1)
        answer = client.post(url, json=payload, headers=headers)
    assert answer.status_code == 201, answer.text


@pytest.mark.parametrize("kind", WRITES)
def test_a_practitioner_of_another_organization_is_the_same_404_for_every_manager(world, runtime_settings, kind):
    pid = person(world, "B-Q03", organization=world.org_b)
    role(world, pid, world.b1)
    target = public(world, pid)
    with TestClient(identity_app(runtime_settings)) as client:
        for email, events in ((HM["a1"], 1), (HM["org"], 1)):      # C09: one event for either manager (before: 0 for the organization's)
            headers = signed_in(client, email)
            rows, denied = state(world, target)
            url, payload = request_of(world, kind, target, world.a1)
            answer = client.post(url, json=payload, headers=headers)
            assert (answer.status_code, answer.json()["code"]) == (404, "RESOURCE_NOT_FOUND"), (email, answer.text)
            assert state(world, target)[0] == rows
            assert state(world, target)[1] == denied + events, email


@pytest.mark.parametrize("link", ["doctor", "future-role", "template", "add-exception"])
def test_every_live_link_of_the_site_lets_its_manager_write(world, runtime_settings, link):
    pid = person(world, "LIVE-Q03")
    {"doctor": lambda: doctor(world, pid, "LIVE-Q03", world.a1), "future-role": lambda: role(world, pid, world.a1, start=FUTURE),
     "template": lambda: template(world, pid, world.a1, TODAY, TODAY + timedelta(days=5)),
     "add-exception": lambda: exception(world, pid, world.a1, TODAY)}[link]()
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, "role", public(world, pid), world.a1)
        assert client.post(url, json=payload, headers=headers).status_code == 201
        # The same person stays foreign to the manager of the other site.
        headers = signed_in(client, HM["a2"])
        url, payload = request_of(world, "role", public(world, pid), world.a2)
        assert client.post(url, json=payload, headers=headers).status_code == 404


def test_when_the_last_link_ends_the_site_manager_needs_the_organization_again(world, runtime_settings):
    pid = person(world, "LAST-Q03")
    template(world, pid, world.a1, TODAY, TODAY + timedelta(days=5))
    target = public(world, pid)
    with world.factory() as db:
        rule = db.scalar(select(AvailabilityTemplate).where(AvailabilityTemplate.practitioner_id == pid))
        rule_id, version = rule.public_id, rule.version
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        ended = client.post(f"/api/v2/governance/availability-rules/template/{rule_id}/deactivate",
                            json={"reason_code": "SCHEDULE_CHANGED", "expected_conflicts": 0},
                            headers={**headers, "If-Match": f'"availability-template:{rule_id}:{version}"'})
        assert ended.status_code == 200, ended.text
        url, payload = request_of(world, "template", target, world.a1)
        assert client.post(url, json=payload, headers=headers).status_code == 404


# ------------------------------------------------------------------------------------------------------ R01-BL-04


def care_request(world, practitioner_public_id):
    return "/api/v2/care-relationships/longitudinal", {
        "activation": "NOW", "patient_public_id": str(world.base.patient_public_id), "practitioner_public_id": str(practitioner_public_id),
        "valid_until": (NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"}


@pytest.mark.parametrize("link", FOREIGN)
def test_a_site_manager_learns_nothing_from_a_care_relationship_with_a_foreign_practitioner(world, runtime_settings, link):
    """The refusal of a recipient without a Doctor assignment (409) told a foreign practitioner from an unknown identifier."""
    pid = person(world, "CARE-BL04")
    FOREIGN[link](world, pid)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        url, payload = care_request(world, public(world, pid))
        refused = client.post(url, json=payload, headers=headers)
        unknown = client.post(url, json={**payload, "practitioner_public_id": str(uuid4())}, headers=headers)
        same = lambda body: {key: value for key, value in body.items() if key not in ("request_id", "instance", "timestamp")}
        assert (refused.status_code, unknown.status_code) == (404, 404), refused.text
        assert same(refused.json()) == same(unknown.json())
        # The organization manager, who sees the practitioner, keeps the explicit refusal.
        headers = signed_in(client, HM["org"])
        with world.factory() as db:
            payload["location_public_id"] = str(db.get(Location, world.a1).public_id)
        assert client.post(url, json=payload, headers=headers).status_code == 409
    with world.factory() as db:
        assert db.scalar(select(func.count()).select_from(CareRelationship)) == 0


def test_a_pertinent_practitioner_without_a_doctor_assignment_is_still_an_explicit_refusal(world, runtime_settings):
    pid, able = person(world, "CARE-ROLE"), person(world, "CARE-DOC")
    role(world, pid, world.a1)
    doctor(world, able, "CARE-DOC", world.a1)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["a1"])
        url, payload = care_request(world, public(world, pid))
        assert client.post(url, json=payload, headers=headers).status_code == 409
        assert client.post(url, json={**payload, "practitioner_public_id": str(public(world, able))}, headers=headers).status_code == 201


def test_a_practitioner_is_not_created_on_the_staff_of_another_organization_and_nothing_tells_it_exists(world, runtime_settings):
    employee(world, "STAFF-B", organization=world.org_b)
    with world.factory() as db:
        foreign = db.scalar(select(StaffMember.public_id).where(StaffMember.employee_code == "STAFF-B"))
        before = db.scalar(select(func.count()).select_from(Practitioner))
    with TestClient(identity_app(runtime_settings)) as client:
        headers = signed_in(client, HM["org"])
        answers = [client.post("/api/v2/admin/practitioners", json={"staff_public_id": str(target), "registration_scheme": "QA",
                                                                   "registration_number": f"BL04-{index}"}, headers=headers)
                   for index, target in enumerate((foreign, uuid4()))]
    assert [(answer.status_code, answer.json()["code"]) for answer in answers] == [(404, "RESOURCE_NOT_FOUND")] * 2, answers[0].text
    with world.factory() as db:
        assert db.scalar(select(func.count()).select_from(Practitioner)) == before
