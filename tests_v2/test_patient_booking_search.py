"""Patient booking catalogue and keyboard regressions against the isolated QA API."""

import json
import os
from pathlib import Path
import subprocess
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment
from app.v2.identity.models import User, UserRole
from app.v2.organization.models import HealthcareService, Location
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


@pytest.mark.parametrize("scenario", ("catalogue", "focus", "booking"))
def test_patient_booking_search(runtime_settings, macro_dataset, identity_database, scenario):
    executable = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not executable:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the isolated Chromium lane")
    if scenario == "booking" and os.environ.get("SALUS_MACRO1_RUN") == "RED":
        pytest.skip("The two RED cases cover the defects before the full booking")

    now, config = macro_dataset
    with identity_database.begin() as db:
        service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == UUID(config["service"])))
        foreign = db.scalar(select(HealthcareService).where(HealthcareService.organization_id != service.organization_id))
        foreign.name = "Prestazione altra organizzazione QA"
        config["foreign_service"] = str(foreign.public_id)
        # C10.1 B: an ACTIVE site of the other synthetic organization, the out-of-scope control for the catalogue.
        foreign_location = db.scalar(select(Location).where(Location.organization_id != service.organization_id,
                                                            Location.status == "ACTIVE"))
        config["foreign_location"] = str(foreign_location.public_id)
        if scenario == "booking":
            # A synthetic organization-scoped Patient can exercise both sites.
            assignment = db.scalar(select(UserRole).join(User).where(User.email == config["accounts"]["PATIENT"]))
            assignment.location_id = None
        for index in range(9):
            code = f"A00-TASTE-{index}"
            assert code < service.code
            db.add(HealthcareService(
                organization_id=service.organization_id, specialty_id=service.specialty_id, code=code,
                name=f"Prestazione sintetica {index + 1:02d}", duration_minutes=30,
                status="ACTIVE" if index < 8 else "INACTIVE", created_at=now, updated_at=now,
            ))

    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [executable, str(Path(__file__).with_name("browser_patient_booking_search.py")), scenario],
            input=json.dumps({**config, "origin": origin}),
            capture_output=True, encoding="utf-8", timeout=180,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
    if scenario == "booking":
        booked_id = UUID(result.stdout.split("BOOKED ")[1].splitlines()[0])
        with identity_database() as db:
            booking = db.scalar(select(Appointment).where(Appointment.public_id == booked_id))
            assert booking is not None and booking.status == "BOOKED"
            assert str(db.get(HealthcareService, booking.healthcare_service_id).public_id) == config["service"]
            assert booking.location_id == config["site_id"]
