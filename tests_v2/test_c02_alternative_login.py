"""C02 T7 — verified alternative path while the password throttle blocks an account (ADR-040, ADR-042 D6, L3-BL-LOCK).

The path never accepts a password alone. Passkey variant: discoverable assertion verified first, then the password, so a
third party without the authenticator cannot exhaust it. TOTP / recovery-code variant: own per-account budget, which a
third party who knows the e-mail CAN exhaust -> documented PARTIAL, pinned by a test.
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.v2.identity.models import User
from tests_v2.identity_support import PASSWORD, create_user
from tests_v2.mfa_support import StepClock, audit_count, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_c02_mfa_webauthn import _enrolled_passkey
from tests_v2.test_identity_api import ORIGIN, identity_app
from tests_v2.webauthn_support import SoftAuthenticator

DOCTOR = "doctor.alternative@example.com"
PATIENT = "patient.alternative@example.com"
PATH = "/api/v2/auth/login/verified"


def _block(client, email) -> None:
    statuses = [raw_login(client, email, password="Password sbagliata ma lunga").status_code for _ in range(5)]
    assert statuses == [401, 401, 401, 401, 429]
    assert raw_login(client, email).status_code == 429  # SEC-03: the correct password alone stays refused


def _passkey_options(client):
    response = client.post(f"{PATH}/options", headers=ORIGIN, json={})
    assert response.status_code == 200, response.text
    return response.json()["data"]


def _with_passkey(client, email, authenticator, *, password=PASSWORD, options=None):
    options = options or _passkey_options(client)
    return client.post(PATH, headers=ORIGIN, json={
        "email": email, "password": password, "account_context": "STAFF", "method": "WEBAUTHN",
        "challenge_id": options["challenge_id"], "credential": authenticator.get(options["public_key"]),
    })


def _with_code(client, email, method, code, *, password=PASSWORD, context="STAFF"):
    return client.post(PATH, headers=ORIGIN, json={
        "email": email, "password": password, "account_context": context, "method": method, "code": code,
    })


def test_blocked_staff_signs_in_with_passkey_and_password(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock, email=DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        _block(client, DOCTOR)
        options = _passkey_options(client)
        assert options["public_key"]["allowCredentials"] == [] and options["public_key"]["rpId"] == "testserver"
        signed_in = _with_passkey(client, DOCTOR, authenticator, options=options)
        assert signed_in.status_code == 200, signed_in.text
        data = signed_in.json()["data"]
        assert data["mfa_state"] == "SATISFIED" and data["capabilities"]
        assert client.get("/api/v2/auth/session").json()["data"]["mfa_state"] == "SATISFIED"
        assert raw_login(client, DOCTOR).status_code == 429  # the shared bucket is not reset for the attacker
    assert audit_count(identity_database, "LOGIN_VERIFIED_ALTERNATIVE") == 1
    assert audit_count(identity_database, "LOGIN_SUCCESS") == 2  # enrolment login + alternative login


def test_passkey_path_never_opens_a_session_without_both_factors(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    create_user(identity_database, email="nurse.alternative@example.com", roles=("NURSE",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock, email=DOCTOR)
    foreign = _enrolled_passkey(identity_database, runtime_settings, clock, email="nurse.alternative@example.com")
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        _block(client, DOCTOR)
        password_only = client.post(PATH, headers=ORIGIN, json={
            "email": DOCTOR, "password": PASSWORD, "account_context": "STAFF"})
        assert password_only.status_code == 422
        assert _with_passkey(client, DOCTOR, authenticator, password="Password sbagliata ma lunga").status_code == 401
        assert _with_passkey(client, DOCTOR, foreign).status_code == 401  # another account's passkey
        options = _passkey_options(client)
        assert _with_passkey(client, DOCTOR, SoftAuthenticator(), options=options).status_code == 401
        reused = _with_passkey(client, DOCTOR, authenticator, options=options)  # challenge consumed by the failure
        assert reused.status_code == 400 and reused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
        assert client.get("/api/v2/auth/session").status_code == 401
    assert audit_count(identity_database, "LOGIN_VERIFIED_ALTERNATIVE") == 0


def test_a_third_party_cannot_exhaust_the_passkey_path(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock, email=DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=clock)) as attacker:
        _block(attacker, DOCTOR)
        outcomes = {_with_passkey(attacker, DOCTOR, SoftAuthenticator(), password=f"Tentativo-{n}-abbastanza-lungo").status_code
                    for n in range(12)}
        assert outcomes == {401}
    with TestClient(identity_app(runtime_settings, clock=clock)) as owner:  # same client address (shared NAT)
        assert _with_passkey(owner, DOCTOR, authenticator).status_code == 200


def test_another_account_holder_cannot_spend_the_passkey_budget_of_a_victim(identity_database, runtime_settings) -> None:
    """A valid assertion from ANOTHER account's passkey, sent with the victim's e-mail, must only ever count against the
    credential owner: the victim's passkey path stays open (advisor review of T7)."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    create_user(identity_database, email="nurse.alternative@example.com", roles=("NURSE",))
    clock = StepClock()
    owner = _enrolled_passkey(identity_database, runtime_settings, clock, email=DOCTOR)
    insider = _enrolled_passkey(identity_database, runtime_settings, clock, email="nurse.alternative@example.com")
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        _block(client, DOCTOR)
        outcomes = [_with_passkey(client, DOCTOR, insider, password=f"Tentativo-{n}-abbastanza-lungo").status_code
                    for n in range(6)]
        assert set(outcomes) <= {401, 429}
        assert _with_passkey(client, DOCTOR, owner).status_code == 200


