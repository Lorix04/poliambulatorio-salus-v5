"""Guarded browser regressions for the Doctor and Nurse premium flows."""

from datetime import UTC, datetime
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.identity.models import UserRole
from app.v2.organization.models import ClinicalCode, Location, Patient
from tests_v2.identity_support import create_user
from tests_v2 import test_macro_sprint_journeys as journeys
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today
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


@pytest.mark.parametrize("role", ["doctor", "nurse", "nurse-partial"])
def test_phase53_clinical(runtime_settings, clinical_dataset, identity_database, role):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = clinical_dataset
    # C10.1 B: ADR-043 D1 (C03), check-in only on the local day of the visit; the generator books it a week ahead.
    move_booked_visit_to_today(identity_database, config, now)
    if role.startswith("nurse"):
        email = "nurse-alt-sede.phase53@demo.example.com"
        other = create_user(identity_database, email=email, password=config["password"], roles=("NURSE",))
        config["accounts"]["NURSE_SITE_B"] = email
        config["accounts"]["FOREIGN_DOCTOR"] = f"doctor.{2026111602:08x}@demo.example.com"
        with identity_database.begin() as db:
            site = db.scalar(select(Location).where(Location.public_id == config["alternate"]))
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == other))
            assignment.organization_id, assignment.location_id = site.organization_id, site.id
            vitals = [("8480-6", "Sistolica")]
            if role == "nurse":
                vitals += [("8462-4", "Diastolica"), ("8867-4", "Frequenza cardiaca"), ("59408-5", "Saturazione")]
            for code, display in vitals:
                db.add(ClinicalCode(organization_id=site.organization_id, category="VITAL",
                                    system="urn:salus:phase53-qa", code=code, display=display, version_label="1",
                                    status="ACTIVE", created_at=now, updated_at=now))
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase53_clinical.py")), role],
            input=json.dumps({**config, "origin": origin, "reference": now.isoformat()}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=190,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
