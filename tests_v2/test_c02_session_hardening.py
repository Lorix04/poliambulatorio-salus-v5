"""C02 T9 — session hardening (ADR-042 D8): a new login ends the session the browser still presents (F9); revocation
reaches pending MFA sessions too."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.models import AuditEvent, User
from tests_v2.identity_support import create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import identity_app, login as complete_login

COOKIE = "salus_session"


def _reasons(identity_database) -> list[str]:
    with identity_database() as db:
        return [(e.metadata_json or {}).get("reason_code")
                for e in db.scalars(select(AuditEvent).where(AuditEvent.event_code == "SESSION_REVOKED"))]


def test_a_new_login_ends_the_session_the_browser_presents(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="mario.rossi@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    app = identity_app(runtime_settings)
    with TestClient(app) as browser:
        raw_login(browser, "mario.rossi@example.com")
        previous = browser.cookies.get(COOKIE)
        assert raw_login(browser, "mario.rossi@example.com").status_code == 200
        assert browser.cookies.get(COOKIE) != previous
        assert browser.get("/api/v2/auth/session").status_code == 200
    with TestClient(app, cookies={COOKIE: previous}) as stolen:
        assert stolen.get("/api/v2/auth/session").status_code == 401
    assert _reasons(identity_database) == ["NEW_LOGIN"]


def test_a_failed_login_does_not_end_the_presented_session(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="mario.rossi@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as browser:
        raw_login(browser, "mario.rossi@example.com")
        assert raw_login(browser, "mario.rossi@example.com", password="Password sbagliata ma lunga").status_code == 401
        assert browser.get("/api/v2/auth/session").status_code == 200
    assert _reasons(identity_database) == []


def test_a_new_login_also_ends_a_pending_mfa_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="doctor.sessions@example.com", roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, "doctor.sessions@example.com")
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as browser:
        pending_csrf = raw_login(browser, "doctor.sessions@example.com").json()["data"]["csrf_token"]
        pending = browser.cookies.get(COOKIE)
        raw_login(browser, "doctor.sessions@example.com")
    with TestClient(app, cookies={COOKIE: pending}) as stolen:
        verify = stolen.post("/api/v2/auth/mfa/verify", headers=mutation_headers(pending_csrf),
                             json={"method": "TOTP", "code": code_at(secret, clock.now())})
        assert verify.status_code == 401  # the abandoned pending session cannot be completed any more


def test_administrative_revocation_reaches_a_pending_mfa_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="sysadmin.sessions@example.com", roles=("SYSADMIN",))
    create_user(identity_database, email="doctor.sessions@example.com", roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, "doctor.sessions@example.com")
    with identity_database() as db:
        doctor = str(db.scalar(select(User.public_id).where(User.email == "doctor.sessions@example.com")))
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as doctor_client, TestClient(app) as admin:
        pending_csrf = raw_login(doctor_client, "doctor.sessions@example.com").json()["data"]["csrf_token"]
        csrf = complete_login(admin, "sysadmin.sessions@example.com").json()["data"]["csrf_token"]
        assert admin.post(f"/api/v2/admin/users/{doctor}/sessions/revoke", headers=mutation_headers(csrf)).status_code == 204
        verify = doctor_client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(pending_csrf),
                                    json={"method": "TOTP", "code": code_at(secret, clock.now())})
        assert verify.status_code == 401 and verify.json()["code"] == "SESSION_REVOKED"
