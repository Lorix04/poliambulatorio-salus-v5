"""Thesis QA using the same guarded PostgreSQL and HTTP harness as sprint 1."""

from datetime import timedelta
from pathlib import Path
import json
import os
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.reports.models import Report
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset


def run(runtime_settings, dataset, mode):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Set SALUS_PLAYWRIGHT_PYTHON for the guarded browser lane")
    now, config = dataset
    with local_application(runtime_settings, now) as origin, TemporaryDirectory(prefix="salus-ms2-") as evidence:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        env.setdefault("SALUS_MACRO1_EVIDENCE", evidence)
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_macro_sprint2.py")), mode],
            input=json.dumps({**config, "origin": origin, "now": now.isoformat()}),
            capture_output=True, encoding="utf-8",
            env=env, timeout=420,
        )
    print(result.stdout, end="")
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_responsive_inventory(runtime_settings, macro_dataset, identity_database):
    phase = os.environ.get("SALUS_MACRO2_PHASE", "")
    if not phase.startswith(("AUDIT_", "EDGE_")):
        pytest.skip("Dedicated before/after visual lane")
    now, config = macro_dataset
    with identity_database() as db:
        report = db.scalar(select(Report).where(Report.public_id != config["foreign_report"]))
        own_report = str(report.public_id)
    run(runtime_settings, (now, {**config, "own_report": own_report}), "edge" if phase.startswith("EDGE_") else "audit")


def appointment_time(db_factory, config, starts):
    with db_factory.begin() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(config["booked"])))
        row.starts_at, row.ends_at = starts, starts + timedelta(minutes=30)
        row.occupancy_starts_at, row.occupancy_ends_at = starts - timedelta(minutes=5), starts + timedelta(minutes=40)


def appointment_state(db_factory, public_id):
    with db_factory() as db:
        row = db.scalar(select(Appointment).where(Appointment.public_id == UUID(public_id)))
        history = db.scalars(select(AppointmentHistory).where(AppointmentHistory.appointment_id == row.id)
                             .order_by(AppointmentHistory.sequence)).all()
        return row.status, [(event.event_code, event.reason_code) for event in history]


def test_reception_assisted_booking(runtime_settings, macro_dataset, identity_database):
    output = run(runtime_settings, macro_dataset, "reception")
    public_id = next(line.split()[1] for line in output.splitlines() if line.startswith("MS2_BOOKED "))
    state, history = appointment_state(identity_database, public_id)
    assert state == "CANCELLED" and history[-2:] == [
        ("RESCHEDULED", "QA_SPOSTAMENTO"), ("CANCELLED", "QA_ANNULLAMENTO"),
    ]


def test_reception_change_date_in_results(runtime_settings, macro_dataset):
    now, config = macro_dataset
    run(runtime_settings, (now, {**config, "change_date_only": True}), "reception")


def test_reception_no_show(runtime_settings, macro_dataset, identity_database):
    now, config = macro_dataset
    appointment_time(identity_database, config, now - timedelta(hours=1))
    run(runtime_settings, macro_dataset, "no-show")
    state, history = appointment_state(identity_database, config["booked"])
    assert state == "NO_SHOW" and history[-1] == ("NO_SHOW", "QA_ASSENTE")


@pytest.mark.parametrize("inside", [False, True], ids=("exact-24h", "inside-24h"))
def test_patient_self_service(runtime_settings, macro_dataset, identity_database, inside):
    now, config = macro_dataset
    appointment_time(identity_database, config, now + timedelta(hours=24, seconds=-1 if inside else 0))
    run(runtime_settings, (now, {**config, "inside": inside}), "patient")
    state, history = appointment_state(identity_database, config["booked"])
    if inside:
        assert state == "BOOKED" and len(history) == 1
    else:
        assert state == "CANCELLED" and history[-2:] == [
            ("RESCHEDULED", "PATIENT_REQUEST"), ("CANCELLED", "PATIENT_REQUEST"),
        ]


def test_clinical_assignment_scope(runtime_settings, macro_dataset):
    run(runtime_settings, macro_dataset, "clinical")
