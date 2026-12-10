"""C04 D1 (C04-F11): the Patient header shows the patient's own name, not the e-mail. The session carries a display-only
name resolved from the ACTIVE PatientAccountLink, only after MFA and only for the PATIENT role. Synthetic data."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.models import UserRole
from app.v2.patients.models import PatientAccountLink
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_f32_projections import ORIGIN, application, login


def _portal_user(factory, fixture, email, *, link_status="ACTIVE"):
    user_id = create_user(factory, email=email, roles=("PATIENT",))
    with factory.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = fixture.organization_id
        if link_status:
            db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=user_id, status=link_status, created_at=NOW,
                                      created_by=fixture.principal.user_id, activated_at=NOW))
    return user_id


def test_patient_session_carries_the_linked_patient_name_for_display(identity_database, runtime_settings) -> None:
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture, "c04.session.patient@example.com")
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        data = login(client, "c04.session.patient@example.com", "PATIENT")
        assert data["patient"] == {"display_name": "Luigia Verdi", "first_name": "Luigia"}
        assert "workplace" not in data
        assert client.get("/api/v2/auth/session").json()["data"]["patient"]["first_name"] == "Luigia"


def test_patient_name_is_absent_without_an_active_link_for_staff_and_before_mfa(identity_database, runtime_settings) -> None:
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture, "c04.session.unlinked@example.com", link_status=None)
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        # C04.1 F34: without an ACTIVE link a PATIENT gets no session at all, so no name can leak through one
        unlinked = client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": "c04.session.unlinked@example.com", "password": PASSWORD, "account_context": "PATIENT"})
        assert unlinked.status_code == 403 and "data" not in unlinked.json()
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        assert "patient" not in login(client, "reception.scheduling@example.com")
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        pending = client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": "reception.scheduling@example.com", "password": PASSWORD, "account_context": "STAFF"})
        assert pending.json()["data"]["mfa_state"] != "SATISFIED" and "patient" not in pending.json()["data"]
