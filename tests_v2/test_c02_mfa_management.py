"""C02 T6 — factor management, recovery-code regeneration, step-up for factor changes, assisted reset by an administrator
(ADR-040 "recupero assistito", ADR-042 D3/D8/D9)."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.models import MfaFactor, MfaRecoveryCode, User
from tests_v2.identity_support import create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, audit_count, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import identity_app, login as complete_login

DOCTOR = "doctor.factors@example.com"
PATIENT = "patient.factors@example.com"
SYSADMIN = "sysadmin.factors@example.com"
MFA = "/api/v2/auth/mfa"


def _verified(client, email, secret, clock) -> str:
    """Password + TOTP challenge -> SATISFIED session; returns its CSRF token (regenerated on completion, C02.1)."""
    pending = raw_login(client, email).json()["data"]["csrf_token"]
    done = client.post(f"{MFA}/verify", headers=mutation_headers(pending), json={"method": "TOTP", "code": code_at(secret, clock.now())})
    assert done.status_code == 200, done.text
    csrf = done.json()["data"]["csrf_token"]
    assert csrf != pending
    return csrf


def _enrol_totp(client, csrf, clock) -> list[str]:
    enrolment = client.post(f"{MFA}/totp/enroll", headers=mutation_headers(csrf), json={"label": "Telefono"})
    assert enrolment.status_code == 201, enrolment.text
    data = enrolment.json()["data"]
    confirm = client.post(f"{MFA}/totp/confirm", headers=mutation_headers(csrf),
                          json={"factor_public_id": data["factor_public_id"], "code": code_at(data["secret"], clock.now())})
    assert confirm.status_code == 200, confirm.text
    return confirm.json()["data"]["recovery_codes"]


def _factor_ids(identity_database, email) -> list[str]:
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        return [str(x) for x in db.scalars(select(MfaFactor.public_id).where(
            MfaFactor.user_id == user_id, MfaFactor.status == "ACTIVE").order_by(MfaFactor.id))]


def test_factor_list_shows_own_active_factors_without_secrets(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        pending_csrf = raw_login(client, DOCTOR).json()["data"]["csrf_token"]
        assert client.get(f"{MFA}/factors").json()["code"] == "MFA_REQUIRED"  # not before the second factor
        client.post(f"{MFA}/verify", headers=mutation_headers(pending_csrf),
                    json={"method": "TOTP", "code": code_at(secret, clock.now())})
        listing = client.get(f"{MFA}/factors")
        assert listing.status_code == 200, listing.text
        data = listing.json()["data"]
    assert data["required"] is True and data["recovery_codes_remaining"] == 0
    assert [(f["kind"], f["status"]) for f in data["factors"]] == [("TOTP", "ACTIVE")]
    exposed = set().union(*(f.keys() for f in data["factors"]))
    assert not exposed & {"secret", "totp_seed_ciphertext", "credential_public_key", "credential_id", "id", "user_id"}


def test_staff_keep_at_least_one_factor_and_a_removal_ends_the_other_sessions(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    seed_active_totp(identity_database, runtime_settings, DOCTOR)
    first, second = _factor_ids(identity_database, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as other, TestClient(app) as client:
        _verified(other, DOCTOR, secret, clock)
        clock.advance(seconds=30)
        csrf = _verified(client, DOCTOR, secret, clock)
        removed = client.delete(f"{MFA}/factors/{second}", headers=mutation_headers(csrf))
        assert removed.status_code == 200, removed.text
        assert [f["public_id"] for f in removed.json()["data"]["factors"]] == [first]
        assert other.get("/api/v2/auth/session").status_code == 401  # a factor change ends the other sessions
        assert client.get("/api/v2/auth/session").status_code == 200
        last = client.delete(f"{MFA}/factors/{first}", headers=mutation_headers(csrf))
        assert last.status_code == 409 and last.json()["code"] == "MFA_LAST_FACTOR"
    assert _factor_ids(identity_database, DOCTOR) == [first]
    assert audit_count(identity_database, "MFA_FACTOR_REVOKED") == 1


def test_patient_may_remove_the_last_factor_and_its_recovery_codes_stop_working(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email=PATIENT, roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, PATIENT).json()["data"]["csrf_token"]  # optional MFA: SATISFIED without a factor
        codes = _enrol_totp(client, csrf, clock)
        assert len(codes) == 10
        (factor,) = _factor_ids(identity_database, PATIENT)
        removed = client.delete(f"{MFA}/factors/{factor}", headers=mutation_headers(csrf))
        assert removed.status_code == 200 and removed.json()["data"]["recovery_codes_remaining"] == 0
        assert removed.json()["data"]["required"] is False
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        assert raw_login(client, PATIENT).json()["data"]["mfa_state"] == "SATISFIED"
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(MfaRecoveryCode.used_at.is_(None))) == 0


def test_factor_changes_require_a_recent_authentication(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    (factor,) = _factor_ids(identity_database, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = _verified(client, DOCTOR, secret, clock)
        clock.advance(minutes=11)
        attempts = {
            "revoke": client.delete(f"{MFA}/factors/{factor}", headers=mutation_headers(csrf)),
            "codes": client.post(f"{MFA}/recovery-codes", headers=mutation_headers(csrf), json={}),
            "totp": client.post(f"{MFA}/totp/enroll", headers=mutation_headers(csrf), json={}),
            "passkey": client.post(f"{MFA}/webauthn/registration/options", headers=mutation_headers(csrf), json={}),
        }
        assert {name: (r.status_code, r.json()["code"]) for name, r in attempts.items()} == {
            name: (403, "REAUTHENTICATION_REQUIRED") for name in attempts
        }
        assert client.get(f"{MFA}/factors").status_code == 200  # reading stays available


def test_regenerated_recovery_codes_replace_the_previous_set(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email=PATIENT, roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, PATIENT).json()["data"]["csrf_token"]
        old = _enrol_totp(client, csrf, clock)
        fresh = client.post(f"{MFA}/recovery-codes", headers=mutation_headers(csrf), json={})
        assert fresh.status_code == 201, fresh.text
        new = fresh.json()["data"]["recovery_codes"]
    assert len(new) == 10 and not set(new) & set(old)
    outcomes = []
    for code in (old[0], new[0]):
        with TestClient(identity_app(runtime_settings, clock=clock)) as client:
            pending = raw_login(client, PATIENT).json()["data"]
            assert pending["mfa_state"] == "CHALLENGE"
            outcomes.append(client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                                        json={"method": "RECOVERY_CODE", "code": code}).status_code)
    assert outcomes == [401, 200]
    assert audit_count(identity_database, "MFA_RECOVERY_CODES_REGENERATED") == 1


def test_adding_a_factor_ends_the_other_sessions(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email=PATIENT, roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as other, TestClient(app) as client:
        raw_login(other, PATIENT)
        csrf = raw_login(client, PATIENT).json()["data"]["csrf_token"]
        _enrol_totp(client, csrf, clock)
        assert other.get("/api/v2/auth/session").status_code == 401
        assert client.get("/api/v2/auth/session").status_code == 200


def test_administrator_reset_revokes_factors_codes_and_sessions(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=SYSADMIN, roles=("SYSADMIN",))
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    with identity_database() as db:
        doctor_id, admin_id = (str(db.scalar(select(User.public_id).where(User.email == e))) for e in (DOCTOR, SYSADMIN))
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as doctor, TestClient(app) as admin:
        doctor_csrf = _verified(doctor, DOCTOR, secret, clock)
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        denied = doctor.post(f"/api/v2/admin/users/{admin_id}/mfa/reset", headers=mutation_headers(doctor_csrf),
                             json={"reason_code": "DEVICE_LOST", "identity_verified": True})
        assert denied.status_code == 403
        own = admin.post(f"/api/v2/admin/users/{admin_id}/mfa/reset", headers=mutation_headers(csrf),
                         json={"reason_code": "DEVICE_LOST", "identity_verified": True})
        assert own.status_code == 403  # no self-service bypass through the administrative path
        reset = admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf),
                           json={"reason_code": "DEVICE_LOST", "identity_verified": True})
        assert reset.status_code == 204, reset.text
        assert doctor.get("/api/v2/auth/session").status_code == 401
    assert _factor_ids(identity_database, DOCTOR) == []
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        assert raw_login(client, DOCTOR).json()["data"]["mfa_state"] == "ENROLLMENT"  # staff must enrol again
    assert audit_count(identity_database, "MFA_FACTORS_RESET") == 1
