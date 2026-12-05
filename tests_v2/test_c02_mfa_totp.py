"""C02 T4 — TOTP enrolment and verification, recovery codes, MFA throttle (ADR-040, ADR-042 D1/D4/D5)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.mfa_crypto import decrypt_seed, mfa_keys
from app.v2.identity.models import AuthThrottle, MfaFactor, MfaRecoveryCode, Session as IdentitySession
from tests_v2.identity_support import create_user
from tests_v2.mfa_support import (StepClock, audit_count, code_at, mutation_headers, raw_login, seed_active_totp)
from tests_v2.test_identity_api import identity_app

DOCTOR = "doctor.totp@example.com"


def _enroll(client, csrf):
    response = client.post("/api/v2/auth/mfa/totp/enroll", headers=mutation_headers(csrf), json={"label": "Telefono"})
    assert response.status_code == 201, response.text
    return response.json()["data"]


def test_staff_first_login_enrols_totp_and_completes_authentication(identity_database, runtime_settings) -> None:
    # SYSADMIN: the bare identity fixture grants it /admin/users, a protected API outside /auth/ that answers 200 once the
    # session is complete (a bare DOCTOR has no clinical staff record and would get an authorization 403 instead).
    admin = "sysadmin.totp@example.com"  # context_for() maps "sysadmin" e-mails to the ADMINISTRATION login context
    create_user(identity_database, email=admin, roles=("SYSADMIN",))
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, admin).json()["data"]["csrf_token"]
        pending = client.get("/api/v2/admin/users")
        assert pending.status_code == 401 and pending.json()["code"] == "MFA_REQUIRED"
        enrolment = _enroll(client, csrf)
        assert enrolment["otpauth_uri"].startswith("otpauth://totp/Salus")
        assert enrolment["qr_svg_data_uri"].startswith("data:image/svg+xml")
        secret = enrolment["secret"]
        wrong = client.post("/api/v2/auth/mfa/totp/confirm", headers=mutation_headers(csrf),
                            json={"factor_public_id": enrolment["factor_public_id"], "code": "000000"})
        assert wrong.status_code == 401 and wrong.json()["code"] == "MFA_CODE_INVALID"
        done = client.post("/api/v2/auth/mfa/totp/confirm", headers=mutation_headers(csrf),
                           json={"factor_public_id": enrolment["factor_public_id"], "code": code_at(secret, clock.now())})
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert data["session"]["mfa_state"] == "SATISFIED" and data["session"]["capabilities"]
        assert len(data["recovery_codes"]) == 10
        assert client.get("/api/v2/admin/users").status_code == 200
    with identity_database() as db:
        factor = db.scalar(select(MfaFactor))
        assert factor.status == "ACTIVE" and secret.encode() not in factor.totp_seed_ciphertext
        assert decrypt_seed(mfa_keys(runtime_settings).seed_key, factor.totp_seed_ciphertext,
                            owner=str(factor.public_id).encode()) == secret
        assert db.scalar(select(func.count()).select_from(MfaRecoveryCode)) == 10
    assert audit_count(identity_database, "MFA_FACTOR_ENROLLED") == 1
    assert audit_count(identity_database, "LOGIN_SUCCESS") == 1


def test_challenge_accepts_a_fresh_code_and_rejects_its_replay(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    code = code_at(secret, clock.now())
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        ok = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": code})
        assert ok.status_code == 200 and ok.json()["data"]["mfa_state"] == "SATISFIED"
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:  # same step: replay of the same code
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        replay = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": code})
        assert replay.status_code == 401 and replay.json()["code"] == "MFA_CODE_INVALID"
        clock.advance(seconds=30)
        fresh = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf),
                            json={"method": "TOTP", "code": code_at(secret, clock.now())})
        assert fresh.status_code == 200
    assert audit_count(identity_database, "MFA_CHALLENGE_SUCCEEDED") == 2
    assert audit_count(identity_database, "MFA_CHALLENGE_FAILED") == 1


def test_recovery_code_is_single_use(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        enrolment = _enroll(client, csrf)
        codes = client.post("/api/v2/auth/mfa/totp/confirm", headers=mutation_headers(csrf),
                            json={"factor_public_id": enrolment["factor_public_id"],
                                  "code": code_at(enrolment["secret"], clock.now())}).json()["data"]["recovery_codes"]
    for expected in (200, 401):
        with TestClient(identity_app(runtime_settings, clock=clock)) as client:
            csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
            response = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf),
                                   json={"method": "RECOVERY_CODE", "code": codes[0].lower()})
            assert response.status_code == expected
    assert audit_count(identity_database, "MFA_RECOVERY_CODE_USED") == 1


def test_concurrent_use_of_one_recovery_code_has_a_single_winner(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        enrolment = _enroll(client, csrf)
        code = client.post("/api/v2/auth/mfa/totp/confirm", headers=mutation_headers(csrf),
                           json={"factor_public_id": enrolment["factor_public_id"],
                                 "code": code_at(enrolment["secret"], clock.now())}).json()["data"]["recovery_codes"][0]
    clients = [TestClient(app) for _ in range(4)]
    tokens = [raw_login(c, DOCTOR).json()["data"]["csrf_token"] for c in clients]
    barrier = Barrier(4)

    def attempt(index):
        barrier.wait()
        return clients[index].post("/api/v2/auth/mfa/verify", headers=mutation_headers(tokens[index]),
                                   json={"method": "RECOVERY_CODE", "code": code}).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(attempt, range(4)))
    assert sorted(outcomes) == [200, 401, 401, 401]


def test_five_wrong_codes_lock_the_challenge_and_revoke_the_pending_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        statuses = [client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf),
                                json={"method": "TOTP", "code": "123456"}).status_code for _ in range(6)]
        # 4 failures answer 401; the 5th exhausts the budget (429) and revokes the pending session, so the 6th is 401.
        assert statuses[:4] == [401] * 4 and statuses[4] == 429 and statuses[5] == 401
        assert client.get("/api/v2/auth/session").status_code == 401
    assert audit_count(identity_database, "AUTH_THROTTLE_ACTIVATED") == 1


def test_refusals_of_an_exhausted_mfa_budget_are_aggregated_not_audited_one_by_one(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        for _ in range(5):
            client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": "123456"})
        for _ in range(3):  # new pending sessions while the budget is exhausted: even the right code is refused
            csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
            refused = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf),
                                  json={"method": "TOTP", "code": code_at(secret, clock.now())})
            assert refused.status_code == 429
            assert client.get("/api/v2/auth/session").status_code == 401  # the pending session is ended
    assert audit_count(identity_database, "AUTH_THROTTLE_ACTIVATED") == 1
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.blocked_count).where(AuthThrottle.blocked_count > 0)) == 3


def test_password_bucket_is_reset_only_by_the_completed_second_factor(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        for _ in range(2):
            raw_login(client, DOCTOR, password="Password sbagliata ma lunga")
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        with identity_database() as db:
            assert db.scalar(select(func.count()).select_from(AuthThrottle)) == 1
        client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf),
                    json={"method": "TOTP", "code": code_at(secret, clock.now())})
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuthThrottle)) == 0


def test_enrolment_is_refused_while_an_existing_factor_must_be_verified(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        response = client.post("/api/v2/auth/mfa/totp/enroll", headers=mutation_headers(csrf), json={})
        assert response.status_code == 409
    with identity_database() as db:
        assert db.scalar(select(IdentitySession.mfa_state)) == "CHALLENGE"
