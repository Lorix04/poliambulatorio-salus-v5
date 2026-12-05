"""C02.1 / C02-EXT-01 — the administrative MFA reset needs a recent strong authentication OF THE ADMINISTRATOR.

External review: POST /api/v2/admin/users/{id}/mfa/reset did not check how old the administrator's own authentication
was; the dialog's reminder to verify the assisted person's identity is not a re-confirmation of the administrator.
"""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.authorization.api import _require_target_scope
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import AuditEvent, MfaFactor, User, UserRole
from app.v2.organization.models import Organization
from tests_v2.identity_support import NOW, create_user
from tests_v2.mfa_support import StepClock, audit_count, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import identity_app, login as complete_login

SYSADMIN = "sysadmin.reset@example.com"
OTHER_SYSADMIN = "sysadmin.colleague@example.com"
DOCTOR = "doctor.reset@example.com"
MFA = "/api/v2/auth/mfa"
RESET_BODY = {"reason_code": "DEVICE_LOST", "identity_verified": True}


def _public_id(identity_database, email: str) -> str:
    with identity_database() as db:
        return str(db.scalar(select(User.public_id).where(User.email == email)))


def _active_factor_count(identity_database, email: str) -> int:
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        return len(db.scalars(select(MfaFactor.id).where(MfaFactor.user_id == user_id, MfaFactor.status == "ACTIVE")).all())


def _doctor_session(client, secret, clock) -> None:
    pending = raw_login(client, DOCTOR).json()["data"]
    done = client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                       json={"method": "TOTP", "code": code_at(secret, clock.now())})
    assert done.status_code == 200, done.text


@pytest.fixture
def accounts(identity_database, runtime_settings):
    create_user(identity_database, email=SYSADMIN, roles=("SYSADMIN",))
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    return secret


def test_stale_administrator_session_cannot_reset_another_accounts_factors(identity_database, runtime_settings, accounts) -> None:
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    doctor_id = _public_id(identity_database, DOCTOR)
    with TestClient(app) as doctor, TestClient(app) as admin:
        _doctor_session(doctor, accounts, clock)
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        clock.advance(minutes=6)
        assert admin.get("/api/v2/auth/session").status_code == 200  # the session stays alive (idle refreshed)
        clock.advance(minutes=5)  # 11 minutes after the administrator's strong authentication
        assert admin.get("/api/v2/auth/session").status_code == 200
        stale = admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf), json=RESET_BODY)
        assert (stale.status_code, stale.json()["code"]) == (403, "REAUTHENTICATION_REQUIRED"), stale.text
        assert doctor.get("/api/v2/auth/session").status_code == 200  # nothing was revoked
    assert _active_factor_count(identity_database, DOCTOR) == 1
    assert audit_count(identity_database, "MFA_FACTORS_RESET") == 0


def test_step_up_is_checked_before_the_target_is_looked_up(identity_database, runtime_settings, accounts) -> None:
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as admin:
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        own_id = _public_id(identity_database, SYSADMIN)
        clock.advance(minutes=11)
        unknown = admin.post(f"/api/v2/admin/users/{uuid4()}/mfa/reset", headers=mutation_headers(csrf), json=RESET_BODY)
        own = admin.post(f"/api/v2/admin/users/{own_id}/mfa/reset", headers=mutation_headers(csrf), json=RESET_BODY)
    # a stale session learns nothing about the target (no 404 / self-reset distinction)
    assert [(r.status_code, r.json()["code"]) for r in (unknown, own)] == [(403, "REAUTHENTICATION_REQUIRED")] * 2


def test_refused_resets_are_audited_as_access_denied_without_an_existence_oracle(identity_database, runtime_settings, accounts) -> None:
    # Security review C021-SR-05 / audit-policy.md: a refused privileged action is ACCESS_DENIED. The refusal rolls the
    # request's transaction back, so the record is written in its own transaction; only the requested identifier is
    # stored, and an unknown target gives the same record as one outside the administrator's scope.
    clock = StepClock()
    unknown_id = str(uuid4())
    doctor_id = _public_id(identity_database, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=clock)) as admin:
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        own_id = _public_id(identity_database, SYSADMIN)
        refused = [admin.post(f"/api/v2/admin/users/{target}/mfa/reset", headers=mutation_headers(csrf), json=RESET_BODY)
                   for target in (own_id, unknown_id)]
        clock.advance(minutes=11)
        refused.append(admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf),
                                  json=RESET_BODY))
    assert [(r.status_code, r.json()["code"]) for r in refused] == [
        (403, "FORBIDDEN"), (404, "RESOURCE_NOT_FOUND"), (403, "REAUTHENTICATION_REQUIRED")]
    with identity_database() as db:
        denied = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED").order_by(AuditEvent.id)).all()
    permission = {"permission_code": "identity.user.manage"}
    assert [(e.outcome, e.active_role_code, e.target_type, str(e.target_public_id), e.metadata_json) for e in denied] == [
        ("DENIED", "SYSADMIN", "User", own_id, {**permission, "reason_code": "SELF_RESET"}),
        ("DENIED", "SYSADMIN", "User", unknown_id, {**permission, "reason_code": "OUT_OF_SCOPE"}),
        ("DENIED", "SYSADMIN", "User", doctor_id, {**permission, "reason_code": "REAUTHENTICATION_REQUIRED"}),
    ]
    assert all(e.actor_session_id is not None for e in denied)
    assert audit_count(identity_database, "MFA_FACTORS_RESET") == 0
    assert _active_factor_count(identity_database, DOCTOR) == 1


