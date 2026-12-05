"""C02 T5 — WebAuthn/passkey registration and authentication (ADR-040, ADR-042 D1/D4/D5), relying-party derivation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from webauthn.helpers import base64url_to_bytes

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import MfaChallenge, MfaFactor
from app.v2.main import create_app
from app.v2.platform.config import ConfigurationError
from tests_v2.identity_support import PASSWORD, create_user
from tests_v2.mfa_support import StepClock, audit_count, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import identity_app
from tests_v2.webauthn_support import SoftAuthenticator

SYSADMIN = "sysadmin.passkey@example.com"
DOCTOR = "doctor.passkey@example.com"
BASE = "/api/v2/auth/mfa/webauthn"


def _registration_options(client, csrf):
    response = client.post(f"{BASE}/registration/options", headers=mutation_headers(csrf), json={})
    assert response.status_code == 200, response.text
    return response.json()["data"]["public_key"]


def _register(client, csrf, authenticator, label="Chiave di sicurezza"):
    public_key = _registration_options(client, csrf)
    return client.post(f"{BASE}/registration/verify", headers=mutation_headers(csrf),
                       json={"credential": authenticator.create(public_key), "label": label})


def _authentication_options(client, csrf):
    response = client.post(f"{BASE}/authentication/options", headers=mutation_headers(csrf), json={})
    assert response.status_code == 200, response.text
    return response.json()["data"]["public_key"]


def _verify(client, csrf, credential):
    return client.post(f"{BASE}/authentication/verify", headers=mutation_headers(csrf), json={"credential": credential})


def _enrolled_passkey(identity_database, runtime_settings, clock, email=DOCTOR) -> SoftAuthenticator:
    authenticator = SoftAuthenticator()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, email).json()["data"]["csrf_token"]
        assert _register(client, csrf, authenticator).status_code == 200
    return authenticator


def test_staff_first_login_registers_a_passkey_and_completes_authentication(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=SYSADMIN, roles=("SYSADMIN",))
    authenticator = SoftAuthenticator()
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        login = raw_login(client, SYSADMIN).json()["data"]
        assert login["mfa_state"] == "ENROLLMENT" and "WEBAUTHN" in login["mfa_methods"]
        csrf = login["csrf_token"]
        public_key = _registration_options(client, csrf)
        assert public_key["rp"]["id"] == "testserver" and public_key["attestation"] == "none"
        assert public_key["authenticatorSelection"]["residentKey"] == "required"
        assert public_key["authenticatorSelection"]["userVerification"] == "preferred"
        handle = base64url_to_bytes(public_key["user"]["id"])
        assert len(handle) == 16 and SYSADMIN.encode() not in handle  # opaque user handle, never the e-mail
        done = client.post(f"{BASE}/registration/verify", headers=mutation_headers(csrf),
                           json={"credential": authenticator.create(public_key), "label": "Chiave di sicurezza"})
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert data["session"]["mfa_state"] == "SATISFIED" and data["session"]["capabilities"]
        assert len(data["recovery_codes"]) == 10
        assert client.get("/api/v2/admin/users").status_code == 200
    with identity_database() as db:
        factor = db.scalar(select(MfaFactor))
        assert (factor.kind, factor.status, factor.label) == ("WEBAUTHN", "ACTIVE", "Chiave di sicurezza")
        assert factor.credential_id == authenticator.credential_id and factor.totp_seed_ciphertext is None
        assert db.scalar(select(func.count()).select_from(MfaChallenge).where(MfaChallenge.consumed_at.is_(None))) == 0
    assert audit_count(identity_database, "MFA_FACTOR_ENROLLED") == 1
    assert audit_count(identity_database, "LOGIN_SUCCESS") == 1


def test_passkey_assertion_completes_the_challenge_and_its_replay_is_rejected(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        login = raw_login(client, DOCTOR).json()["data"]
        assert login["mfa_state"] == "CHALLENGE" and {"WEBAUTHN", "RECOVERY_CODE"} <= set(login["mfa_methods"])
        public_key = _authentication_options(client, login["csrf_token"])
        assert public_key["rpId"] == "testserver" and public_key["userVerification"] == "preferred"
        assert [item["id"] for item in public_key["allowCredentials"]] == [authenticator.credential_b64]
        first = authenticator.get(public_key)
        ok = _verify(client, login["csrf_token"], first)
        assert ok.status_code == 200 and ok.json()["data"]["mfa_state"] == "SATISFIED"
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        _authentication_options(client, csrf)
        replay = _verify(client, csrf, first)  # signed over the previous, consumed challenge
        assert replay.status_code == 401 and replay.json()["code"] == "MFA_CODE_INVALID"
        # a fresh challenge and a genuine assertion still complete the session after the rejected replay
        late = _verify(client, csrf, authenticator.get(_authentication_options(client, csrf)))
        assert late.status_code == 200
        accepted_count = authenticator.sign_count  # the refused probes below must not move the stored counter
        stale = _verify(client, csrf, authenticator.get({"rpId": "testserver", "challenge": "AAAA"}))
        assert stale.status_code == 403 and stale.json()["code"] == "INVALID_CSRF"  # pending CSRF retired (C02.1)
        again = _verify(client, late.json()["data"]["csrf_token"],
                        authenticator.get({"rpId": "testserver", "challenge": "AAAA"}))
        assert again.status_code == 409  # the session is already complete
    with identity_database() as db:
        assert db.scalar(select(MfaFactor.sign_count)) == accepted_count == 2
    assert audit_count(identity_database, "MFA_CHALLENGE_SUCCEEDED") == 2
    assert audit_count(identity_database, "MFA_CHALLENGE_FAILED") == 1


def test_consumed_challenge_cannot_be_reused(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        public_key = _authentication_options(client, csrf)
        wrong = _verify(client, csrf, authenticator.get(public_key, origin="http://evil.test"))
        assert wrong.status_code == 401
        reused = _verify(client, csrf, authenticator.get(public_key))
        assert reused.status_code == 400 and reused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"


def test_foreign_origin_unknown_credential_and_regressed_counter_are_rejected(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        assert _verify(client, csrf, authenticator.get(_authentication_options(client, csrf), sign_count=5)).status_code == 200
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        statuses = [
            _verify(client, csrf, authenticator.get(_authentication_options(client, csrf), origin="http://evil.test")).status_code,
            _verify(client, csrf, SoftAuthenticator().get(_authentication_options(client, csrf))).status_code,
            _verify(client, csrf, authenticator.get(_authentication_options(client, csrf), sign_count=3)).status_code,
        ]
        assert statuses == [401, 401, 401]
        assert client.get("/api/v2/auth/session").json()["data"]["mfa_state"] == "CHALLENGE"
    with identity_database() as db:
        assert db.scalar(select(MfaFactor.sign_count)) == 5
    assert audit_count(identity_database, "MFA_CHALLENGE_FAILED") == 3


def test_expired_challenge_is_refused_without_spending_the_budget(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    authenticator = _enrolled_passkey(identity_database, runtime_settings, clock)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        public_key = _authentication_options(client, csrf)
        clock.advance(seconds=301)
        expired = _verify(client, csrf, authenticator.get(public_key))
        assert expired.status_code == 400 and expired.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
    assert audit_count(identity_database, "MFA_CHALLENGE_FAILED") == 0


def test_ceremonies_are_refused_in_the_wrong_session_state(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    create_user(identity_database, email="nurse.passkey@example.com", roles=("NURSE",))
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:  # CHALLENGE: no new factor
        csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        assert client.post(f"{BASE}/registration/options", headers=mutation_headers(csrf), json={}).status_code == 409
        # no active passkey: nothing to assert with
        assert client.post(f"{BASE}/authentication/options", headers=mutation_headers(csrf), json={}).status_code == 409
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:  # ENROLLMENT: nothing to assert yet
        csrf = raw_login(client, "nurse.passkey@example.com").json()["data"]["csrf_token"]
        assert client.post(f"{BASE}/authentication/options", headers=mutation_headers(csrf), json={}).status_code == 409


def test_webauthn_is_not_offered_when_no_trusted_origin_has_a_domain_name(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    origin = {"Origin": "http://127.0.0.1:18080"}
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://127.0.0.1:18080"})
    with TestClient(create_app(settings, clock=StepClock(), identity_delivery=InMemoryIdentityDelivery())) as client:
        login = client.post("/api/v2/auth/login", headers=origin,
                            json={"email": DOCTOR, "password": PASSWORD, "account_context": "STAFF"})
        assert login.status_code == 200, login.text
        data = login.json()["data"]
        assert data["mfa_methods"] == ["TOTP"]
        refused = client.post(f"{BASE}/registration/options", headers={**origin, "X-CSRF-Token": data["csrf_token"]}, json={})
        assert refused.status_code == 409


def test_passkeys_are_offered_only_to_pages_served_from_the_relying_party_host(identity_database, runtime_settings) -> None:
    """With TRUSTED_ORIGINS = IP + localhost the RP is `localhost`: a page on the IP origin must not show a passkey
    button that the browser would always refuse (no non-functional control); the localhost page gets it."""
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://127.0.0.1:18080,http://localhost:18080"})
    offered = {}
    for origin in ("http://127.0.0.1:18080", "http://localhost:18080"):
        with TestClient(create_app(settings, clock=StepClock(), identity_delivery=InMemoryIdentityDelivery())) as client:
            login = client.post("/api/v2/auth/login", headers={"Origin": origin},
                                json={"email": DOCTOR, "password": PASSWORD, "account_context": "STAFF"})
            assert login.status_code == 200, login.text
            restored = client.get("/api/v2/auth/session", headers={"Host": origin.split("//", 1)[1]})
            offered[origin] = (login.json()["data"]["mfa_methods"], restored.json()["data"]["mfa_methods"])
    assert offered["http://127.0.0.1:18080"] == (["TOTP"], ["TOTP"])
    assert offered["http://localhost:18080"] == (["TOTP", "WEBAUTHN"], ["TOTP", "WEBAUTHN"])
    # the anonymous alternative path follows the same rule: no challenge for a page that cannot use it
    with TestClient(create_app(settings, clock=StepClock(), identity_delivery=InMemoryIdentityDelivery())) as client:
        statuses = [client.post("/api/v2/auth/login/verified/options", headers={"Origin": origin}, json={}).status_code
                    for origin in ("http://127.0.0.1:18080", "http://localhost:18080")]
    assert statuses == [409, 200]


@pytest.mark.parametrize(
    ("origins", "rp_id", "expected"),
    [
        ("https://salus.example.invalid", None, ("salus.example.invalid", {"https://salus.example.invalid"})),
        ("http://127.0.0.1:18080,http://localhost:18080", None, ("localhost", {"http://localhost:18080"})),
        ("http://127.0.0.1:18080", None, None),
        ("https://a.example.org,https://b.example.org", None, None),
        ("https://a.example.org,https://b.example.org", "example.org",
         ("example.org", {"https://a.example.org", "https://b.example.org"})),
    ],
)
def test_relying_party_is_derived_from_trusted_origins(runtime_settings, origins, rp_id, expected) -> None:
    party = runtime_settings.model_copy(update={"trusted_origins": origins, "webauthn_rp_id": rp_id}).webauthn_relying_party()
    assert (None if party is None else (party.rp_id, set(party.origins))) == expected


@pytest.mark.parametrize("rp_id", ["10.0.0.1", "other.example", "https://salus.example.invalid"])
def test_invalid_relying_party_configuration_fails_closed(runtime_settings, rp_id) -> None:
    settings = runtime_settings.model_copy(update={"trusted_origins": "https://salus.example.invalid", "webauthn_rp_id": rp_id})
    with pytest.raises(ConfigurationError):
        settings.webauthn_relying_party()

