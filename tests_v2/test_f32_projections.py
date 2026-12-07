"""F32 projection, scope and data-minimization tests."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import User
from app.v2.main import create_app
from app.v2.organization.models import Location, Organization, Patient
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, complete_mfa_for_tests, create_user
from tests_v2.test_encounters import checked_in
from tests_v2.test_organization import organization_fixture, scoped_user


ORIGIN = {"Origin": "http://testserver"}


def application(settings, clock=None):
    return create_app(
        settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=clock or FrozenClock(NOW),
        identity_delivery=InMemoryIdentityDelivery(),
    )


def login(client: TestClient, email: str, context: str = "STAFF") -> dict:
    response = complete_mfa_for_tests(client, client.post(
        "/api/v2/auth/login",
        headers=ORIGIN,
        json={"email": email, "password": PASSWORD, "account_context": context},
    ))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_reception_create_derives_scope_and_rejects_client_scope_override(identity_database, runtime_settings):
    first_id, _ = organization_fixture(identity_database, "F32ONE")
    _second_id, second_public = organization_fixture(identity_database, "F32TWO")
    scoped_user(identity_database, email="f32.reception@example.com", role="RECEPTION", organization_id=first_id)
    with TestClient(application(runtime_settings)) as client:
        context = login(client, "f32.reception@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        payload = {"first_name": "Laura", "last_name": "Rossi", "date_of_birth": "1988-04-03"}
        created = client.post("/api/v2/patients", headers=headers, json=payload)
        assert created.status_code == 201, created.text
        denied = client.post("/api/v2/patients", headers=headers, json={**payload, "organization_public_id": str(second_public)})
        assert denied.status_code == 403
    with identity_database() as db:
        patient = db.scalar(select(Patient).where(Patient.first_name == "Laura"))
        assert patient is not None and patient.organization_id == first_id
    with TestClient(application(runtime_settings)) as anonymous:
        assert anonymous.post("/api/v2/patients", headers=ORIGIN, json=payload).status_code == 401


def test_encounter_projection_is_authoritative_and_denies_unrelated_roles(identity_database, runtime_settings):
    fixture, _doctor, _appointments, _relationships, _encounters, _appointment, encounter = checked_in(identity_database)
    scoped_user(identity_database, email="f32.reception.clinical@example.com", role="RECEPTION", organization_id=fixture.organization_id)
    scoped_user(identity_database, email="f32.auditor@example.com", role="AUDITOR", organization_id=fixture.organization_id)
    scoped_user(identity_database, email="f32.sysadmin@example.com", role="SYSADMIN", organization_id=fixture.organization_id)
    scoped_user(identity_database, email="f32.other.doctor@example.com", role="DOCTOR", organization_id=fixture.organization_id)
    # C03-F08: the encounter was checked in on the visit day, so the API runs on the clinical-chain clock
    with TestClient(application(runtime_settings, _encounters.clock)) as client:
        login(client, "doctor.encounter@example.com")
        response = client.get(f"/api/v2/encounters/{encounter.public_id}")
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["patient"]["display_name"]
        assert data["patient"]["date_of_birth"]
        assert data["appointment"]["service_name"]
        assert data["appointment"]["starts_at"]
        assert data["location"]["name"]
    for email, context in [
        ("f32.reception.clinical@example.com", "STAFF"),
        ("f32.auditor@example.com", "STAFF"),
        ("f32.sysadmin@example.com", "ADMINISTRATION"),
        ("f32.other.doctor@example.com", "STAFF"),
    ]:
        with TestClient(application(runtime_settings, _encounters.clock)) as denied_client:
            login(denied_client, email, context)
            response = denied_client.get(f"/api/v2/encounters/{encounter.public_id}")
            assert response.status_code in {403, 404}


def test_governance_projections_are_scoped_and_contain_no_clinical_body(identity_database, runtime_settings):
    first_id, _ = organization_fixture(identity_database, "F32GOV1")
    second_id, _ = organization_fixture(identity_database, "F32GOV2")
    scoped_user(identity_database, email="f32.manager@example.com", role="HEALTH_MANAGER", organization_id=first_id)
    scoped_user(identity_database, email="f32.manager.other@example.com", role="HEALTH_MANAGER", organization_id=second_id)
    scoped_user(identity_database, email="f32.reception.gov@example.com", role="RECEPTION", organization_id=first_id)
    with identity_database.begin() as db:
        db.add(Patient(organization_id=second_id, first_name="Hidden", last_name="Patient", date_of_birth=date(1990, 1, 1), status="ACTIVE", created_at=NOW, updated_at=NOW))
    with TestClient(application(runtime_settings)) as manager:
        login(manager, "f32.manager@example.com")
        organization = manager.get("/api/v2/governance/organization")
        assert organization.status_code == 200
        assert organization.json()["data"]["code"] == "F32GOV1"
        relationships = manager.get("/api/v2/governance/care-relationships")
        assert relationships.status_code == 200
        serialized = relationships.text.lower()
        assert "report_body" not in serialized and "observation" not in serialized
    with TestClient(application(runtime_settings)) as reception:
        login(reception, "f32.reception.gov@example.com")
        assert reception.get("/api/v2/governance/organization").status_code == 403
    with TestClient(application(runtime_settings)) as anonymous:
        assert anonymous.get("/api/v2/governance/services").status_code == 401


def test_administration_projection_is_metadata_only_and_auditor_is_minimized(identity_database, runtime_settings):
    organization_id, _ = organization_fixture(identity_database, "F32ADMIN")
    scoped_user(identity_database, email="f32.admin@example.com", role="SYSADMIN", organization_id=organization_id)
    target_id = scoped_user(identity_database, email="f32.target@example.com", role="NURSE", organization_id=organization_id)
    scoped_user(identity_database, email="f32.audit.users@example.com", role="AUDITOR", organization_id=organization_id)
    with identity_database() as db:
        target_public_id = db.get(User, target_id).public_id
    with TestClient(application(runtime_settings)) as target:
        login(target, "f32.target@example.com")
    with TestClient(application(runtime_settings)) as admin:
        login(admin, "f32.admin@example.com", "ADMINISTRATION")
        detail = admin.get(f"/api/v2/admin/users/{target_public_id}")
        assert detail.status_code == 200, detail.text
        data = detail.json()["data"]
        assert data["assignment"]["role_code"] == "NURSE"
        assert "sessions" not in data
        sessions = admin.get(f"/api/v2/admin/users/{target_public_id}/sessions", params={"page": 1, "page_size": 1})
        assert sessions.status_code == 200
        assert sessions.json()["total"] == 1
        assert set(sessions.json()["items"][0]) == {"public_id", "last_seen_at", "idle_expires_at", "absolute_expires_at"}
        assert not any(key in detail.text.lower() for key in ("token_hash", "csrf_token", "password_hash"))
        options = admin.get("/api/v2/admin/provisioning-options")
        assert options.status_code == 200
        codes = {row["code"] for row in options.json()["data"]["roles"]}
        assert "PATIENT" not in codes and "SYSADMIN" not in codes
    with TestClient(application(runtime_settings)) as auditor:
        login(auditor, "f32.audit.users@example.com")
        detail = auditor.get(f"/api/v2/admin/users/{target_public_id}")
        assert detail.status_code == 200
        assert set(detail.json()["data"]) == {"public_id", "status"}
        assert auditor.get(f"/api/v2/admin/users/{target_public_id}/sessions").status_code == 403


def test_provisioning_disambiguates_homonymous_scopes_without_expanding_access(identity_database, runtime_settings):
    first_id, _ = organization_fixture(identity_database, "F731A")
    second_id, _ = organization_fixture(identity_database, "F731B")
    with identity_database.begin() as db:
        for identifier in (first_id, second_id):
            db.get(Organization, identifier).name = "Centro omonimo"
        sites = [Location(organization_id=identifier, code=code, name="Sede omonima", status="ACTIVE",
                          created_at=NOW, updated_at=NOW)
                 for identifier, code in ((first_id, "NORD"), (first_id, "SUD"), (second_id, "EST"))]
        db.add_all(sites)
        db.flush()
        first_site = sites[0].id
    create_user(identity_database, email="f731.global@example.com", roles=("SYSADMIN",))
    scoped_user(identity_database, email="f731.scoped@example.com", role="SYSADMIN", organization_id=first_id, location_id=first_site)
    reception_id = scoped_user(identity_database, email="f731.reception@example.com", role="RECEPTION",
                               organization_id=first_id, location_id=first_site)
    with identity_database() as db:
        reception_public_id = db.get(User, reception_id).public_id
    app = application(runtime_settings)
    with TestClient(app) as admin:
        login(admin, "f731.global@example.com", "ADMINISTRATION")
        response = admin.get("/api/v2/admin/provisioning-options")
        assert response.status_code == 200
        data = response.json()["data"]
        assert {row["code"] for row in data["organizations"]} == {"F731A", "F731B"}
        assert {row["code"] for row in data["locations"]} == {"NORD", "SUD", "EST"}
        assignment = admin.get(f"/api/v2/admin/users/{reception_public_id}").json()["data"]["assignment"]
        assert (assignment["organization_code"], assignment["location_code"]) == ("F731A", "NORD")
    with TestClient(app) as scoped:
        login(scoped, "f731.scoped@example.com", "ADMINISTRATION")
        data = scoped.get("/api/v2/admin/provisioning-options").json()["data"]
        assert [row["code"] for row in data["organizations"]] == ["F731A"]
        assert [row["code"] for row in data["locations"]] == ["NORD"]
    with TestClient(app) as reception:
        login(reception, "f731.reception@example.com")
        assert reception.get("/api/v2/admin/provisioning-options").status_code == 403


def test_report_listing_filter_stays_within_authorized_encounter_scope(identity_database, runtime_settings):
    _fixture, _doctor, _appointments, _relationships, _encounters, _appointment, encounter = checked_in(identity_database)
    with TestClient(application(runtime_settings, _encounters.clock)) as client:
        context = login(client, "doctor.encounter@example.com")
        mutation_headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        encounter_detail = client.get(f"/api/v2/encounters/{encounter.public_id}")
        started = client.post(
            f"/api/v2/encounters/{encounter.public_id}/start",
            headers={**mutation_headers, "If-Match": encounter_detail.headers["ETag"]},
        )
        assert started.status_code == 200, started.text
        created = client.post(
            f"/api/v2/encounters/{encounter.public_id}/reports",
            headers=mutation_headers,
            json={"report_type": "VISIT_REPORT", "body": "Clinical report"},
        )
        assert created.status_code == 201, created.text
        visible = client.get("/api/v2/reports", params={"encounter_public_id": str(encounter.public_id)})
        assert visible.status_code == 200
        assert visible.json()["total"] == 1
        assert visible.json()["items"][0]["encounter_public_id"] == str(encounter.public_id)
        unrelated = client.get("/api/v2/reports", params={"encounter_public_id": str(uuid4())})
        assert unrelated.status_code == 200
        assert unrelated.json()["total"] == 0
