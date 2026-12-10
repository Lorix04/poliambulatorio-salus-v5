"""C02 T3 — MFA policy at login and pending sessions (ADR-040, ADR-042 D3/D4/D5).

Staff roles (SYSADMIN, HEALTH_MANAGER, DOCTOR, NURSE, RECEPTION, AUDITOR) always need a second factor: without a factor
the password opens only an ENROLLMENT session, with one a CHALLENGE session. A PATIENT without factors gets a normal
session; with an active factor the challenge applies. A pending session reaches no protected API (401 MFA_REQUIRED), lives
at most 10 minutes, does not count as LOGIN_SUCCESS and does not reset the password throttle bucket.
"""

from __future__ import annotations

import re
import uuid
from datetime import timedelta

from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent, AuthThrottle, MfaFactor, Session as IdentitySession, User
from tests_v2.identity_support import NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.test_identity_api import ORIGIN, identity_app


def login(client: TestClient, email: str, password: str = PASSWORD):
    """Raw login (no test-fixture MFA completion): these tests observe the pending session itself."""
    lowered = email.lower()
    context = "ADMINISTRATION" if "sysadmin" in lowered else "PATIENT" if ("patient" in lowered or "mario" in lowered) else "STAFF"
    return client.post("/api/v2/auth/login", headers=ORIGIN,
                       json={"email": email, "password": password, "account_context": context})

PUBLIC_PREFIXES = ("/api/v2/auth/",)


def _active_factor(identity_database, email: str) -> None:
    with identity_database.begin() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        db.add(MfaFactor(user_id=user_id, kind="TOTP", status="ACTIVE", created_at=NOW, activated_at=NOW,
                         totp_seed_ciphertext=b"\x01" + b"0" * 40))


def _count(identity_database, code: str) -> int:
    with identity_database() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def test_staff_without_factor_gets_an_enrollment_session_not_an_application_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="doctor.mfa@example.com", roles=("DOCTOR",))
    with TestClient(identity_app(runtime_settings)) as client:
        response = login(client, "doctor.mfa@example.com")
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["mfa_state"] == "ENROLLMENT" and data["capabilities"] == []
        assert set(data["mfa_methods"]) == {"TOTP", "WEBAUTHN"}
        session = client.get("/api/v2/auth/session")
        assert session.status_code == 200 and session.json()["data"]["mfa_state"] == "ENROLLMENT"
        blocked = client.get("/api/v2/encounters?page=1&page_size=1")
        assert blocked.status_code == 401 and blocked.json()["code"] == "MFA_REQUIRED"
    assert _count(identity_database, "LOGIN_SUCCESS") == 0


def test_patient_without_factor_gets_a_full_session(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="mario.rossi@example.com", roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        data = login(client, "mario.rossi@example.com").json()["data"]
        assert data["mfa_state"] == "SATISFIED" and data["capabilities"]
    assert _count(identity_database, "LOGIN_SUCCESS") == 1


def test_an_active_factor_triggers_the_challenge_for_staff_and_patients(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="nurse.mfa@example.com", roles=("NURSE",))
    create_user(identity_database, email="patient.mfa@example.com", roles=("PATIENT",))
    _active_factor(identity_database, "nurse.mfa@example.com")
    _active_factor(identity_database, "patient.mfa@example.com")
    with TestClient(identity_app(runtime_settings)) as client:
        nurse = login(client, "nurse.mfa@example.com").json()["data"]
    with TestClient(identity_app(runtime_settings)) as client:
        patient = login(client, "patient.mfa@example.com").json()["data"]
    assert nurse["mfa_state"] == patient["mfa_state"] == "CHALLENGE"
    assert "TOTP" in nurse["mfa_methods"] and "RECOVERY_CODE" in nurse["mfa_methods"]


def test_pending_session_lives_at_most_ten_minutes_and_can_log_out(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="reception.mfa@example.com", roles=("RECEPTION",))
    with TestClient(identity_app(runtime_settings)) as client:
        data = login(client, "reception.mfa@example.com").json()["data"]
        with identity_database() as db:
            row = db.scalar(select(IdentitySession))
            assert row.mfa_state == "ENROLLMENT"
            assert row.absolute_expires_at - row.created_at == timedelta(minutes=10)
        out = client.post("/api/v2/auth/logout", headers={**ORIGIN, "X-CSRF-Token": data["csrf_token"]})
        assert out.status_code == 204
        assert client.get("/api/v2/auth/session").status_code == 401


def test_password_alone_does_not_reset_the_throttle_bucket_when_mfa_is_pending(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="auditor.mfa@example.com", roles=("AUDITOR",))
    with TestClient(identity_app(runtime_settings)) as client:
        for _ in range(3):
            assert login(client, "auditor.mfa@example.com", password="Password sbagliata ma lunga").status_code == 401
        assert login(client, "auditor.mfa@example.com").json()["data"]["mfa_state"] == "ENROLLMENT"
    with identity_database() as db:
        assert db.scalar(select(func.max(AuthThrottle.attempt_count))) == 3  # reset only after the second factor


def _concrete(path: str) -> str:
    return re.sub(r"\{[^}]+\}", str(uuid.uuid4()), path)


def test_a_pending_session_reaches_no_protected_endpoint(identity_database, runtime_settings) -> None:
    """Review focus 1: every GET and POST route outside /api/v2/auth/ rejects a pending session with MFA_REQUIRED."""
    create_user(identity_database, email="sysadmin.mfa@example.com", roles=("SYSADMIN",))
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        csrf = login(client, "sysadmin.mfa@example.com").json()["data"]["csrf_token"]
        checked, leaks = 0, []
        for route in app.routes:
            if not isinstance(route, APIRoute) or not route.path.startswith("/api/v2/") or route.path.startswith(PUBLIC_PREFIXES):
                continue
            for method in sorted(route.methods & {"GET", "POST", "PATCH", "PUT", "DELETE"}):
                headers = {**ORIGIN, "X-CSRF-Token": csrf} if method != "GET" else {}
                response = client.request(method, _concrete(route.path), headers=headers, json={} if method != "GET" else None)
                anonymous = TestClient(app).request(method, _concrete(route.path), headers={**ORIGIN} if method != "GET" else {},
                                                    json={} if method != "GET" else None)
                if anonymous.status_code != 401:
                    continue  # public endpoint: not session-protected
                checked += 1
                body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
                if response.status_code != 401 or body.get("code") != "MFA_REQUIRED":
                    leaks.append((method, route.path, response.status_code, body.get("code")))
    assert checked > 50
    assert leaks == []
