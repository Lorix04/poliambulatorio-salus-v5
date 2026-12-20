"""Chromium read-back of scheduling writes served by a PostgreSQL QA instance."""

from datetime import date, timedelta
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
import pytest
from sqlalchemy import select
import uvicorn

from app.v2.identity.models import UserRole
from app.v2.main import create_app
from app.v2.organization.models import Location
from app.v2.scheduling.models import ClosureDay
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD
from tests_v2.test_auditor_timezone import QaStaticFiles
from tests_v2.test_manager_availability_browser import MANAGER, scheduling_admin

ROOT = Path(__file__).resolve().parents[1]


def test_browser_lists_persisted_rules(scheduling_admin, identity_database, runtime_settings):
    browser_python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not browser_python:
        pytest.skip("The isolated Chromium lane requires SALUS_PLAYWRIGHT_PYTHON")
    scenario, manager, other_site, _, _ = scheduling_admin
    with identity_database.begin() as db:
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == manager))
        assignment.location_id = None
        second = db.scalar(select(Location).where(Location.public_id == other_site))
        for i in range(26):
            db.add(ClosureDay(organization_id=scenario.organization_id, location_id=scenario.location_id,
                              closed_date=date(2026, 9, 1) + timedelta(days=i), reason="Synthetic QA",
                              status="ACTIVE", created_at=NOW, updated_at=NOW))
        db.add(ClosureDay(organization_id=scenario.organization_id, location_id=second.id,
                          closed_date=date(2026, 10, 10), reason="Synthetic QA", status="ACTIVE",
                          created_at=NOW, updated_at=NOW))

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
                pytest.fail("No readiness from the isolated app")
            run = subprocess.run(
                [browser_python, str(Path(__file__).with_name("browser_availability_read.py"))],
                input=json.dumps({
                    "origin": origin, "manager": MANAGER, "password": PASSWORD,
                    "site": str(scenario.location_public_id), "doctor": str(scenario.practitioner_public_id),
                    "service": str(scenario.service_public_id), "room": str(scenario.room_public_id),
                    "other_site": str(other_site),
                    # C10.1 B: the API runs on FrozenClock(NOW); the browser computes the TOTP for that instant.
                    "server_now": NOW.isoformat(),
                }),
                env={**os.environ, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=100,
            )
            print(run.stdout, end="")
            assert run.returncode == 0, run.stderr
        finally:
            server.should_exit = True
            thread.join(timeout=10)
