"""C04.1 F32: the appointment list carries the service, practitioner and location public ids, so the Patient page
resolves names from the catalogue it already loads instead of one GET /appointments/{id} per row (N+1).
Additive fields, the same the detail already returns; no room id for the Patient. Synthetic data only.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.v2.identity.delivery import InMemoryIdentityDelivery
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _invite_and_activate, _login, _prepare

LINKS = ("service_public_id", "practitioner_public_id", "location_public_id")


def test_the_patient_list_has_the_detail_links_and_no_room(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    application = _invite_and_activate(identity_database, runtime_settings, fixture, InMemoryIdentityDelivery())
    with TestClient(application) as client:
        context = _login(client, PATIENT_EMAIL)
        slot = client.get("/api/v2/availability", params={
            "service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
            "date_from": str(fixture.local_day), "date_to": str(fixture.local_day)}).json()["items"][0]
        created = client.post("/api/v2/appointments", headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "Idempotency-Key": "c041-f32"},
                              json={"service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
                                    "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]})
        assert created.status_code == 201, created.text
        detail = created.json()["data"]
        item = client.get("/api/v2/appointments").json()["items"][0]
        assert {key: item[key] for key in LINKS} == {key: detail[key] for key in LINKS}
        assert item["service_public_id"] == str(fixture.service_public_id)
        assert "room_public_id" not in item
