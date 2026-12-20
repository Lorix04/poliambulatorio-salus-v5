"""Integrated browser evidence for the Reception workspace."""

from datetime import date, timedelta
import json
import os
from pathlib import Path
import subprocess

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment
from app.v2.identity.models import User, UserRole
from app.v2.organization.models import Location, Patient, Room
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today
from tests_v2.test_phase5_ux import home_dataset


@pytest.fixture
def dense_agenda(home_dataset, identity_database):
    now, cfg = home_dataset
    cfg = dict(cfg)
    entries = []
    with identity_database.begin() as db:
        baseline = db.scalar(select(Appointment).where(Appointment.public_id == cfg["booked"]))
        main_room = db.get(Room, baseline.room_id)
        alternate = db.scalar(select(Location).where(Location.public_id == cfg["alternate"]))
        alternate_room = Room(location_id=alternate.id, code="QA-DENSE", name="Ambulatorio QA B",
                              room_type=main_room.room_type, status="ACTIVE", created_at=now, updated_at=now)
        db.add(alternate_room)
        assignment = db.scalar(select(UserRole).join(User, User.id == UserRole.user_id).where(
            User.email == cfg["accounts"]["RECEPTION"], UserRole.is_current.is_(True)))
        assert assignment.organization_id == baseline.organization_id
        assignment.location_id = None  # Test the existing organization-wide scope separately from site B.
        db.flush()
        for index in reversed(range(26)):
            number = index + 1
            starts = now.replace(hour=7, minute=0) + timedelta(minutes=index * 30)
            ends = starts + timedelta(minutes=20)
            room = main_room if number % 2 == 0 else alternate_room
            prior_statuses = ("FULFILLED", "CHECKED_IN", "NO_SHOW", "CANCELLED")
            status = prior_statuses[index % len(prior_statuses)] if index < 8 else "BOOKED"
            patient = Patient(organization_id=baseline.organization_id, first_name="Alessandra Maria Vittoria",
                              last_name=f"Della Rovere di Valleverde {number:02d}", date_of_birth=date(1986, 2, 15),
                              status="ACTIVE", created_at=now, updated_at=now)
            db.add(patient)
            db.flush()
            row = Appointment(organization_id=baseline.organization_id, patient_id=patient.id,
                              practitioner_id=baseline.practitioner_id, room_id=room.id,
                              healthcare_service_id=baseline.healthcare_service_id, location_id=room.location_id,
                              starts_at=starts, ends_at=ends, occupancy_starts_at=starts, occupancy_ends_at=ends,
                              service_code_snapshot=baseline.service_code_snapshot,
                              service_name_snapshot=baseline.service_name_snapshot, duration_minutes=20,
                              buffer_before_minutes=0, buffer_after_minutes=0, status=status,
                              created_at=now, updated_at=now, cancelled_at=now if status == "CANCELLED" else None)
            db.add(row)
            db.flush()
            entries.append({"id": str(row.public_id), "site": "site" if number % 2 == 0 else "alternate",
                            "number": number, "status": status, "starts_at": starts.isoformat()})
    cfg["dense"] = list(reversed(entries))
    return now + timedelta(minutes=42), cfg


@pytest.mark.parametrize("scenario", ["workspace", "no-show", "dense"])
def test_reception_premium(scenario, runtime_settings, request):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the Playwright QA runtime")
    now, fixture = request.getfixturevalue("dense_agenda" if scenario == "dense" else "home_dataset")
    if scenario == "no-show":
        now += timedelta(days=7, minutes=20)
    if scenario == "workspace":  # C10.1 B: the scenario checks the visit in (ADR-043 D1, C03: local visit day only)
        identity_database = request.getfixturevalue("identity_database")
        move_booked_visit_to_today(identity_database, fixture, now)
        # The isolation check needs the other organization to have its own visit on the same day (as before the move).
        with identity_database.begin() as db:
            own = db.scalar(select(Appointment).where(Appointment.public_id == fixture["booked"]))
            foreign = db.scalar(select(Appointment).where(Appointment.organization_id != own.organization_id,
                                                          Appointment.status == "BOOKED").order_by(Appointment.starts_at))
            foreign_id = foreign.public_id
        move_booked_visit_to_today(identity_database, {"booked": foreign_id}, now)
    fixture["accounts"]["FOREIGN_RECEPTION"] = f"reception.{2026111602:08x}@demo.example.com"
    with local_application(runtime_settings, now) as origin:
        result = subprocess.run(
            [python, str(Path(__file__).with_name("browser_reception_premium.py")), scenario],
            input=json.dumps({**fixture, "origin": origin, "reference": now.isoformat()}),
            capture_output=True, encoding="utf-8", timeout=150,
        )
    print(result.stdout)
    assert result.returncode == 0, result.stderr
