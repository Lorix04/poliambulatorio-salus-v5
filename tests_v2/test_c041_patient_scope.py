"""C04.1 F07 + F08 (approved directions). F07: the Patient gets no room or clinical-code catalogue and no room id in
availability (the server assigns the room at booking). F08: a Patient change carries a controlled reason only
(PATIENT_REQUEST); any other reason_code is REASON_NOT_ALLOWED (422). Staff reasons are unchanged. Synthetic data.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app.v2.identity.errors import ReasonNotAllowedError
from tests_v2.identity_support import PASSWORD
from tests_v2.test_appointments import services
from tests_v2.test_c04_patient_multisite import PATIENT_EMAIL, _book, world  # noqa: F401  (pytest fixture)
from tests_v2.test_f32_projections import ORIGIN, application


def test_f07_the_patient_gets_no_rooms_codes_or_room_ids(world, runtime_settings):
    day = str(world.fixture.local_day)
    with TestClient(application(runtime_settings)) as client:
        assert client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": PATIENT_EMAIL, "password": PASSWORD, "account_context": "PATIENT"}).status_code == 200
        assert client.get("/api/v2/rooms").status_code == 403
        assert client.get("/api/v2/clinical-codes").status_code == 403
        assert client.get("/api/v2/locations").status_code == 200
        params = {"service_public_id": str(world.fixture.service_public_id), "location_public_id": str(world.fixture.location_public_id),
                  "date_from": day, "date_to": day}
        items = client.get("/api/v2/availability", params=params).json()["items"]
        assert items and all("room_public_id" not in item for item in items)
        first = client.get("/api/v2/availability/first", params=params).json()["data"]
        assert first and "room_public_id" not in first


@pytest.mark.parametrize("operation", ["cancel", "reschedule"])
def test_f08_a_patient_change_needs_the_controlled_reason(world, operation):
    row = _book(world, world.patient, world.fixture.location_public_id, f"c041-f08-{operation}")
    _, appointments = services()
    target = None
    if operation == "reschedule":
        from tests_v2.test_c04_patient_multisite import _slots
        target = _slots(world, world.patient, world.fixture.location_public_id)[1]

    def change(reason):
        with world.factory() as db:
            if operation == "cancel":
                return appointments.cancel(db, world.patient, appointment_public_id=row.public_id, expected_version=row.version,
                                           reason_code=reason, request_id=None)
            return appointments.reschedule(db, world.patient, appointment_public_id=row.public_id, expected_version=row.version,
                                           starts_at=target.starts_at, practitioner_public_id=None, slot_id=None, reason_code=reason,
                                           timezone_name="Europe/Rome", request_id=None)

    with pytest.raises(ReasonNotAllowedError):
        change("ANYTHING")
    assert change("PATIENT_REQUEST").version == row.version + 1


def test_f70_a_site_bound_patient_role_resolves_to_an_organization_principal(world):
    """F70: a legacy PATIENT role row with a site stays as stored (no data change), but the runtime principal carries
    no site, so no site-filtered path (rooms, clinical contexts, audit scope) can narrow or widen a Patient."""
    from sqlalchemy import select

    from app.v2.identity.models import UserRole
    with world.factory() as db:
        stored = db.scalar(select(UserRole.location_id).where(UserRole.user_id == world.patient_user_id, UserRole.is_current.is_(True)))
    assert stored == world.fixture.location_id
    assert world.patient.location_id is None and world.patient.site_scope is None
    assert world.patient.organization_id == world.fixture.organization_id
