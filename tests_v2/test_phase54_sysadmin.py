"""Administration workflows against the guarded PostgreSQL QA app."""

import json
import os
from pathlib import Path
import subprocess

import pytest

from app.v2.organization.models import Organization
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


def test_sysadmin_premium(runtime_settings, identity_database, macro_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Dedicated guarded Playwright runner")
    now, config = macro_dataset
    with identity_database.begin() as db:
        organization = Organization(code="ADMIN54-EMPTY", name="Organizzazione senza sedi",
                                    status="ACTIVE", created_at=now, updated_at=now)
        db.add(organization)
        db.flush()
        config["empty_org"] = str(organization.public_id)
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase54_sysadmin.py"))],
            input=json.dumps({**config, "origin": origin, "fixed_time": now.isoformat()}),
            encoding="utf-8", capture_output=True, timeout=140,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        print(result.stdout, end="")
        assert result.returncode == 0, result.stderr
