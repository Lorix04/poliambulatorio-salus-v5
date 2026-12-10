"""C02 — fixes from the independent security review (S-01, S-02, S-03, S-05, S-07; ADR-042 D5/D6/D9)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, AuthThrottle
from tests_v2.identity_support import PASSWORD, create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, audit_count, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import ORIGIN, identity_app

DOCTOR = "doctor.review@example.com"


def test_one_client_cannot_exhaust_the_recovery_budget_of_an_account(identity_database, runtime_settings) -> None:
    """S-01: requests refused by the per-client budget no longer charge the per-account budget."""
    create_user(identity_database, email="mario.rossi@example.com")
    delivery = InMemoryIdentityDelivery()
    app = identity_app(runtime_settings, delivery=delivery)
    with TestClient(app):
        service = app.state.identity_service
        for _ in range(12):
            with identity_database() as db:
                service.request_password_reset(db, email="mario.rossi@example.com", request_id=None, client_host="198.51.100.1")
        with identity_database() as db:
            service.request_password_reset(db, email="mario.rossi@example.com", request_id=None, client_host="198.51.100.2")
    assert len(delivery.deliveries) == 3 + 1  # the attacker's 3, then the owner from another address still gets a token


def test_the_alternative_code_path_closes_while_the_mfa_budget_is_exhausted(identity_database, runtime_settings) -> None:
    """S-02: after 5 wrong codes on the normal challenge, the code variant of the alternative path is refused too."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        for _ in range(5):
            client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "000000"})
        alt = client.post("/api/v2/auth/login/verified", headers=ORIGIN, json={
            "email": DOCTOR, "password": PASSWORD, "account_context": "STAFF", "method": "TOTP", "code": code_at(secret, clock.now())})
        assert alt.status_code == 429


def test_a_correct_password_on_a_second_factor_account_is_audited(identity_database, runtime_settings) -> None:
    """S-03: a pending session leaves an MFA_CHALLENGE_STARTED event (CHALLENGE or ENROLLMENT); a Patient without factor
    gets LOGIN_SUCCESS as before and no such event."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    create_user(identity_database, email="nurse.review@example.com", roles=("NURSE",))
    grant_portal_link(identity_database, create_user(identity_database, email="mario.rossi@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        for email in (DOCTOR, "nurse.review@example.com", "mario.rossi@example.com"):
            assert raw_login(client, email).status_code == 200
    with identity_database() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "MFA_CHALLENGE_STARTED")).all()
        assert sorted((e.metadata_json or {}).get("reason_code") for e in events) == ["CHALLENGE", "ENROLLMENT"]
        assert all(e.actor_session_id is not None for e in events)


def test_non_ascii_digits_and_nul_identifiers_are_ordinary_failures(identity_database, runtime_settings) -> None:
    """S-05: Unicode digits in a code and a NUL in the e-mail are refused like any wrong input (never a 500)."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        arabic = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "١٢٣٤٥٦"})
        assert arabic.status_code == 401 and arabic.json()["code"] == "MFA_CODE_INVALID"
        nul = client.post("/api/v2/auth/login/verified", headers=ORIGIN, json={
            "email": "doctor\u0000@example.com", "password": PASSWORD, "account_context": "STAFF", "method": "TOTP", "code": "123456"})
        assert nul.status_code == 401
    assert audit_count(identity_database, "MFA_CHALLENGE_FAILED") == 1


def test_a_new_mfa_window_starts_without_the_previous_refusal_counters(identity_database, runtime_settings) -> None:
    """S-07: when the 15-minute window expires, the aggregated refusal counters restart with the window."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        for _ in range(5):
            client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "000000"})
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        assert client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "000000"}).status_code == 429
        clock.advance(minutes=15, seconds=1)
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        assert client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "000000"}).status_code == 401
    with identity_database() as db:
        rows = db.scalars(select(AuthThrottle)).all()
        assert [(row.attempt_count, row.blocked_count, row.first_blocked_at) for row in rows] == [(1, 0, None)]
