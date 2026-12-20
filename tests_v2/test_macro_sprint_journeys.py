"""Real browser journeys for the thesis demo on guarded synthetic PostgreSQL."""

from contextlib import contextmanager
from datetime import UTC, datetime, time, timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
from time import monotonic, sleep
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from fastapi import FastAPI
from fastapi.responses import FileResponse
import pytest
from sqlalchemy import select
import uvicorn

from app.v2.appointments.models import Appointment
from app.v2.demo.generator import DEMO_PASSWORD, DEMO_PDF, generate_demo_dataset
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import UserRole
from app.v2.main import create_app
from app.v2.organization.models import HealthcareService, Location, Organization, Patient, Practitioner, StaffMember
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.reports.models import Report
from app.v2.scheduling.models import AvailabilityTemplate
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import create_user
from tests_v2.test_auditor_timezone import QaStaticFiles

ROOT = Path(__file__).resolve().parents[1]
FRONTEND = ROOT / "frontend" / "v2"


@pytest.fixture
def macro_dataset(identity_database, owner_settings, runtime_settings):
    now = datetime.now(UTC).replace(microsecond=0)
    seeds = (2026111601, 2026111602)
    for seed in seeds:
        result = generate_demo_dataset(owner_settings, identity_database, seed=seed, reference_time=now,
                                       storage_root=runtime_settings.document_storage_root)
        assert result.created
    accounts = {role: f"{role.lower()}.{seeds[0]:08x}@demo.example.com"
                for role in ("RECEPTION", "PATIENT", "DOCTOR", "AUDITOR")}
    actors = {}
    # C07 DEC-C07-01/10: ORG_MANAGER is an organization-wide Health Manager (publishing the organization privacy notice is
    # outside a site perimeter); HEALTH_MANAGER stays site-bound so its site-scope assertions are unchanged.
    for key, role in (("NURSE", "NURSE"), ("HEALTH_MANAGER", "HEALTH_MANAGER"), ("SYSADMIN", "SYSADMIN"),
                      ("SITE_B_RECEPTION", "RECEPTION"), ("MANAGED", "NURSE"), ("ORG_MANAGER", "HEALTH_MANAGER")):
        email = f"{key.lower().replace('_', '-')}.macro@demo.example.com"
        actors[key] = create_user(identity_database, email=email, password=DEMO_PASSWORD, roles=(role,))
        accounts[key] = email
    accounts["OTHER_PATIENT"] = f"patient.{seeds[1]:08x}@demo.example.com"
    with identity_database.begin() as db:
        orgs = [db.scalar(select(Organization).where(Organization.code == f"SALUS-DEMO-{seed:08x}"))
                for seed in seeds]
        site = db.scalar(select(Location).where(Location.organization_id == orgs[0].id))
        alternate = Location(organization_id=orgs[0].id, code="MACRO-B", name="Sede B sintetica",
                             status="ACTIVE", created_at=now, updated_at=now)
        db.add(alternate)
        db.flush()
        for key, actor in actors.items():
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == actor))
            if key != "SYSADMIN":
                assignment.organization_id = orgs[0].id
                assignment.location_id = None if key == "ORG_MANAGER" else alternate.id if key == "SITE_B_RECEPTION" else site.id
        nurse = StaffMember(organization_id=orgs[0].id, user_id=actors["NURSE"], employee_code="MACRO-NURSE",
                            first_name="Nora", last_name="Sintetica", email=accounts["NURSE"], status="ACTIVE",
                            created_at=now, updated_at=now)
        db.add(nurse)
        db.flush()
        service = db.scalar(select(HealthcareService).where(HealthcareService.organization_id == orgs[0].id))
        doctor = db.scalar(select(Practitioner).join(StaffMember).where(StaffMember.organization_id == orgs[0].id))
        booked = db.scalar(select(Appointment).where(Appointment.organization_id == orgs[0].id,
                                                      Appointment.status == "BOOKED"))
        foreign_report = db.scalar(select(Report).where(Report.organization_id == orgs[1].id))
        today = now.astimezone(ZoneInfo("Europe/Rome")).date()
        # The generator creates one recurring weekday per organization.
        next_available = today + timedelta(days=((now.date().weekday() - today.weekday()) % 7 or 7))
        empty = today + timedelta(days=1 if next_available != today + timedelta(days=1) else 0)
        values = dict(accounts=accounts, site=str(site.public_id), alternate=str(alternate.public_id),
                      site_id=site.id,
                      org=str(orgs[0].public_id), service=str(service.public_id), doctor=str(doctor.public_id),
                      nurse=str(nurse.public_id), booked=str(booked.public_id), foreign_report=str(foreign_report.public_id),
                      linked_patient=str(db.get(Patient, booked.patient_id).public_id),
                      available=next_available.isoformat(), empty=empty.isoformat(), today=today.isoformat(),
                      password=DEMO_PASSWORD, pdf=DEMO_PDF.hex())
    return now, values


