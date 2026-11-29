"""C01.2 Lot 1B (BE-02): Reception PATCH /patients/{id} is a partial update (api-contracts.md:96)."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.organization.models import Patient
from tests_v2.test_organization import ORIGIN, login, organization_app, organization_fixture, scoped_user

FULL = {"email": "c012.full@example.com", "phone": "+39 000 0000001", "address": "Via Sintetica 1"}


def _create(client, headers, organization_public, suffix):
    created = client.post("/api/v2/patients", headers=headers, json={
        "organization_public_id": str(organization_public), "first_name": "C012", "last_name": f"Partial{suffix}",
        "date_of_birth": "1980-01-01", **FULL})
    assert created.status_code == 201, created.text
    return created.json()["data"]["public_id"]


@pytest.mark.parametrize(("body", "expected"), [
    ({"phone": "+39 000 0000099"}, {"email": FULL["email"], "phone": "+39 000 0000099", "address": FULL["address"]}),
    ({"phone": "+39 000 0000098", "email": "c012.new@example.com", "address": "Via Nuova 2"},
     {"email": "c012.new@example.com", "phone": "+39 000 0000098", "address": "Via Nuova 2"}),
    ({"phone": None}, {"email": FULL["email"], "phone": None, "address": FULL["address"]}),
    ({"phone": ""}, {"email": FULL["email"], "phone": None, "address": FULL["address"]}),
], ids=["omitted", "valued", "null", "empty"])
def test_patch_patient_changes_only_supplied_contact_fields(identity_database, runtime_settings, body, expected) -> None:
    organization_id, organization_public = organization_fixture(identity_database, "C012")
    scoped_user(identity_database, email="reception.c012@example.com", role="RECEPTION", organization_id=organization_id)
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "reception.c012@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        public_id = _create(client, headers, organization_public, "A")
        current = client.get(f"/api/v2/patients/{public_id}")
        changed = client.patch(f"/api/v2/patients/{public_id}", headers={**headers, "If-Match": current.headers["etag"]}, json=body)
        assert changed.status_code == 200, changed.text
        data = changed.json()["data"]
        assert {k: data[k] for k in expected} == expected
        assert data["version"] == 2
    with identity_database() as db:
        row = db.scalar(select(Patient).where(Patient.public_id == public_id))
        assert {"email": row.email, "phone": row.phone, "address": row.address} == expected


def test_empty_patch_is_a_no_op_without_version_bump_or_audit(identity_database, runtime_settings) -> None:
    from app.v2.identity.models import AuditEvent

    organization_id, organization_public = organization_fixture(identity_database, "C012E")
    scoped_user(identity_database, email="reception.c012e@example.com", role="RECEPTION", organization_id=organization_id)
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "reception.c012e@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        public_id = _create(client, headers, organization_public, "E")
        current = client.get(f"/api/v2/patients/{public_id}")
        unchanged = client.patch(f"/api/v2/patients/{public_id}", headers={**headers, "If-Match": current.headers["etag"]}, json={})
        assert unchanged.status_code == 200, unchanged.text
        assert unchanged.json()["data"]["version"] == 1
        assert unchanged.headers["etag"] == current.headers["etag"]
    with identity_database() as db:
        assert db.scalar(select(Patient.version).where(Patient.public_id == public_id)) == 1
        assert db.scalar(select(AuditEvent.id).where(AuditEvent.event_code == "PATIENT_UPDATED")) is None
