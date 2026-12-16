"""R01-A (DR-DRAFT-WINDOW) with the real API and PostgreSQL: the persisted text, version, status and audit of the report are
read from the database after the browser journey, never inferred from the interface."""
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.identity.models import AuditEvent
from app.v2.reports.models import Report, ReportVersion
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today  # noqa: F401


@pytest.mark.parametrize("journey", ["main", "revoked"])
def test_the_database_holds_exactly_the_text_that_was_explicitly_saved(runtime_settings, macro_dataset, identity_database, journey):  # noqa: F811
    now, config = macro_dataset
    move_booked_visit_to_today(identity_database, config, now)
    with local_application(runtime_settings, now) as origin:
        run = subprocess.run([os.environ["SALUS_PLAYWRIGHT_PYTHON"], str(Path(__file__).with_name("browser_r01_report_draft_journey.py"))],
                             input=json.dumps({**config, "journey": journey, "origin": origin, "server_now": now.isoformat()}),
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=180)
    assert run.returncode == 0, run.stdout + run.stderr
    expected = json.loads(next(row for row in run.stdout.splitlines() if row.startswith("R01_DRAFT ")).removeprefix("R01_DRAFT "))
    with identity_database() as db:
        report = db.scalar(select(Report).where(Report.public_id == expected["report"]))
        versions = db.scalars(select(ReportVersion).where(ReportVersion.report_id == report.id)).all()
        events = db.scalars(select(AuditEvent).where(AuditEvent.target_public_id == report.public_id)).all()
    assert (report.status, report.version, [row.body for row in versions]) == (expected["status"], expected["version"], [expected["body"]])
    codes = [row.event_code for row in events]
    assert codes.count("REPORT_DRAFT_UPDATED") == expected["saves"]
    assert codes.count("REPORT_FINALIZED") == (1 if expected["status"] == "FINAL" else 0)
    audited = json.dumps([row.metadata_json for row in events], ensure_ascii=False)
    assert expected["body"] not in audited and not any(text in audited for text in expected["never"])
