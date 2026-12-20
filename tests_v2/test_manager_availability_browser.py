"""Scheduling administration against guarded PostgreSQL and real HTTP."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Barrier, Thread
from time import monotonic, sleep
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
import uvicorn

from app.v2.appointments.models import Appointment, ResourceOccupancy
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.main import create_app
from app.v2.organization.models import Location, Organization, Room
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book
from tests_v2.test_auditor_timezone import QaStaticFiles
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ROOT = Path(__file__).resolve().parents[1]
MANAGER = "availability-manager@example.com"
RECEPTION = "reception.scheduling@example.com"


@pytest.fixture
def scheduling_admin(identity_database):
    scenario = build_scheduling_fixture(identity_database)
    manager_id = create_user(identity_database, email=MANAGER, roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        other_site = Location(organization_id=scenario.organization_id, code="QA-OTHER",
                              name="Sede fuori perimetro", status="ACTIVE", created_at=NOW, updated_at=NOW)
        foreign_org = Organization(code="QA-FOREIGN", name="Foreign QA", status="ACTIVE",
                                   created_at=NOW, updated_at=NOW)
        db.add_all([other_site, foreign_org])
        db.flush()
        foreign_site = Location(organization_id=foreign_org.id, code="QA-FOREIGN", name="Sede altra organizzazione",
                                status="ACTIVE", created_at=NOW, updated_at=NOW)
        other_room = Room(location_id=other_site.id, code="QA-OTHER", name="Stanza fuori perimetro",
                          room_type="GENERAL", capacity=1, status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([foreign_site, other_room])
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == manager_id))
        assignment.organization_id = scenario.organization_id
        assignment.location_id = scenario.location_id
        db.flush()
        return scenario, manager_id, other_site.public_id, foreign_site.public_id, other_room.public_id


def test_manager_availability_browser(scheduling_admin, identity_database, runtime_settings):
    browser_python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not browser_python:
        pytest.skip("The isolated Chromium lane requires SALUS_PLAYWRIGHT_PYTHON")
    scenario, manager_id, _, _, _ = scheduling_admin
    appointment = book(identity_database, scenario).appointment
    frontend = ROOT / "frontend" / "v2"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        api = create_app(runtime_settings.model_copy(update={"trusted_origins": origin}), clock=FrozenClock(NOW))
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
                pytest.fail("The isolated application did not become ready")
            run = subprocess.run(
                [browser_python, str(Path(__file__).with_name("browser_manager_availability.py"))],
                input=json.dumps({
                    "origin": origin, "manager": MANAGER, "reception": RECEPTION, "password": PASSWORD,
                    "site": str(scenario.location_public_id), "doctor": str(scenario.practitioner_public_id),
                    "service": str(scenario.service_public_id), "room": str(scenario.room_public_id),
                    "appointment": str(appointment.public_id),
                    # C10.1 B: the API runs on FrozenClock(NOW); the browser computes the TOTP for that instant.
                    "server_now": NOW.isoformat(),
                    "occupied_end": appointment.occupancy_ends_at.astimezone(ZoneInfo("Europe/Rome")).strftime("%Y-%m-%dT%H:%M"),
                }),
                env={**os.environ, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=100,
            )
            print(run.stdout, end="")
            assert run.returncode == 0, run.stderr
        finally:
            server.should_exit = True
            thread.join(timeout=10)

    with identity_database() as db:
        row = db.get(Appointment, appointment.id)
        assert (row.status, row.version, row.starts_at, row.ends_at) == (
            "BOOKED", appointment.version, appointment.starts_at, appointment.ends_at)
        occupancy = db.scalar(select(ResourceOccupancy).where(ResourceOccupancy.appointment_id == row.id))
        assert (occupancy.active, occupancy.starts_at, occupancy.ends_at) == (
            True, appointment.occupancy_starts_at, appointment.occupancy_ends_at)
        for model, expected_count, event_code in (
            (AvailabilityTemplate, 2, "AVAILABILITY_TEMPLATE_CREATED"),
            (AvailabilityException, 2, "AVAILABILITY_EXCEPTION_CREATED"),
            (ClosureDay, 1, "CLOSURE_DAY_CREATED"),
            (ScheduleBlock, 2, "SCHEDULE_BLOCK_CREATED"),
        ):
            rows = db.scalars(select(model)).all()
            assert len(rows) == expected_count
            events = db.scalars(select(AuditEvent).where(AuditEvent.event_code == event_code)).all()
            assert len(events) == expected_count - (model is AvailabilityTemplate)
            assert all(event.actor_user_id == manager_id and event.active_role_code == "HEALTH_MANAGER"
                       and event.outcome == "SUCCESS" and event.target_public_id in {r.public_id for r in rows}
                       for event in events)
        adjacent, fold = db.scalars(select(ScheduleBlock).order_by(ScheduleBlock.starts_at)).all()
        assert adjacent.starts_at.astimezone(UTC) == appointment.occupancy_ends_at.astimezone(UTC)
        assert fold.starts_at.astimezone(UTC) == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
        assert fold.ends_at - fold.starts_at == timedelta(hours=1)


def test_scheduling_permissions_and_csrf(scheduling_admin, runtime_settings):
    scenario, _, other_site, foreign_site, other_room = scheduling_admin
    domain = identity_app(runtime_settings)
    template = {"location_public_id": str(scenario.location_public_id),
                "practitioner_public_id": str(scenario.practitioner_public_id), "weekday": 1,
                "local_start": "08:00", "local_end": "12:00", "valid_from": "2026-09-01", "valid_until": "2026-09-30"}
    with TestClient(domain) as manager, TestClient(domain) as reception:
        assert manager.post("/api/v2/admin/availability-templates", json=template).status_code == 401
        signed_in = login(manager, MANAGER)
        assert signed_in.status_code == 200
        headers = {**ORIGIN, "X-CSRF-Token": signed_in.json()["data"]["csrf_token"]}
        assert manager.post("/api/v2/admin/availability-templates", json=template, headers=ORIGIN).status_code == 403
        for site in (other_site, foreign_site):
            payload = {**template, "location_public_id": str(site)}
            assert manager.post("/api/v2/admin/availability-templates", json=payload, headers=headers).status_code == 404
        block = {"room_public_id": str(other_room), "starts_at": "2026-09-01T08:00:00+02:00",
                 "ends_at": "2026-09-01T09:00:00+02:00", "reason": "QA"}
        assert manager.post("/api/v2/admin/schedule-blocks", json=block, headers=headers).status_code == 404
        reception_login = login(reception, RECEPTION)
        assert reception_login.status_code == 200
        reception_headers = {**ORIGIN, "X-CSRF-Token": reception_login.json()["data"]["csrf_token"]}
        for path, payload in [
            ("availability-templates", template),
            ("availability-exceptions", {**template, "local_date": "2026-09-01", "kind": "REMOVE", "reason": "QA"}),
            ("closure-days", {"location_public_id": template["location_public_id"], "closed_date": "2026-09-01", "reason": "QA"}),
            ("schedule-blocks", block),
        ]:
            assert reception.post(f"/api/v2/admin/{path}", json=payload, headers=reception_headers).status_code == 403


def test_concurrent_duplicate_templates_commit_once(scheduling_admin, identity_database, runtime_settings):
    scenario, _, _, _, _ = scheduling_admin
    payload = {"location_public_id": str(scenario.location_public_id),
               "practitioner_public_id": str(scenario.practitioner_public_id), "weekday": 2,
               "local_start": "08:00", "local_end": "12:00", "valid_from": "2026-09-01", "valid_until": "2026-09-30"}
    app = identity_app(runtime_settings)
    barrier = Barrier(2)
    with TestClient(app) as client:
        response = login(client, MANAGER)
        assert response.status_code == 200
        headers = {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}

        def submit():
            with TestClient(app, cookies=client.cookies) as competing:
                barrier.wait(timeout=5)
                return competing.post("/api/v2/admin/availability-templates", json=payload, headers=headers).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(lambda _: submit(), range(2))) == [201, 409]
    with identity_database() as db:
        assert len(db.scalars(select(AvailabilityTemplate).where(AvailabilityTemplate.weekday == 2)).all()) == 1
        assert len(db.scalars(select(AuditEvent).where(AuditEvent.event_code == "AVAILABILITY_TEMPLATE_CREATED")).all()) == 1
