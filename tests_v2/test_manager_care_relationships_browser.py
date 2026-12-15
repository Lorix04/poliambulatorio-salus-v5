"""Health Manager longitudinal workflow against real FastAPI and PostgreSQL."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep
from urllib.request import urlopen

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
import uvicorn

from app.v2.clinical.models import CareRelationship
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.main import create_app
from app.v2.organization.models import Location, Organization, Patient, Practitioner, StaffMember
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_auditor_timezone import QaStaticFiles
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def manager_care(identity_database):
    fixture = build_scheduling_fixture(identity_database, role="DOCTOR")
    users = {key: create_user(identity_database, email=f"care-{key}@example.com", roles=(role,))
             for key, role in (("manager", "HEALTH_MANAGER"), ("other-site", "HEALTH_MANAGER"),
                               ("outsider", "HEALTH_MANAGER"), ("reception", "RECEPTION"))}
    with identity_database.begin() as db:
        foreign_org = Organization(code="CARE-FOREIGN", name="Foreign QA", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign_org)
        db.flush()
        location = Location(organization_id=fixture.organization_id, code="CARE-SITE-B", name="Sede B QA",
                            status="ACTIVE", created_at=NOW, updated_at=NOW)
        foreign_patient = Patient(organization_id=foreign_org.id, first_name="Foreign", last_name="QA",
                                  date_of_birth=NOW.date(), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([location, foreign_patient])
        db.flush()
        for key, user_id in users.items():
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id = foreign_org.id if key == "outsider" else fixture.organization_id
            assignment.location_id = location.id if key == "other-site" else fixture.location_id if key != "outsider" else None
        practitioner = db.get(Practitioner, fixture.practitioner_id)
        staff = db.get(StaffMember, practitioner.staff_member_id)
        staff.user_id = fixture.principal.user_id
        assignment = db.get(UserRole, fixture.principal.active_user_role_id)
        assignment.organization_id = fixture.organization_id
        assignment.location_id = fixture.location_id
        return {
            "users": users, "patient": str(fixture.patient_public_id), "doctor": str(fixture.practitioner_public_id),
            "site": str(fixture.location_public_id), "other_site": str(location.public_id),
            "foreign_patient": str(foreign_patient.public_id), "organization": fixture.organization_id,
        }


def test_manager_longitudinal_browser(manager_care, identity_database, runtime_settings):
    browser_python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not browser_python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON to run the isolated Chromium lane")
    frontend = ROOT / "frontend" / "v2"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        api = create_app(runtime_settings.model_copy(update={"trusted_origins": origin}))
        spa = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)

        @spa.get("/staff/login")
        @spa.get("/app/{route:path}")
        def shell():
            return FileResponse(frontend / "index.html")

        spa.mount("/", QaStaticFiles(directory=frontend, html=True))

        async def application(scope, receive, send):
            target = api if scope["type"] != "http" or scope["path"].startswith(("/api/", "/ready")) else spa
            await target(scope, receive, send)

        listener.listen()
        server = uvicorn.Server(uvicorn.Config(application, access_log=False, ws="none"))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 15
            while monotonic() < deadline:
                try:
                    with urlopen(origin + "/ready", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    sleep(0.05)
            else:
                pytest.fail("Isolated app did not become ready")
            run = subprocess.run(
                [browser_python, str(Path(__file__).with_name("browser_manager_care_relationships.py"))],
                input=json.dumps({**manager_care, "origin": origin, "password": PASSWORD}),
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                capture_output=True, encoding="utf-8", timeout=100,
            )
            print(run.stdout, end="")
            assert run.returncode == 0, run.stderr
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    with identity_database() as db:
        rows = db.scalars(select(CareRelationship).where(CareRelationship.organization_id == manager_care["organization"])).all()
        assert len(rows) == 2
        for row in rows:
            assert (row.scope, row.source, row.scope_level, row.status, row.version) == ("LONGITUDINAL", "MANUAL", "LOCATION", "REVOKED", 2)
            assert row.revoked_by == manager_care["users"]["manager"] and row.revoked_at is not None
            events = db.scalars(select(AuditEvent).where(AuditEvent.target_public_id == row.public_id,
                AuditEvent.event_code.in_(("CARE_RELATIONSHIP_CREATED", "CARE_RELATIONSHIP_REVOKED")))).all()
            assert {audit.event_code: audit.metadata_json["reason_code"] for audit in events} == {
                "CARE_RELATIONSHIP_CREATED": "CONTINUITY_OF_CARE", "CARE_RELATIONSHIP_REVOKED": "END_OF_CARE",
            }
            assert all(audit.outcome == "SUCCESS" and audit.active_role_code == "HEALTH_MANAGER"
                       and audit.actor_user_id == manager_care["users"]["manager"] for audit in events)


def test_manager_command_permissions_and_version_checks(manager_care, runtime_settings):
    app = identity_app(runtime_settings)
    base = "/api/v2/care-relationships"
    # C07 final closure B5 (user approval 2026-12-14): explicit activation; NOW takes the start from the server clock and a
    # past start is a 422, so the fixed fixture NOW (2026-08-27) can no longer be sent. Same command and assertions otherwise.
    payload = {"patient_public_id": manager_care["patient"], "practitioner_public_id": manager_care["doctor"],
               "location_public_id": manager_care["site"], "activation": "NOW",
               "valid_until": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"}
    with TestClient(app) as manager:
        signed_in = login(manager, "care-manager@example.com")
        assert signed_in.status_code == 200
        headers = {**ORIGIN, "X-CSRF-Token": signed_in.json()["data"]["csrf_token"]}
        assert manager.get("/api/v2/patients").status_code == 403
        assert manager.get(f"/api/v2/patients/{manager_care['patient']}/dossier").status_code == 403
        for field, value in (("patient_public_id", manager_care["foreign_patient"]), ("location_public_id", manager_care["other_site"])):
            denied = manager.post(f"{base}/longitudinal", json={**payload, field: value}, headers=headers)
            assert denied.status_code == 404
        created = manager.post(f"{base}/longitudinal", json=payload, headers=headers)
        assert created.status_code == 201
        revoke = f"{base}/{created.json()['data']['public_id']}/revoke"
        body = {"reason_code": "END_OF_CARE"}
        for key, status in (("other-site", 404), ("outsider", 404), ("reception", 403), ("doctor", 403)):
            with TestClient(app) as other:
                signed_in = login(other, "doctor.scheduling@example.com" if key == "doctor" else f"care-{key}@example.com")
                assert signed_in.status_code == 200
                scoped = {**ORIGIN, "X-CSRF-Token": signed_in.json()["data"]["csrf_token"]}
                assert other.post(revoke, json=body, headers={**scoped, "If-Match": created.headers["ETag"]}).status_code == status
                listed = other.get("/api/v2/governance/care-relationships")
                if status == 404:
                    assert listed.status_code == 200 and not listed.json()["items"]
                else:
                    assert listed.status_code == 403
                    assert other.post(f"{base}/longitudinal", json=payload, headers=scoped).status_code == 403
        assert manager.post(revoke, json=body, headers=headers).status_code == 428
        revoked = manager.post(revoke, json=body, headers={**headers, "If-Match": created.headers["ETag"]})
        assert revoked.status_code == 200
        assert manager.post(revoke, json=body, headers={**headers, "If-Match": created.headers["ETag"]}).status_code == 412
        assert manager.post(revoke, json=body, headers={**headers, "If-Match": revoked.headers["ETag"]}).status_code == 409
