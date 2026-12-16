"""C07 DEC-C07-01 (option A): a site-bound Health Manager manages only resources whose effects stay inside its site.

Refused with 403 and an ACCESS_DENIED audit row (permission code, reason OUT_OF_SCOPE, no free text) for a site-bound
Health Manager: organization lifecycle, creating a site, organization-shared services (create, status, lifecycle),
organization-level StaffMember/Practitioner status and practitioner creation, professional credentials (global effect),
organization clinical codes. Global catalogues (specialties: no organization) have no authorized role among the
existing grants: refused to every Health Manager, organization-wide included (C08 backlog). The organization-wide
Health Manager keeps its own organization's operations. No RBAC grant is added or removed.
"""
from __future__ import annotations

from datetime import date

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import HealthcareService, Organization, Practitioner, Specialty, StaffMember
from tests_v2.identity_support import create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login

SITE = "c07-perimeter-site@example.com"
ORG = "c07-perimeter-org@example.com"


@pytest.fixture
def perimeter(identity_database):
    scenario = build_scheduling_fixture(identity_database)
    for email, location_id in ((SITE, scenario.location_id), (ORG, None)):
        user_id = create_user(identity_database, email=email, roles=("HEALTH_MANAGER",))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id = scenario.organization_id
            assignment.location_id = location_id
    with identity_database() as db:
        practitioner = db.get(Practitioner, scenario.practitioner_id)
        staff = db.get(StaffMember, practitioner.staff_member_id)
        ids = {"specialty": db.scalar(select(Specialty.public_id).where(Specialty.code == "CARD")),
               "specialty_version": db.scalar(select(Specialty.version).where(Specialty.code == "CARD")),
               "staff": staff.public_id, "staff_version": staff.version,
               "practitioner_version": practitioner.version,
               "service_version": db.scalar(select(HealthcareService.version).where(HealthcareService.id == scenario.service_id)),
               "organization_version": db.get(Organization, scenario.organization_id).version}
    return scenario, ids


