"""Audit dates: Chromium, real FastAPI routes and disposable PostgreSQL."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread
from urllib.error import URLError
from urllib.request import urlopen

from fastapi.responses import FileResponse
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select
import uvicorn

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.main import create_app
from app.v2.shared.clock import FrozenClock
from app.v2.organization.models import Location, Organization
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ROOT = Path(__file__).resolve().parents[1]
DATES = (
    ("2026-11-14", "2026-11-13T23:00:00.000Z", "2026-11-14T23:00:00.000Z"),
    ("2026-03-29", "2026-03-28T23:00:00.000Z", "2026-03-29T22:00:00.000Z"),
    ("2026-10-25", "2026-10-24T22:00:00.000Z", "2026-10-25T23:00:00.000Z"),
)

class QaStaticFiles(StaticFiles):
    def file_response(self, full_path, stat_result, scope, status_code=200):
        response = super().file_response(full_path, stat_result, scope, status_code)
        if response.status_code == 200 and full_path.endswith(".mjs"):
            response.headers["content-type"] = "text/javascript"
        return response


@pytest.fixture
def audit_calendar(identity_database):
    factory = identity_database
    auditor = create_user(factory, email="audit-9b@example.com", roles=("AUDITOR",))
    other = create_user(factory, email="other-audit-9b@example.com", roles=("AUDITOR",))
    create_user(factory, email="reception-9b@example.com", roles=("RECEPTION",))
    with factory.begin() as db:
        organizations = [
            Organization(code=code, name=code, status="ACTIVE", created_at=NOW, updated_at=NOW)
            for code in ("QA9B", "QA9B-OTHER")
        ]
        db.add_all(organizations)
        db.flush()
        locations = [
            Location(code=code, name=code, organization_id=org.id, status="ACTIVE",
                     created_at=NOW, updated_at=NOW)
            for code, org in zip(("SITE-A", "SITE-B", "OTHER"), (organizations[0], organizations[0], organizations[1]))
        ]
        db.add_all(locations)
        db.flush()
        for user_id, location in ((auditor, locations[0]), (other, locations[2])):
            role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            role.organization_id = location.organization_id
            role.location_id = location.id
        scenarios = []
        tick = timedelta(microseconds=1)
        for civil_date, lower, upper in DATES:
            lo, hi = map(datetime.fromisoformat, (lower, upper))
            marker = "QA9B-" + civil_date
            labels = {}
            ids = {}
            for label, when, location in (
                ("before_start", lo - tick, locations[0]),
                ("at_start", lo, locations[0]),
                ("last_inside", hi - tick, locations[0]),
                ("at_end", hi, locations[0]),
                ("after_end", hi + tick, locations[0]),
                ("other_site", lo, locations[1]),
                ("other_org", lo, locations[2]),
            ):
                event = AuditEvent(occurred_at=when, event_code="LOCATION_CREATED", outcome="SUCCESS",
                                   target_type="Location", target_public_id=location.public_id,
                                   request_id=marker, metadata_json={})
                db.add(event)
                db.flush()
                ids[label] = str(event.public_id)
                labels[ids[label]] = label
            scenarios.append({"date": civil_date, "bounds": [lower, upper], "marker": marker,
                              "ids": [ids["last_inside"], ids["at_start"]],
                              "other_id": ids["other_org"], "labels": labels})
    return scenarios


def test_api_preserves_aware_half_open_bounds_and_scope(audit_calendar, runtime_settings):
    # C09: every reading stops at the instant of the server (as_of): the clock of the application follows the dated events.
    with TestClient(identity_app(runtime_settings, clock=FrozenClock(datetime(2026, 12, 1, tzinfo=timezone.utc)))) as client:
        assert client.get("/api/v2/audit-events").status_code == 401
        for email, expected_scope in (("audit-9b@example.com", "primary"), ("other-audit-9b@example.com", "other")):
            result = login(client, email=email)
            assert result.status_code == 200
            headers = {**ORIGIN, "X-CSRF-Token": result.json()["data"]["csrf_token"]}
            for scenario in audit_calendar:
                args = dict(zip(("occurred_from", "occurred_to"), scenario["bounds"]))
                args["request_id"] = scenario["marker"]
                listed = client.get("/api/v2/audit-events", params=args)
                post = client.post("/api/v2/audit-exports", json={**args, "reason_code": "QA_TIMEZONE"}, headers=headers)
                assert listed.status_code == post.status_code == 200
                items = listed.json()["items"]
                assert [row["public_id"] for row in items] == (
                    scenario["ids"] if expected_scope == "primary" else [scenario["other_id"]]
                )
                exported = post.json()["data"]
                assert items == exported["items"]
                assert exported["manifest"]["row_count"] == len(items)
                assert exported["manifest"]["sha256"] == hashlib.sha256(
                    json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()
            assert client.post("/api/v2/auth/logout", headers=headers).status_code == 204
        reception = login(client, email="reception-9b@example.com")
        assert reception.status_code == 200
        assert client.get("/api/v2/audit-events").status_code == 403
        assert client.post("/api/v2/audit-exports", json={"reason_code": "QA_TIMEZONE"},
                           headers={**ORIGIN, "X-CSRF-Token": reception.json()["data"]["csrf_token"]}).status_code == 403


def test_auditor_browser_uses_rome_calendar(audit_calendar, runtime_settings):
    browser_python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not browser_python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON to run Chromium in the isolated QA lane")
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        settings = runtime_settings.model_copy(update={"trusted_origins": origin})
        app = create_app(settings)
        # Production serves the SPA separately from the API security middleware.
        # Keep the API middleware active for all HTTP requests to its routes.
        frontend = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

        # Use the exact checkout UI and real API routes in the same local origin.
        @frontend.get("/staff/login", include_in_schema=False)
        @frontend.get("/app/auditor/{view}", include_in_schema=False)
        def spa(view: str = "login"):
            return FileResponse(ROOT / "frontend/v2/index.html")

        frontend.mount("/", QaStaticFiles(directory=ROOT / "frontend/v2", html=True), name="qa-static")

        async def qa_app(scope, receive, send):
            target = frontend if scope["type"] == "http" and not scope["path"].startswith(("/api/", "/ready")) else app
            await target(scope, receive, send)
        listener.listen()
        server = uvicorn.Server(uvicorn.Config(qa_app, host="127.0.0.1", port=port, access_log=False))
        thread = Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            from time import monotonic, sleep
            deadline = monotonic() + 15
            while monotonic() < deadline:
                try:
                    with urlopen(origin + "/ready", timeout=1) as ready:
                        if ready.status == 200:
                            break
                except (OSError, URLError):
                    sleep(0.05)
            else:
                pytest.fail("Isolated FastAPI did not become ready")
            run = subprocess.run([browser_python, str(Path(__file__).with_name("browser_auditor_timezone.py"))],
                                 input=json.dumps({"origin": origin, "scenarios": audit_calendar, "password": PASSWORD}),
                                 text=True, capture_output=True, timeout=120, encoding="utf-8")
            print(run.stdout, end="")
            if run.returncode:
                pytest.fail(run.stderr or "Browser runner failed")
        finally:
            server.should_exit = True
            thread.join(timeout=10)
