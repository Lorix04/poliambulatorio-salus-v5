"""Mobile task and layout regressions against a guarded Salus QA deployment."""

import json
import os
from pathlib import Path
import subprocess
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.organization.models import ClinicalCode, HealthcareService
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today


def browser(runtime_settings, dataset, scenario):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = dataset
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_mobile_ux_sprint1.py")), scenario],
            input=json.dumps({**config, "origin": origin}),
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True, encoding="utf-8", timeout=270,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr


@pytest.fixture
def mobile_dataset(macro_dataset, identity_database):
    now, config = macro_dataset
    with identity_database.begin() as db:
        primary = db.scalar(select(HealthcareService).where(HealthcareService.public_id == UUID(config["service"])))
        allergy = ClinicalCode(
            organization_id=primary.organization_id, category="ALLERGY", system="urn:salus:mobile-qa",
            code="QA_ALLERGY", version_label="1", display="Allergene sintetico QA",
            status="ACTIVE", created_at=now, updated_at=now,
        )
        db.add(allergy)
        db.flush()
        config["allergy"] = str(allergy.public_id)
        for index in range(8):
            name = f"Prestazione sintetica {index + 1:02d}"
            if not index:
                name += " · Valutazione specialistica con descrizione estesa"
            db.add(HealthcareService(
                organization_id=primary.organization_id, specialty_id=primary.specialty_id,
                code=f"A00-MOBILE-{index}", name=name, duration_minutes=30,
                status="ACTIVE", created_at=now, updated_at=now,
            ))
    return now, config


def test_mobile_ux_inventory(runtime_settings, mobile_dataset):
    if not os.environ.get("SALUS_MOBILE_EVIDENCE"):
        pytest.skip("Dedicated mobile inventory lane")
    browser(runtime_settings, mobile_dataset, "inventory")


@pytest.mark.parametrize("role", ("patient", "doctor", "reception", "nurse"))
def test_mobile_ux_tasks(runtime_settings, mobile_dataset, identity_database, role):
    if role in ("doctor", "nurse"):  # C10.1 B: these two tasks check the visit in (ADR-043 D1, C03: local visit day only)
        move_booked_visit_to_today(identity_database, mobile_dataset[1], mobile_dataset[0])
    browser(runtime_settings, mobile_dataset, role)