def _headers(client, email):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _denials(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED"))


# R01-C: the deactivation of a professional carries the confirmed counts; this fixture has no activity.
NO_ACTIVITY = dict.fromkeys(("future_appointments", "open_encounters", "active_care_relationships", "nurse_assignments", "own_participations"), 0)


def _requests(scenario, ids):
    s, i = scenario, ids
    lifecycle = "/api/v2/admin/lifecycle"
    return {
        "organization-inactivate": ("post", f"{lifecycle}/organizations/{s.organization_public_id}/inactivate", {"reason_code": "QA"},
                                    f'"organization:{s.organization_public_id}:{i["organization_version"]}"'),
        "location-create": ("post", "/api/v2/admin/locations", {"organization_public_id": str(s.organization_public_id), "code": "C07-NEW", "name": "Nuova sede"}, None),
        "service-create": ("post", "/api/v2/admin/services", {"organization_public_id": str(s.organization_public_id), "specialty_public_id": str(i["specialty"]),
                                                                "code": "C07-SRV", "name": "Servizio C07", "duration_minutes": 20}, None),
        "service-status": ("patch", f"/api/v2/admin/services/{s.service_public_id}/status", {"status": "INACTIVE"}, f'"service:{s.service_public_id}:{i["service_version"]}"'),
        "service-lifecycle": ("post", f"{lifecycle}/services/{s.service_public_id}/inactivate", {"reason_code": "QA"}, f'"service:{s.service_public_id}:{i["service_version"]}"'),
        "staff-lifecycle": ("post", f"{lifecycle}/staff/{i['staff']}/inactivate", {"reason_code": "ADMINISTRATIVE_CORRECTION", "expected_counts": NO_ACTIVITY}, f'"staff:{i["staff"]}:{i["staff_version"]}"'),
        "practitioner-lifecycle": ("post", f"{lifecycle}/practitioners/{s.practitioner_public_id}/inactivate", {"reason_code": "ADMINISTRATIVE_CORRECTION", "expected_counts": NO_ACTIVITY},  # I7 closed list
                                   f'"practitioner:{s.practitioner_public_id}:{i["practitioner_version"]}"'),
        "practitioner-create": ("post", "/api/v2/admin/practitioners", {"staff_public_id": str(i["staff"]), "registration_scheme": "OMCEO", "registration_number": "C07-2"}, None),
        "credential-create": ("post", "/api/v2/admin/credentials", {"practitioner_public_id": str(s.practitioner_public_id), "issuer": "OMCEO", "credential_number": "C07-CRED",
                                                                     "valid_from": date(2026, 1, 1).isoformat(), "valid_until": date(2027, 1, 1).isoformat()}, None),
        "clinical-code-create": ("post", "/api/v2/admin/clinical-codes", {"organization_public_id": str(s.organization_public_id), "category": "OBSERVATION",
                                                                           "system": "urn:salus:qa", "code": "C07-1", "version_label": "1", "display": "Codice QA"}, None),
        "specialty-create": ("post", "/api/v2/admin/specialties", {"code": "C07-SPEC", "name": "Specialita C07"}, None),
        "specialty-lifecycle": ("post", f"{lifecycle}/specialties/{i['specialty']}/inactivate", {"reason_code": "QA"}, f'"specialty:{i["specialty"]}:{i["specialty_version"]}"'),
    }


def _send(client, headers, request):
    method, path, body, etag = request
    return getattr(client, method)(path, json=body, headers={**headers, **({"If-Match": etag} if etag else {})})


SITE_REFUSED = ["organization-inactivate", "location-create", "service-create", "service-status", "service-lifecycle",
                "staff-lifecycle", "practitioner-lifecycle", "practitioner-create", "credential-create", "clinical-code-create",
                "specialty-create", "specialty-lifecycle"]


@pytest.mark.parametrize("case", SITE_REFUSED)
def test_site_bound_manager_is_refused_outside_its_site_with_audit(perimeter, identity_database, runtime_settings, case):
    scenario, ids = perimeter
    before = _denials(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        response = _send(client, _headers(client, SITE), _requests(scenario, ids)[case])
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "FORBIDDEN"
    assert _denials(identity_database) == before + 1
    with identity_database() as db:
        row = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED").order_by(AuditEvent.id.desc())).first()
    assert row.metadata_json["reason_code"] == "OUT_OF_SCOPE"
    assert set(row.metadata_json) == {"permission_code", "reason_code"}


@pytest.mark.parametrize("case", ["specialty-create", "specialty-lifecycle"])
def test_global_catalogue_is_refused_to_the_organization_manager_too(perimeter, identity_database, runtime_settings, case):
    scenario, ids = perimeter
    before = _denials(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        response = _send(client, _headers(client, ORG), _requests(scenario, ids)[case])
    assert response.status_code == 403, response.text
    assert _denials(identity_database) == before + 1


@pytest.mark.parametrize("case, status", [("location-create", 201), ("service-create", 201), ("service-status", 200),
                                          ("staff-lifecycle", 200), ("practitioner-lifecycle", 200), ("credential-create", 201),
                                          ("clinical-code-create", 201), ("organization-inactivate", 200)])
def test_organization_manager_keeps_its_organization_operations(perimeter, identity_database, runtime_settings, case, status):
    scenario, ids = perimeter
    with TestClient(identity_app(runtime_settings)) as client:
        response = _send(client, _headers(client, ORG), _requests(scenario, ids)[case])
    assert response.status_code == status, response.text


def test_site_bound_manager_keeps_its_own_site_operations(perimeter, identity_database, runtime_settings):
    scenario, _ids = perimeter
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, SITE)
        room = client.post("/api/v2/admin/rooms", headers=headers, json={"location_public_id": str(scenario.location_public_id),
                                                                         "code": "C07-R9", "name": "Stanza C07", "room_type": "GENERAL", "capacity": 1})
    assert room.status_code == 201, room.text
