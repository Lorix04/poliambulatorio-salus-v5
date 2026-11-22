"""Guarded browser regressions for the Doctor and Nurse premium flows."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.organization.models import Patient
from tests_v2 import test_macro_sprint_journeys as journeys
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset
from tests_v2.test_mobile_ux_sprint1 import mobile_dataset


@pytest.fixture
def clinical_dataset(monkeypatch, request, identity_database):
    reference = datetime(2026, 11, 20, 10, 30, tzinfo=UTC)

    class ReferenceDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return reference.astimezone(tz) if tz else reference.astimezone().replace(tzinfo=None)

    monkeypatch.setattr(journeys, "datetime", ReferenceDatetime)
    now, config = request.getfixturevalue("mobile_dataset")
    with identity_database.begin() as db:
        patient = db.scalar(select(Patient).where(Patient.public_id == config["linked_patient"]))
        patient.last_name = "Esempio Venturi di Vallelunga"
    return now, config


@pytest.mark.parametrize("role", ["doctor"])
def test_phase53_clinical(runtime_settings, clinical_dataset, role):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = clinical_dataset
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase53_clinical.py")), role],
            input=json.dumps({**config, "origin": origin, "reference": now.isoformat()}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=190,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
