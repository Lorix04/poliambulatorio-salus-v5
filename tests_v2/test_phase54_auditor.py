"""Guarded browser regression for the premium Auditor register."""

from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import Location
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


def test_phase54_auditor(runtime_settings, macro_dataset, identity_database):
    browser_python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not browser_python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = macro_dataset
    marker = "QA_F54_AUDIT_" + "SCOPE_" * 18
    reference = datetime(2026, 11, 20, 10, 30, tzinfo=UTC)
    with identity_database.begin() as database:
        actor = database.scalar(select(User).where(User.normalized_email == config["accounts"]["AUDITOR"].casefold()))
        assignment = database.scalar(select(UserRole).where(UserRole.user_id == actor.id))
        assignment.location_id = config["site_id"]
        seat = database.get(Location, config["site_id"])
        alternate = database.scalar(select(Location).where(Location.public_id == config["alternate"]))
        foreign = database.scalar(select(Location).where(Location.organization_id != seat.organization_id))
        wanted = []
        for index in range(12):
            row = AuditEvent(
                occurred_at=reference - timedelta(minutes=index), event_code="LOCATION_CREATED",
                active_role_code="HEALTH_MANAGER", outcome="SUCCESS", target_type="Location",
                target_public_id=seat.public_id, request_id=marker,
                metadata_json={"reason_code": "CREATED_IN_ERROR", "permission_code": "organization.manage"},
            )
            database.add(row)
            database.flush()
            wanted.append(str(row.public_id))
        for location, role, outcome, offset in (
            (alternate, "HEALTH_MANAGER", "SUCCESS", timedelta()),
            (foreign, "HEALTH_MANAGER", "SUCCESS", timedelta()),
            (seat, "HEALTH_MANAGER", "DENIED", timedelta()),
            (seat, "DOCTOR", "SUCCESS", timedelta()),
            (seat, "HEALTH_MANAGER", "SUCCESS", timedelta(days=1)),
        ):
            database.add(AuditEvent(
                occurred_at=reference - offset, event_code="LOCATION_CREATED", active_role_code=role,
                outcome=outcome, target_type="Location", target_public_id=location.public_id, request_id=marker,
                metadata_json={"failure_category": "QA_NON_MATCHING"},
            ))
    with local_application(runtime_settings, now) as origin:
        run = subprocess.run(
            [browser_python, str(Path(__file__).with_name("browser_phase54_auditor.py"))],
            input=json.dumps({**config, "origin": origin, "marker": marker, "wanted": wanted, "day": reference.date().isoformat()}),
            capture_output=True, encoding="utf-8", timeout=110,
        )
    print(run.stdout, end="")
    assert run.returncode == 0, run.stderr
    with identity_database() as database:
        reason = database.scalar(select(AuditEvent).where(
            AuditEvent.event_code == "AUDIT_EXPORT_CREATED",
            AuditEvent.metadata_json["reason_code"].astext == "QA_F54_AUDIT",
        ))
        assert reason is not None and reason.active_role_code == "AUDITOR"
