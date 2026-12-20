"""Wrong-patient regression on the guarded FastAPI and PostgreSQL stack."""

from datetime import timedelta
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment
from app.v2.organization.models import ClinicalCode, Patient
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today
from tests_v2.test_mobile_ux_sprint1 import mobile_dataset
from tests_v2.test_phase53_clinical import clinical_dataset


def test_clinical_identity_stays_visible_during_edit(runtime_settings, identity_database, clinical_dataset):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = clinical_dataset
    # C10.1 B: ADR-043 D1 (C03), check-in only on the local day of the visit; the generator books it a week ahead.
    # Moved before the near-match visit is derived from it (+3 h), so both are on the same local day.
    move_booked_visit_to_today(identity_database, config, now)
    with identity_database.begin() as db:
        original = db.scalar(select(Appointment).where(Appointment.public_id == config["booked"]))
        person = db.get(Patient, original.patient_id)
        near_match = Patient(
            organization_id=person.organization_id, first_name=person.first_name,
            last_name="Esempio Venturini di Vallelunga", date_of_birth=person.date_of_birth + timedelta(days=1),
            status="ACTIVE", created_at=now, updated_at=now,
        )
        db.add(near_match)
        for code, label in (("8480-6", "Sistolica"), ("8462-4", "Diastolica")):
            db.add(ClinicalCode(organization_id=person.organization_id, category="VITAL",
                                system="urn:salus:phase6-qa", code=code, display=label, version_label="1",
                                status="ACTIVE", created_at=now, updated_at=now))
        db.flush()
        second = Appointment(**{
            field: getattr(original, field) for field in (
                "organization_id", "practitioner_id", "room_id", "healthcare_service_id", "location_id",
                "service_code_snapshot", "service_name_snapshot", "duration_minutes",
                "buffer_before_minutes", "buffer_after_minutes", "price_amount_snapshot",
            )
        }, **{
            field: getattr(original, field) + timedelta(hours=3)
            for field in ("starts_at", "ends_at", "occupancy_starts_at", "occupancy_ends_at")
        }, patient_id=near_match.id, created_at=now, updated_at=now, status="BOOKED")
        db.add(second)
        db.flush()
        config["second_booked"] = str(second.public_id)

    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_phase6_identity.py"))],
            input=json.dumps({**config, "origin": origin, "reference": now.isoformat()}),
            capture_output=True, encoding="utf-8", timeout=160,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
