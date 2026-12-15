"""C07 (resume, «Non classificare la perdita di accesso Doctor come PASS sulla sola base della revoca della riga»): a real
Doctor HTTP request before and after the Health Manager revokes a manual LONGITUDINAL relationship.

- Without any other authorization: the Doctor reads the dossier (200) while the relationship is in force, and gets the
  masked 404 right after the revocation (audited as a denied read).
- With an independent authorization (the PRE_VISIT relationship of a real booking): after the revocation the Doctor keeps
  only what that relationship grants (no dossier.read), the request still succeeds with the reduced projection.
"""
from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.v2.identity.models import UserRole
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book
from tests_v2.test_encounters import VISIT_NOW, phase9_services, staff_principal
from tests_v2.test_identity_api import ORIGIN, identity_app, login

DOCTOR = "c07-revoke-doctor@example.com"
MANAGER = "c07-revoke-manager@example.com"


@pytest.fixture
def scene(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    staff_principal(identity_database, fixture, "DOCTOR", DOCTOR)
    user_id = create_user(identity_database, email=MANAGER, roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        assignment.organization_id, assignment.location_id = fixture.organization_id, fixture.location_id
    return fixture


def _headers(client, email):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _grant(client, headers, fixture):
    # C07 final closure: immediate activation (NOW); the server clock sets the start (a past start is no longer accepted).
    response = client.post("/api/v2/care-relationships/longitudinal", headers=headers, json={
        "activation": "NOW",
        "patient_public_id": str(fixture.patient_public_id), "practitioner_public_id": str(fixture.practitioner_public_id),
        "location_public_id": str(fixture.location_public_id),
        "valid_until": (VISIT_NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _revoke(client, headers, data):
    response = client.post(f"/api/v2/care-relationships/{data['public_id']}/revoke", json={"reason_code": "END_OF_CARE"},
                           headers={**headers, "If-Match": f'"care-relationship:{data["public_id"]}:{data["version"]}"'})
    assert response.status_code == 200, response.text


def _dossier(client, headers, fixture):
    return client.get(f"/api/v2/patients/{fixture.patient_public_id}/dossier", headers=headers)


def test_doctor_loses_access_right_after_revocation_without_other_authorization(scene, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings, clock=FrozenClock(VISIT_NOW))) as client:
        # One cookie jar per client: each actor signs in again right before acting (a real, separate session each time).
        assert _dossier(client, _headers(client, DOCTOR), scene).status_code == 404     # nothing authorizes the Doctor yet
        grant = _grant(client, _headers(client, MANAGER), scene)
        before = _dossier(client, _headers(client, DOCTOR), scene)
        assert before.status_code == 200, before.text
        _revoke(client, _headers(client, MANAGER), grant)
        after = _dossier(client, _headers(client, DOCTOR), scene)
    assert after.status_code == 404, after.text
    assert after.json()["code"] == "RESOURCE_NOT_FOUND"


def test_doctor_keeps_only_the_independent_authorization_after_revocation(scene, identity_database, runtime_settings):
    appointments, relationships, _encounters = phase9_services()
    book(identity_database, scene, service=appointments)                     # PRE_VISIT relationship of a real booking
    with TestClient(identity_app(runtime_settings, clock=FrozenClock(VISIT_NOW))) as client:
        grant = _grant(client, _headers(client, MANAGER), scene)
        assert _dossier(client, _headers(client, DOCTOR), scene).status_code == 200
        _revoke(client, _headers(client, MANAGER), grant)
        after = _dossier(client, _headers(client, DOCTOR), scene)
    assert after.status_code == 200, after.text
    with identity_database() as db:
        capabilities = relationships.effective_capabilities(db, patient_id=scene.patient_id, practitioner_id=scene.practitioner_id,
                                                            organization_id=scene.organization_id, location_id=scene.location_id)
    assert "continuity.read" not in capabilities and "dossier.read" not in capabilities
    assert {"demographics.minimal", "alerts.read"} <= capabilities