def test_blocked_staff_signs_in_with_totp_and_password_once_per_code(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        _block(client, DOCTOR)
        code = code_at(secret, clock.now())
        assert _with_code(client, DOCTOR, "TOTP", code, password="Password sbagliata ma lunga").status_code == 401
        clock.advance(seconds=30)
        code = code_at(secret, clock.now())
        signed_in = _with_code(client, DOCTOR, "TOTP", code)
        assert signed_in.status_code == 200 and signed_in.json()["data"]["mfa_state"] == "SATISFIED"
        assert _with_code(client, DOCTOR, "TOTP", code).status_code == 401  # replay of the accepted step
    assert audit_count(identity_database, "LOGIN_VERIFIED_ALTERNATIVE") == 1


def test_recovery_code_variant_is_single_use(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        enrolment = client.post("/api/v2/auth/mfa/totp/enroll", headers=mutation_headers(csrf), json={}).json()["data"]
        codes = client.post("/api/v2/auth/mfa/totp/confirm", headers=mutation_headers(csrf), json={
            "factor_public_id": enrolment["factor_public_id"], "code": code_at(enrolment["secret"], clock.now()),
        }).json()["data"]["recovery_codes"]
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        _block(client, DOCTOR)
        assert _with_code(client, DOCTOR, "RECOVERY_CODE", codes[0]).status_code == 200
        assert _with_code(client, DOCTOR, "RECOVERY_CODE", codes[0]).status_code == 401
    assert audit_count(identity_database, "MFA_RECOVERY_CODE_USED") == 1


def test_code_variant_budget_can_be_exhausted_by_a_third_party(identity_database, runtime_settings) -> None:
    """Documented PARTIAL (ADR-042 D6): wrong codes for a known e-mail exhaust the per-account alternative budget."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        statuses = [_with_code(client, DOCTOR, "TOTP", "000000", password="x" * 12).status_code for _ in range(5)]
        assert statuses == [401, 401, 401, 401, 429]
        assert _with_code(client, DOCTOR, "TOTP", code_at(secret, clock.now())).status_code == 429
        clock.advance(minutes=15, seconds=1)
        assert _with_code(client, DOCTOR, "TOTP", code_at(secret, clock.now())).status_code == 200
    assert audit_count(identity_database, "AUTH_THROTTLE_ACTIVATED") == 1


def test_accounts_without_a_strong_factor_or_not_active_get_no_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=PATIENT, roles=("PATIENT",))
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with identity_database.begin() as db:
        db.execute(update(User).where(User.email == DOCTOR).values(status="SUSPENDED"))
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        assert _with_code(client, PATIENT, "TOTP", "123456", context="PATIENT").status_code == 401
        assert _with_code(client, DOCTOR, "TOTP", code_at(secret, clock.now())).status_code == 401
        assert _with_code(client, "nobody@example.com", "TOTP", "123456").status_code == 401
        assert client.get("/api/v2/auth/session").status_code == 401
