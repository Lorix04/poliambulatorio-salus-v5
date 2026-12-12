"""Adversarial HTTP checks for the F32 projection boundaries."""
from datetime import timedelta
from sqlalchemy import select
from fastapi.testclient import TestClient

from app.v2.identity.models import Session, User, UserRole
from app.v2.organization.models import Organization
from tests_v2.identity_support import NOW, grant_portal_link
from tests_v2.test_f32_projections import application, login, ORIGIN
from tests_v2.test_organization import organization_fixture, scoped_user


def test_auditor_cannot_infer_hidden_identity_fields_by_search(identity_database, runtime_settings):
    org, _ = organization_fixture(identity_database)
    scoped_user(identity_database, email="audit.gate@example.com", role="AUDITOR", organization_id=org)
    scoped_user(identity_database, email="hidden.identity@example.com", role="NURSE", organization_id=org)
    with TestClient(application(runtime_settings)) as client:
        login(client, "audit.gate@example.com")
        assert client.get("/api/v2/admin/users", params={"q": "hidden.identity@example.com"}).status_code == 403
        assert client.get("/api/v2/admin/users", params={"q": "nonexistent@example.com"}).status_code == 403
        assert client.get("/api/v2/admin/users", params={"role_code": "NURSE"}).status_code == 403


def test_reception_cannot_read_governance_service_inventory(identity_database, runtime_settings):
    org, _ = organization_fixture(identity_database)
    scoped_user(identity_database, email="reception.gate@example.com", role="RECEPTION", organization_id=org)
    with TestClient(application(runtime_settings)) as client:
        login(client, "reception.gate@example.com")
        assert client.get("/api/v2/services").status_code == 200
        assert client.get("/api/v2/governance/services").status_code == 403


def test_reception_create_rejects_inactive_organization_and_historical_assignment(identity_database, runtime_settings):
    org, _ = organization_fixture(identity_database)
    user_id = scoped_user(identity_database, email="reception.gate@example.com", role="RECEPTION", organization_id=org)
    with TestClient(application(runtime_settings)) as client:
        session = login(client, "reception.gate@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": session["csrf_token"]}
        payload = {"first_name": "Synthetic", "last_name": "Patient", "date_of_birth": "1990-01-01"}
        with identity_database.begin() as db:
            db.get(Organization, org).status = "INACTIVE"
        assert client.post("/api/v2/patients", headers=headers, json=payload).status_code in {403, 404}
        with identity_database.begin() as db:
            db.get(Organization, org).status = "ACTIVE"
            link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            link.is_current = False
            link.active = False
        assert client.post("/api/v2/patients", headers=headers, json=payload).status_code in {401, 403}


def test_sessions_pagination_scope_and_expiry(identity_database, runtime_settings):
    org, _ = organization_fixture(identity_database, "A")
    other, _ = organization_fixture(identity_database, "B")
    scoped_user(identity_database, email="admin.gate@example.com", role="SYSADMIN", organization_id=org)
    target_id = scoped_user(identity_database, email="target.gate@example.com", role="NURSE", organization_id=org)
    outsider_id = scoped_user(identity_database, email="other.gate@example.com", role="NURSE", organization_id=other)
    with TestClient(application(runtime_settings)) as target:
        login(target, "target.gate@example.com")
    with identity_database.begin() as db:
        original = db.scalar(select(Session).where(Session.user_id == target_id))
        for index in range(26):
            db.add(Session(user_id=target_id, active_user_role_id=original.active_user_role_id,
                token_hash=bytes([index + 1]) * 32, csrf_token=f"synthetic-{index}",
                created_at=NOW, last_seen_at=NOW, idle_expires_at=NOW + timedelta(hours=1),
                absolute_expires_at=NOW + timedelta(hours=8)))
        original.idle_expires_at = NOW - timedelta(seconds=1)
        for index in range(3):
            db.add(Session(user_id=target_id, active_user_role_id=original.active_user_role_id,
                token_hash=bytes([100 + index]) * 32, csrf_token=f"inactive-{index}",
                created_at=NOW, last_seen_at=NOW,
                idle_expires_at=NOW if index == 0 else NOW + timedelta(hours=1),
                absolute_expires_at=NOW if index == 1 else NOW + timedelta(hours=8),
                revoked_at=NOW if index == 2 else None))
        public_id = db.get(User, target_id).public_id
        other_id = db.get(User, outsider_id).public_id
    with TestClient(application(runtime_settings)) as client:
        login(client, "admin.gate@example.com", "ADMINISTRATION")
        first = client.get(f"/api/v2/admin/users/{public_id}/sessions").json()
        assert first["total"] == 26
        assert len(first["items"]) == 25
        second = client.get(first["links"]["next"]).json()
        assert len(second["items"]) == 1
        assert {row["public_id"] for row in first["items"]}.isdisjoint(row["public_id"] for row in second["items"])
        assert client.get(second["links"]["previous"]).json()["items"] == first["items"]
        assert set(second["items"][0]) == {"public_id", "last_seen_at", "idle_expires_at", "absolute_expires_at"}
        detail = client.get(f"/api/v2/admin/users/{public_id}").json()["data"]
        assert detail["active_session_count"] == 26 and "sessions" not in detail
        assert client.get(f"/api/v2/admin/users/{other_id}/sessions").status_code == 404


