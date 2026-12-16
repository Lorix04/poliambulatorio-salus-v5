"""R01-BL-17 with the real router, API and PostgreSQL: the message never reaches the next patient and no clinical row is lost,
duplicated or written on the other patient (the defect concerned the attribution of the message only)."""
import json
import os
from pathlib import Path
import subprocess

from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import Allergy, Encounter, MedicationStatement, Observation, Problem
from app.v2.organization.models import ClinicalCode, Patient
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today  # noqa: F401


def test_the_outcome_of_a_record_stays_on_its_own_patient(runtime_settings, macro_dataset, identity_database):  # noqa: F811
    now, config = macro_dataset
    move_booked_visit_to_today(identity_database, config, now)
    with identity_database.begin() as db:
        # The demo past visit stays on its patient; today's visit moves to the second one, so the Doctor really changes patient.
        visit = db.scalar(select(Appointment).where(Appointment.public_id == config["booked"]))
        visit.patient_id = db.scalar(select(Patient.id).where(Patient.organization_id == visit.organization_id, Patient.id != visit.patient_id).order_by(Patient.id))
        for organization_id in db.scalars(select(ClinicalCode.organization_id).distinct()).all():
            db.add_all([ClinicalCode(organization_id=organization_id, category=category, system="urn:salus:demo", code=f"BL17-{organization_id}-{category[:3]}-{step}",
                                     version_label="1", display=f"Voce {category.lower()} QA {step}", status="ACTIVE", created_at=now, updated_at=now) for category in ("ALLERGY", "PROBLEM", "MEDICATION") for step in (1, 2, 3)])
    count = lambda db, model, *where: db.scalar(select(func.count()).select_from(model).where(*where))  # noqa: E731
    models = (Observation, Allergy, Problem, MedicationStatement)
    with identity_database() as db:
        before = [count(db, model) for model in models]
    with local_application(runtime_settings, now) as origin:
        run = subprocess.run([os.environ["SALUS_PLAYWRIGHT_PYTHON"], str(Path(__file__).with_name("browser_r01_keyed_outcome_journey.py"))],
                             input=json.dumps({**config, "origin": origin, "server_now": now.isoformat()}),
                             env={**os.environ, "PYTHONIOENCODING": "utf-8"}, capture_output=True, encoding="utf-8", timeout=240)
    assert run.returncode == 0, run.stdout + run.stderr
    expected = json.loads(next(row for row in run.stdout.splitlines() if row.startswith("R01_KEYED ")).removeprefix("R01_KEYED "))
    with identity_database() as db:
        encounter = db.scalar(select(Encounter).where(Encounter.public_id == expected["encounter"]))
        own = [count(db, model, model.encounter_id == encounter.id) for model in models]
        total = [count(db, model) for model in models]
    assert own == [expected["rows_per_flow"]] * 4, own
    assert [after - start for after, start in zip(total, before)] == own      # nothing on any other patient
