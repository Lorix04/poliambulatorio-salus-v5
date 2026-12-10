"""C02 T8 — password recovery hardening (Lotto 3 backlog L3-BL-18, ADR-042 D5/D7) and status-change revocation (F8)."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, MfaFactor, User
from tests_v2.identity_support import create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, audit_count, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import ORIGIN, identity_app, login as complete_login

ROOT = Path(__file__).resolve().parents[1]
NEW_PASSWORD = "Nuova password sicura 2026"


def _recover(client, email):
    response = client.post("/api/v2/auth/password-recovery", headers=ORIGIN, json={"email": email})
    assert response.status_code == 202 and response.json() == {"data": {"status": "ACCEPTED"}}


def _reset(client, token):
    return client.post("/api/v2/auth/password-reset", headers=ORIGIN, json={"token": token, "new_password": NEW_PASSWORD})


def _public_id(identity_database, email) -> str:
    with identity_database() as db:
        return str(db.scalar(select(User.public_id).where(User.email == email)))


def test_recovery_issues_a_token_only_for_active_accounts(identity_database, runtime_settings) -> None:
    for status in ("ACTIVE", "LOCKED", "SUSPENDED", "DISABLED"):
        create_user(identity_database, email=f"{status.lower()}.recovery@example.com", status=status)
    delivery = InMemoryIdentityDelivery()
    with TestClient(identity_app(runtime_settings, delivery=delivery)) as client:
        for status in ("ACTIVE", "LOCKED", "SUSPENDED", "DISABLED"):
            _recover(client, f"{status.lower()}.recovery@example.com")
    assert [d.recipient for d in delivery.deliveries] == ["active.recovery@example.com"]


def test_reset_is_refused_once_the_account_is_no_longer_active(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="mario.rossi@example.com")
    delivery = InMemoryIdentityDelivery()
    with TestClient(identity_app(runtime_settings, delivery=delivery)) as client:
        _recover(client, "mario.rossi@example.com")
        with identity_database.begin() as db:  # any path that leaves ACTIVE, not only the administrative API
            db.execute(update(User).where(User.email == "mario.rossi@example.com").values(status="SUSPENDED"))
        refused = _reset(client, delivery.deliveries[0].token)
    assert refused.status_code == 400 and refused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"


def test_status_change_revokes_reset_tokens_and_audits_the_session_revocation(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="sysadmin.recovery@example.com", roles=("SYSADMIN",))
    grant_portal_link(identity_database, create_user(identity_database, email="mario.rossi@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    target = _public_id(identity_database, "mario.rossi@example.com")
    delivery = InMemoryIdentityDelivery()
    app = identity_app(runtime_settings, delivery=delivery)
    with TestClient(app) as patient, TestClient(app) as admin:
        raw_login(patient, "mario.rossi@example.com")
        _recover(patient, "mario.rossi@example.com")
        csrf = complete_login(admin, "sysadmin.recovery@example.com").json()["data"]["csrf_token"]
        etag = admin.get(f"/api/v2/admin/users/{target}").headers["ETag"]
        changed = admin.patch(f"/api/v2/admin/users/{target}/status", headers={**mutation_headers(csrf), "If-Match": etag},
                              json={"status": "SUSPENDED", "reason_code": "SECURITY_REVIEW"})
        assert changed.status_code == 200, changed.text
        etag = changed.headers["ETag"]
        assert admin.patch(f"/api/v2/admin/users/{target}/status", headers={**mutation_headers(csrf), "If-Match": etag},
                           json={"status": "ACTIVE", "reason_code": "SECURITY_REVIEW"}).status_code == 200
        refused = _reset(patient, delivery.deliveries[0].token)  # a token issued before the suspension stays dead
        assert refused.status_code == 400
    with identity_database() as db:
        revoked = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "SESSION_REVOKED")).all()
    assert [(e.metadata_json or {}).get("reason_code") for e in revoked] == ["STATUS_CHANGE"]
    assert (revoked[0].metadata_json or {}).get("session_count") == 1


def test_recovery_is_throttled_per_account_and_client_with_an_unchanged_response(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="mario.rossi@example.com")
    create_user(identity_database, email="anna.bianchi@example.com")
    delivery = InMemoryIdentityDelivery()
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock, delivery=delivery)) as client:
        for _ in range(5):
            _recover(client, "mario.rossi@example.com")
        _recover(client, "anna.bianchi@example.com")  # another account from the same client is not affected
        assert [d.recipient for d in delivery.deliveries] == ["mario.rossi@example.com"] * 3 + ["anna.bianchi@example.com"]
        clock.advance(minutes=15, seconds=1)
        _recover(client, "mario.rossi@example.com")
    assert len(delivery.deliveries) == 5
    assert audit_count(identity_database, "AUTH_THROTTLE_ACTIVATED") == 1


def test_password_reset_does_not_bypass_the_second_factor(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="doctor.recovery@example.com", roles=("DOCTOR",))
    seed_active_totp(identity_database, runtime_settings, "doctor.recovery@example.com")
    delivery = InMemoryIdentityDelivery()
    with TestClient(identity_app(runtime_settings, delivery=delivery)) as client:
        _recover(client, "doctor.recovery@example.com")
        assert _reset(client, delivery.deliveries[0].token).status_code == 204
        after = raw_login(client, "doctor.recovery@example.com", password=NEW_PASSWORD).json()["data"]
        assert after["mfa_state"] == "CHALLENGE" and after["capabilities"] == []
        assert client.get("/api/v2/encounters?page=1&page_size=1").json()["code"] == "MFA_REQUIRED"
    with identity_database() as db:
        assert db.scalar(select(MfaFactor.status)) == "ACTIVE"


def test_edge_limit_covers_every_pre_authentication_credential_endpoint() -> None:
    # C02.1 (C02-EXT-03): each endpoint belongs to a family; the family bucket and the aggregate bucket are both keyed on
    # the client address and both enforced in `location /api/` (zone structure pinned in test_l3_proxy_trust).
    from tests_v2.test_l3_proxy_trust import AGGREGATE_ZONE, FAMILY_ZONES, _api_location, _limits, _map, _nginx, _zones

    nginx = _nginx()
    zones, limits = _zones(nginx), dict(_limits(_api_location()))
    families = _map(nginx, "$request_method$uri", "$salus_preauth_family")
    aggregate = _map(nginx, "$salus_preauth_family", zones[AGGREGATE_ZONE][0])
    assert AGGREGATE_ZONE in limits
    for path in ("/api/v2/auth/login", "/api/v2/auth/login/verified", "/api/v2/auth/login/verified/options",
                 "/api/v2/auth/password-recovery", "/api/v2/auth/password-reset", "/api/v2/auth/invitations/activate"):
        family = families[f"POST{path}"]
        zone = FAMILY_ZONES[family]
        assert _map(nginx, "$salus_preauth_family", zones[zone][0])[family] == "$binary_remote_addr", path
        assert zone in limits, path
        assert aggregate.get(family, aggregate["default"]) == "$binary_remote_addr", path