def test_recent_administrator_resets_and_a_new_sign_in_restores_the_right(identity_database, runtime_settings, accounts) -> None:
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    doctor_id = _public_id(identity_database, DOCTOR)
    with TestClient(app) as admin:
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        clock.advance(minutes=11)
        assert admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf),
                          json=RESET_BODY).status_code == 403
    with TestClient(app) as admin:  # signing in again is the re-confirmation (ADR-042 D8)
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        clock.advance(minutes=9)
        done = admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf), json=RESET_BODY)
        assert done.status_code == 204, done.text
    assert _active_factor_count(identity_database, DOCTOR) == 0
    assert audit_count(identity_database, "MFA_FACTORS_RESET") == 1


def test_reset_requires_the_administrators_attestation_of_the_identity_check(identity_database, runtime_settings, accounts) -> None:
    # The server cannot verify an out-of-band identity check; it requires the administrator to attest it explicitly, so
    # that every MFA_FACTORS_RESET event exists only after that attestation (accountability, ADR-042 D9).
    doctor_id = _public_id(identity_database, DOCTOR)
    with TestClient(identity_app(runtime_settings, clock=StepClock())) as admin:
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        refused = [admin.post(f"/api/v2/admin/users/{doctor_id}/mfa/reset", headers=mutation_headers(csrf), json=body)
                   for body in ({"reason_code": "DEVICE_LOST"},
                                {"reason_code": "DEVICE_LOST", "identity_verified": False},
                                {"reason_code": "DEVICE_LOST", "identity_verified": "yes"},
                                {"reason_code": "DEVICE_LOST", "identity_verified": 1},
                                {"identity_verified": True})]
    assert [r.status_code for r in refused] == [422] * 5
    assert _active_factor_count(identity_database, DOCTOR) == 1
    assert audit_count(identity_database, "MFA_FACTORS_RESET") == 0


def test_reset_of_another_sysadmin_is_allowed_and_audited_with_the_target_role(identity_database, runtime_settings, accounts) -> None:
    # Policy analysis (C02.1): SYSADMIN is the only holder of identity.user.manage and is global, so one SYSADMIN can
    # reset another. Not banned (no break-glass procedure is invented); the target role is recorded so privileged
    # resets are distinguishable in the audit trail. Residual risk documented in ADR-042 / identity-policy.
    create_user(identity_database, email=OTHER_SYSADMIN, roles=("SYSADMIN",))
    colleague_secret = seed_active_totp(identity_database, runtime_settings, OTHER_SYSADMIN)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as colleague, TestClient(app) as admin:
        pending = raw_login(colleague, OTHER_SYSADMIN).json()["data"]
        assert colleague.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                              json={"method": "TOTP", "code": code_at(colleague_secret, clock.now())}).status_code == 200
        csrf = complete_login(admin, SYSADMIN).json()["data"]["csrf_token"]
        for email in (OTHER_SYSADMIN, DOCTOR):
            done = admin.post(f"/api/v2/admin/users/{_public_id(identity_database, email)}/mfa/reset",
                              headers=mutation_headers(csrf), json=RESET_BODY)
            assert done.status_code == 204, done.text
        assert colleague.get("/api/v2/auth/session").status_code == 401
    with TestClient(app) as colleague:
        assert raw_login(colleague, OTHER_SYSADMIN).json()["data"]["mfa_state"] == "ENROLLMENT"
    with identity_database() as db:
        events = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "MFA_FACTORS_RESET")
                            .order_by(AuditEvent.id)).all()
    assert [(e.metadata_json["role_code"], e.metadata_json["reason_code"], e.metadata_json["session_count"])
            for e in events] == [("SYSADMIN", "DEVICE_LOST", 1), ("DOCTOR", "DEVICE_LOST", 0)]


def test_target_scope_keeps_a_scoped_principal_inside_its_assignment(identity_database) -> None:
    # Function-level: SYSADMIN assignments are global by the single-role model (migration 0015), so no scoped identity
    # administrator exists today; the reset still calls this guard (defence in depth) and it must hold if one ever does.
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    with identity_database.begin() as db:
        organizations = [Organization(code=code, name=code, status="ACTIVE", created_at=NOW, updated_at=NOW)
                         for code in ("C021-SCOPE-A", "C021-SCOPE-B")]
        db.add_all(organizations)
        db.flush()
        own, other = (org.id for org in organizations)
        user_id = db.scalar(select(User.id).where(User.email == DOCTOR))
        db.scalar(select(UserRole).where(UserRole.user_id == user_id, UserRole.is_current.is_(True))).organization_id = own
    with identity_database() as db:
        _require_target_scope(db, SimpleNamespace(organization_id=None, location_id=None), user_id)  # global: allowed
        _require_target_scope(db, SimpleNamespace(organization_id=own, location_id=None), user_id)
        with pytest.raises(ResourceNotFoundError):
            _require_target_scope(db, SimpleNamespace(organization_id=other, location_id=None), user_id)
        with pytest.raises(ResourceNotFoundError):
            _require_target_scope(db, SimpleNamespace(organization_id=own, location_id=-1), user_id)
