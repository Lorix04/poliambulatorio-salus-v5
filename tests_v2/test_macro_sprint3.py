"""Doctor assignment and identity demo journeys using isolated PostgreSQL."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.identity.delivery import LocalFileIdentityDelivery
from app.v2.identity.models import User, UserRole
from app.v2.organization.models import Location, StaffMember
from tests_v2.test_macro_sprint_journeys import local_application, macro_dataset, move_booked_visit_to_today


def run(runtime_settings, dataset, mode):
    python = os.environ.get("SALUS_PLAYWRIGHT_PYTHON")
    if not python:
        pytest.skip("Requires the guarded Playwright lane")
    now, config = dataset
    with TemporaryDirectory(prefix="salus-ms3-") as temp:
        delivery = LocalFileIdentityDelivery(Path(temp))
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        env.setdefault("SALUS_MACRO1_EVIDENCE", temp)
        with local_application(runtime_settings, now, identity_delivery=delivery) as origin:
            result = subprocess.run(
                [python, str(Path(__file__).with_name("browser_macro_sprint3.py")), mode],
                input=json.dumps({**config, "origin": origin, "mailbox": str(delivery.root), "server_now": now.isoformat()}),
                env=env, capture_output=True, encoding="utf-8", timeout=110,
            )
        if mode == "identity":
            # The counterpart may encounter a token during form interaction.
            # Retain only explicitly emitted stage names, never the exception/call log.
            print("\n".join(line for line in result.stdout.splitlines() if line.startswith("MS3_IDENTITY ")))
            assert result.returncode == 0, "Identity journey stopped at the last safe stage marker"
        else:
            print(result.stdout, end="")
            assert result.returncode == 0, result.stderr


def test_doctor_assigns_nurse_in_browser(runtime_settings, macro_dataset, identity_database):
    now, config = macro_dataset
    with identity_database.begin() as db:
        user = db.scalar(select(User).where(User.email == config["accounts"]["MANAGED"]))
        other_site = db.scalar(select(Location).where(Location.public_id == UUID(config["alternate"])))
        role = db.scalar(select(UserRole).where(UserRole.user_id == user.id))
        role.location_id = other_site.id
        db.add(StaffMember(organization_id=other_site.organization_id, user_id=user.id,
                           employee_code="MS3-DENIED", first_name="Nurse", last_name="Altra sede",
                           email=user.email, status="ACTIVE", created_at=now, updated_at=now))
    # C10.1 B: ADR-043 D1 (C03), check-in only on the local day of the visit; the generator books it a week ahead.
    move_booked_visit_to_today(identity_database, config, now)
    accounts = {**config["accounts"], "OTHER_DOCTOR": f"doctor.{2026111602:08x}@demo.example.com"}
    run(runtime_settings, (now, {**config, "accounts": accounts}), "doctor")


def test_identity_delivery_and_revoke_in_browser(runtime_settings, macro_dataset):
    run(runtime_settings, macro_dataset, "identity")
