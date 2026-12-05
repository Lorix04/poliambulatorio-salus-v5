"""C02.1 / C02-EXT-03 — order of the checks in the verified alternative login, code variant.

External review: a valid recovery code sent with a wrong password was spent (the failure is raised after the
transaction commits), so a mistyped password during a lockout burned one of the few one-time codes. A recovery code is
now spent only when the whole sign-in succeeds (password, e-mail, single active role, account context). Every attempt
that reaches the account checks costs exactly one password verification (a dummy hash when the code or the account is
unknown), so the response time does not reveal whether a code is valid. The TOTP step is unchanged (see ADR-042 D6).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.mfa_crypto import hash_recovery_code, mfa_keys
from app.v2.identity.models import AuditEvent, MfaRecoveryCode, User
from tests_v2.identity_support import NOW, create_user
from tests_v2.mfa_support import StepClock, audit_count, code_at, seed_active_totp
from tests_v2.test_c02_alternative_login import _block, _with_code
from tests_v2.test_identity_api import identity_app

DOCTOR = "doctor.codeorder@example.com"
RECOVERY = "ORDE-RCOD-E000-0001"
WRONG = "Password sbagliata ma lunga"


def _seed(identity_database, settings) -> str:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, settings, DOCTOR)
    with identity_database.begin() as db:
        user_id = db.scalar(select(User.id).where(User.email == DOCTOR))
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=hash_recovery_code(mfa_keys(settings).recovery_key, RECOVERY),
                               created_at=NOW))
    return secret


def _unused(identity_database) -> bool:
    with identity_database() as db:
        return db.scalar(select(MfaRecoveryCode.used_at)) is None


def test_a_wrong_password_does_not_spend_the_recovery_code(identity_database, runtime_settings) -> None:
    _seed(identity_database, runtime_settings)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as client:
        _block(client, DOCTOR)
        refused = _with_code(client, DOCTOR, "RECOVERY_CODE", RECOVERY, password=WRONG)
        assert refused.status_code == 401 and refused.json()["code"] == "UNAUTHENTICATED"
        assert _unused(identity_database)
        assert audit_count(identity_database, "MFA_RECOVERY_CODE_USED") == 0
        wrong_context = _with_code(client, DOCTOR, "RECOVERY_CODE", RECOVERY, context="PATIENT")
        assert wrong_context.status_code == 401 and _unused(identity_database)
        # the legitimate user retries with the right password: the same code still opens exactly one session
        signed_in = _with_code(client, DOCTOR, "RECOVERY_CODE", RECOVERY)
        assert signed_in.status_code == 200 and signed_in.json()["data"]["mfa_state"] == "SATISFIED"
        assert not _unused(identity_database)
        assert _with_code(client, DOCTOR, "RECOVERY_CODE", RECOVERY).status_code == 401  # single use
    assert audit_count(identity_database, "MFA_RECOVERY_CODE_USED") == 1
    assert audit_count(identity_database, "LOGIN_VERIFIED_ALTERNATIVE") == 1


@pytest.mark.parametrize("method", ["RECOVERY_CODE", "TOTP"])
def test_a_valid_code_with_a_wrong_password_is_distinguishable_only_in_the_audit_trail(
    identity_database, runtime_settings, method
) -> None:
    # Security review C021-SR-07: before C02.1 a valid recovery code with a wrong password left MFA_RECOVERY_CODE_USED
    # then LOGIN_FAILED - a compromise signal (someone holds the code, not the password). The code is no longer spent,
    # so the failure carries a distinct INTERNAL reason; the client sees exactly what a wrong code gets.
    secret = _seed(identity_database, runtime_settings)
    clock = StepClock()
    if method == "RECOVERY_CODE":
        valid, wrong = RECOVERY, "XXXX-XXXX-XXXX-XXXX"
    else:
        valid = code_at(secret, clock.now())
        wrong = f"{(int(valid) + 500_000) % 1_000_000:06d}"
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        wrong_code = _with_code(client, DOCTOR, method, wrong, password=WRONG)
        valid_code = _with_code(client, DOCTOR, method, valid, password=WRONG)
    assert wrong_code.status_code == valid_code.status_code == 401
    assert wrong_code.json() == valid_code.json() and wrong_code.json()["code"] == "UNAUTHENTICATED"
    with identity_database() as db:
        failed = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "LOGIN_FAILED").order_by(AuditEvent.id)).all()
    assert [e.metadata_json["reason_code"] for e in failed] == ["ALT_CODE", "ALT_CODE_FACTOR_ACCEPTED"]
    assert {e.metadata_json["failure_category"] for e in failed} == {"INVALID_CREDENTIALS"}
    assert _unused(identity_database)


@pytest.mark.parametrize(
    ("email", "code", "password"),
    [
        ("nobody.codeorder@example.com", RECOVERY, WRONG),  # unknown account
        (DOCTOR, "XXXX-XXXX-XXXX-XXXX", WRONG),            # known account, wrong code
        (DOCTOR, "XXXX-XXXX-XXXX-XXXX", None),             # known account, wrong code, right password
        (DOCTOR, RECOVERY, WRONG),                         # valid code, wrong password
    ],
    ids=["unknown-account", "wrong-code", "wrong-code-right-password", "valid-code-wrong-password"],
)
def test_every_failed_code_attempt_costs_one_password_verification(
    identity_database, runtime_settings, monkeypatch, email, code, password
) -> None:
    _seed(identity_database, runtime_settings)
    app = identity_app(runtime_settings, clock=StepClock())
    passwords = app.state.identity_service.passwords
    calls: list[str] = []
    for name in ("verify_and_update", "dummy_verify"):
        original = getattr(passwords, name)
        monkeypatch.setattr(passwords, name, lambda *args, _name=name, _original=original: (calls.append(_name), _original(*args))[1])
    with TestClient(app) as client:
        kwargs = {} if password is None else {"password": password}
        response = _with_code(client, email, "RECOVERY_CODE", code, **kwargs)
    assert response.status_code == 401 and response.json()["code"] == "UNAUTHENTICATED"
    assert len(calls) == 1, calls
    assert _unused(identity_database)
