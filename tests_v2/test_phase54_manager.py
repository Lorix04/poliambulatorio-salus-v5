"""Health Manager premium views exercised against a guarded real API."""

import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Location, Room
from tests_v2.identity_support import create_user
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset
from tests_v2.test_phase5_ux import home_dataset


def test_manager_premium_multisite(runtime_settings, home_dataset, identity_database):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = home_dataset
    config["accounts"]["ORG_MANAGER"] = "org-manager.fase54@demo.example.com"
    config["accounts"]["FOREIGN_MANAGER"] = "foreign-manager.fase54@demo.example.com"
    users = {key: create_user(identity_database, email=config["accounts"][key], password=config["password"],
                              roles=("HEALTH_MANAGER",)) for key in ("ORG_MANAGER", "FOREIGN_MANAGER")}
    with identity_database.begin() as db:
        home = db.scalar(select(Location).where(Location.public_id == config["site"]))
        alt = db.scalar(select(Location).where(Location.public_id == config["alternate"]))
        foreign = db.scalar(select(Location).where(Location.organization_id != home.organization_id))
        for key, site in (("ORG_MANAGER", home), ("FOREIGN_MANAGER", foreign)):
            db.scalar(select(UserRole).where(UserRole.user_id == users[key])).organization_id = site.organization_id
        config["foreign_site"] = str(foreign.public_id)
        db.add(Room(location_id=alt.id, code="F54-QA", name="Ambulatorio sintetico di valutazione specialistica",
                    room_type="CONSULTATION", status="ACTIVE", created_at=now, updated_at=now))
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase54_manager.py"))],
            input=json.dumps({**config, "origin": origin, "reference": now.isoformat()}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=180,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
    evidence = next(line for line in result.stdout.splitlines() if line.startswith("MANAGER_CREATED "))
    created = set(json.loads(evidence.removeprefix("MANAGER_CREATED ")).values())
    with identity_database() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "CLOSURE_DAY_CREATED",
                                                    AuditEvent.actor_user_id == users["ORG_MANAGER"])).all()
    assert len(events) == 2 and {str(event.target_public_id) for event in events} == created