def test_http_report_document_idor_and_nurse_assignment(identity_database, runtime_settings, tmp_path):
    from app.v2.organization.models import StaffMember
    from tests_v2.test_reports_documents import setup_report, PDF
    from tests_v2.test_encounters import staff_principal
    from tests_v2.identity_support import create_user
    fixture, doctor, service, report = setup_report(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "assigned.gate@example.com")
    with identity_database() as db:
        nurse_public = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    for role in ("RECEPTION", "AUDITOR", "SYSADMIN", "HEALTH_MANAGER", "DOCTOR", "NURSE"):
        scoped_user(identity_database, email=f"outsider.{role.lower()}@example.com", role=role, organization_id=fixture.organization_id)
    grant_portal_link(identity_database, create_user(identity_database, email="outsider.patient@example.com", roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    app = application(runtime_settings.model_copy(update={"document_storage_root": tmp_path}), service.clock)
    with TestClient(app) as client:
        session = login(client, "doctor.encounter@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": session["csrf_token"]}
        detail = client.get(f"/api/v2/reports/{report.public_id}")
        assert detail.status_code == 200
        data = detail.json()["data"]
        encounter_id = data["encounter_public_id"]
        assigned = client.post(f"/api/v2/encounters/{encounter_id}/participants", headers=headers,
            json={"staff_public_id": str(nurse_public), "task_scope": "VITAL_SIGNS"})
        assert assigned.status_code == 201, assigned.text
        upload = client.post("/api/v2/documents", headers=headers,
            data={"kind": "CLINICAL", "target_type": "ReportVersion", "target_public_id": data["versions"][-1]["public_id"]},
            files={"file": ("synthetic.pdf", PDF, "application/pdf")})
        assert upload.status_code == 201, upload.text
        document = upload.json()["data"]
        assert not {"storage_key", "sha256", "storage_path"} & document.keys()
        document_url = f'/api/v2/documents/{document["public_id"]}/content'
        assert client.get(document_url).content == PDF
        etag = detail.headers["ETag"]
        finalized = client.post(f"/api/v2/reports/{report.public_id}/finalize", headers={**headers, "If-Match": etag})
        assert finalized.status_code == 200, finalized.text
        stale = client.patch(f"/api/v2/reports/{report.public_id}/draft", headers={**headers, "If-Match": etag}, json={"body": "must not replace"})
        assert stale.status_code == 412, stale.text
    for role in ("RECEPTION", "AUDITOR", "SYSADMIN", "HEALTH_MANAGER", "DOCTOR", "NURSE", "PATIENT"):
        with TestClient(app) as client:
            context = "ADMINISTRATION" if role == "SYSADMIN" else "PATIENT" if role == "PATIENT" else "STAFF"
            session = login(client, f"outsider.{role.lower()}@example.com", context)
            for url in (f"/api/v2/encounters/{encounter_id}", f"/api/v2/patients/{fixture.patient_public_id}/dossier", f"/api/v2/reports/{report.public_id}", document_url):
                denied = client.get(url)
                assert denied.status_code in {403, 404}, (role, url, denied.text)
                assert "Synthetic clinical result" not in denied.text
    with TestClient(app) as client:
        session = login(client, "assigned.gate@example.com")
        encounter = client.get(f"/api/v2/encounters/{encounter_id}")
        assert encounter.status_code == 200
        assert encounter.json()["data"]["task_scope"] == "VITAL_SIGNS"
        # C05 TA-01: closed amendment reasons (D-C05-01); a well-formed body keeps the authorization denial under test.
        for action, body in (("finalize", {}), ("amendments", {"body": "forbidden", "reason_code": "CLINICAL_CORRECTION", "base_version": 1})):
            denied = client.post(f"/api/v2/reports/{report.public_id}/{action}", headers={**ORIGIN, "X-CSRF-Token": session["csrf_token"], "If-Match": finalized.headers["ETag"]}, json=body)
            assert denied.status_code in {403, 404}, denied.text


def test_manager_location_scope_and_cross_org_lists(identity_database, runtime_settings):
    from app.v2.organization.models import Location, Room
    org, _ = organization_fixture(identity_database, "GATEA")
    other, _ = organization_fixture(identity_database, "GATEB")
    with identity_database.begin() as db:
        locations = [Location(organization_id=owner, code=code, name=code, status="ACTIVE", created_at=NOW, updated_at=NOW) for owner, code in ((org,"OWN"),(org,"OTHER_SITE"),(other,"OTHER_ORG"))]
        db.add_all(locations); db.flush()
        location_id = locations[0].id
        for row in locations:
            db.add(Room(location_id=row.id, code="ROOM", name=row.name, room_type="CLINICAL", capacity=1, status="ACTIVE", created_at=NOW, updated_at=NOW))
    scoped_user(identity_database, email="manager.scope@example.com", role="HEALTH_MANAGER", organization_id=org, location_id=location_id)
    with TestClient(application(runtime_settings)) as client:
        login(client, "manager.scope@example.com")
        for resource in ("locations", "rooms"):
            result = client.get(f"/api/v2/governance/{resource}")
            assert result.status_code == 200, result.text
            assert result.json()["total"] == 1
            assert result.json()["items"][0]["name"] == "OWN"
        for resource in ("services", "practitioners", "privacy-notices", "care-relationships"):
            result = client.get(f"/api/v2/governance/{resource}")
            assert result.status_code == 200, result.text
            assert "OTHER_ORG" not in result.text