@contextmanager
def local_application(runtime_settings, now, identity_delivery=None, clock=None, qa_routes=None):
    """C10.2: `clock` (default FrozenClock(now), unchanged for every existing caller) may be a settable test clock with an
    `instant` attribute; only then the harness (not the application) exposes POST /__qa/clock {"instant": ISO-8601} on this
    loopback-only test server, so a browser lane can move the server's injected clock while a page is open.
    `qa_routes` (default None, unchanged for every existing caller) registers further harness-only /__qa/ routes on the
    static side of this test server; the application itself is never changed."""
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        api = create_app(runtime_settings.model_copy(update={"trusted_origins": origin}), clock=clock or FrozenClock(now),
                         identity_delivery=identity_delivery if identity_delivery is not None else InMemoryIdentityDelivery())
        spa = FastAPI(docs_url=None, openapi_url=None, redoc_url=None)

        if clock is not None and hasattr(clock, "instant"):
            @spa.post("/__qa/clock")
            def set_clock(payload: dict):
                instant = datetime.fromisoformat(payload["instant"])
                if instant.utcoffset() is None:
                    raise ValueError("aware instant required")
                clock.instant = instant
                return {"instant": clock.instant.isoformat()}

        if qa_routes is not None:
            qa_routes(spa)

        @spa.get("/staff/{route:path}")
        @spa.get("/patient/{route:path}")
        @spa.get("/administration/{route:path}")
        @spa.get("/app/{route:path}")
        def index():
            return FileResponse(FRONTEND / "index.html")

        spa.mount("/", QaStaticFiles(directory=FRONTEND, html=True))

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
                    with urlopen(origin + "/ready", timeout=1):
                        break
                except OSError:
                    sleep(0.05)
            else:
                pytest.fail("Synthetic QA is not ready")
            yield origin
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def run_browser(runtime_settings, macro_dataset, mode):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the isolated Chromium lane")
    now, config = macro_dataset
    with local_application(runtime_settings, now) as origin:
        run = subprocess.run(
            [python, str(Path(__file__).with_name("browser_macro_sprint.py")), mode],
            input=json.dumps({**config, "origin": origin, "server_now": now.isoformat()}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=180,
        )
    print(run.stdout, end="")
    assert run.returncode == 0, run.stderr


def move_booked_visit_to_today(identity_database, config, now):
    """ADR-043 D1 (C03): check-in is accepted only on the local day of the visit; the generator books it a week ahead."""
    with identity_database.begin() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == config["booked"]))
        shift = now - row.starts_at
        for field in ("starts_at", "ends_at", "occupancy_starts_at", "occupancy_ends_at"):
            setattr(row, field, getattr(row, field) + shift)


def test_transversal_browser_journeys(runtime_settings, macro_dataset, identity_database):
    move_booked_visit_to_today(identity_database, macro_dataset[1], macro_dataset[0])
    run_browser(runtime_settings, macro_dataset, "journeys")


def test_nurse_lost_acknowledgement(runtime_settings, macro_dataset, identity_database):
    move_booked_visit_to_today(identity_database, macro_dataset[1], macro_dataset[0])
    run_browser(runtime_settings, macro_dataset, "nurse-loss")


def test_patient_profile_persists_contacts_and_reports_stale_edits(runtime_settings, macro_dataset):
    run_browser(runtime_settings, macro_dataset, "profile")


def test_privacy_publication_shows_current_version_to_patient(runtime_settings, macro_dataset):
    run_browser(runtime_settings, macro_dataset, "privacy-publication")


def test_patient_consent_history_shows_recorded_civil_day(runtime_settings, macro_dataset, identity_database):
    now, config = macro_dataset
    recorded = datetime(2019, 1, 7, 23, 30, tzinfo=UTC)
    with identity_database.begin() as db:
        patient = db.scalar(select(Patient).where(Patient.public_id == config["linked_patient"]))
        current = db.scalar(select(PrivacyNoticeVersion).where(PrivacyNoticeVersion.organization_id == patient.organization_id))
        historical = PrivacyNoticeVersion(
            organization_id=patient.organization_id, version_code="MS1-QA-HISTORY", status="RETIRED",
            title="Informativa storica sintetica", body="Fixture QA", created_by=current.created_by,
            created_at=recorded - timedelta(days=1), published_at=recorded - timedelta(days=1), retired_at=now,
        )
        db.add(historical)
        db.flush()
        db.add(ConsentRecord(patient_id=patient.id, privacy_notice_version_id=historical.id,
                             status="WITHDRAWN", decision="WITHDRAWN", purpose_code="CARE",
                             collection_channel="IN_PERSON", recorded_at=recorded))
    run_browser(runtime_settings, (now, config), "privacy-history")


def test_reception_civil_day_across_browser_timezones(runtime_settings, macro_dataset, identity_database):
    reference, config = macro_dataset
    zone = ZoneInfo("Europe/Rome")
    day = reference.astimezone(zone).date()
    now = datetime.combine(day, time(17, 30), zone).astimezone(UTC)
    with identity_database.begin() as db:
        template = db.scalar(select(AvailabilityTemplate).where(AvailabilityTemplate.location_id == config["site_id"]))
        template.weekday = day.weekday()
        template.valid_from = day
        template.local_start, template.local_end = time(18), time(22)
    run_browser(runtime_settings, (now, {**config, "civil_day": day.isoformat(), "browser_now": now.isoformat()}), "civil-day")
