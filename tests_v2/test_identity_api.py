"""PostgreSQL-backed Identity API and session security tests."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Role, Session, UserRole
from app.v2.identity.security import digest_secret
from app.v2.main import create_app
from app.v2.platform.config import Settings
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, complete_mfa_for_tests, create_user, grant_portal_link


AUDIT_HMAC_KEY = "11" * 32
THROTTLE_HMAC_KEY = "22" * 32


ORIGIN = {"Origin": "http://testserver"}


def identity_app(runtime_settings: Settings, *, clock=None, delivery=None):
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver"})
    return create_app(
        settings,
        clock=clock or FrozenClock(NOW),
        identity_delivery=delivery or InMemoryIdentityDelivery(),
    )


def login(client: TestClient, email="mario.rossi@example.com", password=PASSWORD, **extra):
    context = extra.pop("account_context", None)
    if context is None:
        lowered = email.lower()
        context = (
            "ADMINISTRATION"
            if "admin" in lowered or "sysadmin" in lowered
            else "PATIENT"
            if "patient" in lowered or email == "mario.rossi@example.com"
            else "STAFF"
        )
    return complete_mfa_for_tests(client, client.post(
        "/api/v2/auth/login",
        headers=ORIGIN,
        json={"email": email, "password": password, "account_context": context, **extra},
    ))


def test_single_role_login_restore_logout_and_audit(
    identity_database, runtime_settings: Settings, caplog
) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        response = login(client)
        assert response.status_code == 200
        data = response.json()["data"]
        assert data["active_role"]["role_code"] == "PATIENT"
        assert data["capabilities"] == sorted(
            [
                "appointment.create",
                "appointment.search",
                "catalog.read",
                "document.read",
                "notification.read",
                "patient.read.own",
                "patient.update.own",
                "privacy.read.own",
                "report.read",
            ]
        )
        cookie = response.headers["set-cookie"]
        raw_cookie = client.cookies.get("salus_session")
        assert "salus_session=" in cookie and "HttpOnly" in cookie
        assert "SameSite=lax" in cookie and "Path=/" in cookie
        assert "Secure" not in cookie and "Domain=" not in cookie
        assert "password_hash" not in response.text and PASSWORD not in response.text
        assert PASSWORD not in caplog.text and raw_cookie not in caplog.text
        with identity_database() as db:
            assert db.scalar(select(Session.token_hash)) == digest_secret(raw_cookie)
        assert client.get("/api/v2/auth/session").status_code == 200
        csrf = data["csrf_token"]
        assert client.post("/api/v2/auth/logout", headers=ORIGIN).status_code == 403
        logged_out = client.post(
            "/api/v2/auth/logout",
            headers={**ORIGIN, "X-CSRF-Token": csrf},
        )
        assert logged_out.status_code == 204
        assert client.get("/api/v2/auth/session").status_code == 401
    with identity_database() as db:
        codes = list(db.scalars(select(AuditEvent.event_code).order_by(AuditEvent.id)))
        assert codes == ["LOGIN_SUCCESS", "LOGOUT"]


@pytest.mark.parametrize(
    "role_code,context",
    [
        ("PATIENT", "PATIENT"),
        ("RECEPTION", "STAFF"),
        ("DOCTOR", "STAFF"),
        ("NURSE", "STAFF"),
        ("HEALTH_MANAGER", "STAFF"),
        ("AUDITOR", "STAFF"),
        ("SYSADMIN", "ADMINISTRATION"),
    ],
)
def test_each_single_role_logs_in_only_through_its_account_context(
    identity_database, runtime_settings: Settings, role_code: str, context: str,
) -> None:
    email = f"{role_code.lower()}@example.com"
    user_id = create_user(identity_database, email=email, roles=(role_code,))
    if role_code == "PATIENT":
        grant_portal_link(identity_database, user_id)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        accepted = login(client, email=email, account_context=context)
        assert accepted.status_code == 200
        assert accepted.json()["data"]["account_context"] == context
        assert "eligible_roles" not in accepted.json()["data"]
        client.cookies.clear()
        wrong = next(item for item in ("PATIENT", "STAFF", "ADMINISTRATION") if item != context)
        denied = login(client, email=email, account_context=wrong)
        assert denied.status_code == 401
        assert denied.json()["code"] == "UNAUTHENTICATED"


@pytest.mark.parametrize("status", ["LOCKED", "SUSPENDED", "DISABLED"])
def test_inactive_and_unknown_accounts_share_generic_login_error(
    identity_database, runtime_settings: Settings, status: str
) -> None:
    create_user(identity_database, status=status)
    with TestClient(identity_app(runtime_settings)) as client:
        inactive = login(client)
        unknown = login(client, email="unknown@example.com")
    assert inactive.status_code == unknown.status_code == 401
    assert inactive.json() == unknown.json()
    assert inactive.json()["code"] == "UNAUTHENTICATED"


def test_unknown_user_rate_limit_is_generic(identity_database, runtime_settings: Settings) -> None:
    with TestClient(identity_app(runtime_settings)) as client:
        responses = [login(client, email="unknown@example.com") for _ in range(5)]
    assert [response.status_code for response in responses] == [401, 401, 401, 401, 429]
    assert responses[-1].json()["code"] == "RATE_LIMITED"


def test_wrong_password_is_generic_and_success_clears_throttle(
    identity_database, runtime_settings: Settings
) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        first_failures = [login(client, password="Password errata abbastanza lunga") for _ in range(4)]
        assert all(response.status_code == 401 for response in first_failures)
        assert login(client).status_code == 200
        client.cookies.clear()
        after_success = [login(client, password="Password errata abbastanza lunga") for _ in range(4)]
        assert all(response.status_code == 401 for response in after_success)


def test_login_rejects_legacy_role_selector(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        first = login(
            client,
            user_role_public_id="00000000-0000-4000-8000-000000000001",
        )
        assert first.status_code == 422
        with identity_database() as db:
            assert db.scalar(select(func.count()).select_from(Session)) == 0


def test_zero_unassigned_and_inactive_role_are_rejected(
    identity_database, runtime_settings: Settings
) -> None:
    user_id = create_user(identity_database, roles=("PATIENT",))
    with identity_database.begin() as db:
        link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        link.active = False
    with TestClient(identity_app(runtime_settings)) as client:
        assert login(client).status_code == 401


def test_role_switch_endpoint_is_removed(identity_database, runtime_settings: Settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        current = login(client).json()["data"]
        removed = client.post(
            "/api/v2/auth/context",
            headers={**ORIGIN, "X-CSRF-Token": current["csrf_token"]},
            json={"user_role_public_id": current["active_role"]["user_role_public_id"]},
        )
        assert removed.status_code == 404


def test_idle_and_absolute_expiry_use_injected_clock(identity_database, runtime_settings: Settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    clock = FrozenClock(NOW)
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        login(client)
        raw = client.cookies.get("salus_session")
    for field in ("idle_expires_at", "absolute_expires_at"):
        with identity_database.begin() as db:
            db.execute(update(Session).values(revoked_at=None, **{field: NOW - timedelta(seconds=1)}))
        with TestClient(identity_app(runtime_settings, clock=clock)) as client:
            client.cookies.set("salus_session", raw)
            assert client.get("/api/v2/auth/session").json()["code"] in {"SESSION_EXPIRED", "SESSION_REVOKED"}


@pytest.mark.parametrize(
    "headers,status",
    [
        ({}, 403),
        ({"Origin": "https://evil.example"}, 403),
        ({"Referer": "https://evil.example/login"}, 403),
        ({"Origin": "http://testserver", "Sec-Fetch-Site": "cross-site"}, 403),
        ({"Origin": "http://testserver", "Content-Type": "text/plain"}, 403),
    ],
)
def test_preauth_request_protection(identity_database, runtime_settings: Settings, headers, status) -> None:
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(
            "/api/v2/auth/login",
            headers=headers,
            content='{"email":"x@example.test","password":"long enough password","account_context":"PATIENT"}',
        )
    assert response.status_code == status
    assert response.json()["code"] == "INVALID_ORIGIN"


@pytest.mark.parametrize(
    "environment,name,secure",
    [
        ("development", "salus_session", False),
        ("test", "salus_session", False),
        ("demo", "__Host-salus_session", True),
        ("production_like", "__Host-salus_session", True),
    ],
)
def test_cookie_matrix_is_deterministic(environment, name, secure) -> None:
    from app.v2.identity.api import _set_session_cookie
    from fastapi import Response

    settings = Settings(
        _env_file=None, APP_ENV=environment,
        DATABASE_URL="postgresql+psycopg://x:y@localhost/salus_dev",
        AUDIT_IP_HMAC_KEY=AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=THROTTLE_HMAC_KEY,
        MFA_ENCRYPTION_KEY="33" * 32,  # C02: required for production_like
    )
    response = Response()
    _set_session_cookie(response, settings, "opaque")
    value = response.headers["set-cookie"]
    assert value.startswith(f"{name}=opaque;")
    assert "HttpOnly" in value and "SameSite=lax" in value and "Path=/" in value
    assert ("Secure" in value) is secure
    assert "Domain=" not in value and "Max-Age" not in value and "expires=" not in value.lower()


def test_recovery_and_reset_http_flow_has_non_enumerating_response(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    delivery = InMemoryIdentityDelivery()
    with TestClient(identity_app(runtime_settings, delivery=delivery)) as client:
        known = client.post(
            "/api/v2/auth/password-recovery", headers=ORIGIN,
            json={"email": "mario.rossi@example.com"},
        )
        unknown = client.post(
            "/api/v2/auth/password-recovery", headers=ORIGIN,
            json={"email": "missing@example.com"},
        )
        assert known.status_code == unknown.status_code == 202
        assert known.json() == unknown.json() == {"data": {"status": "ACCEPTED"}}
        raw = delivery.deliveries[0].token
        reset = client.post(
            "/api/v2/auth/password-reset", headers=ORIGIN,
            json={"token": raw, "new_password": "Nuova password sicura 2026"},
        )
        assert reset.status_code == 204
        assert raw not in reset.text


def test_same_origin_referer_fallback_is_accepted(identity_database, runtime_settings: Settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(
            "/api/v2/auth/login",
            headers={"Referer": "http://testserver/login"},
            json={
                "email": "mario.rossi@example.com",
                "password": PASSWORD,
                "account_context": "PATIENT",
            },
        )
    assert response.status_code == 200


def test_invalid_csrf_is_denied_and_explicit_revocation_is_detected(
    identity_database, runtime_settings: Settings
) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(identity_app(runtime_settings)) as client:
        data = login(client).json()["data"]
        denied = client.post(
            "/api/v2/auth/logout",
            headers={**ORIGIN, "X-CSRF-Token": "wrong-token"},
        )
        assert denied.status_code == 403 and denied.json()["code"] == "INVALID_CSRF"
        with identity_database.begin() as db:
            db.execute(update(Session).values(revoked_at=NOW))
        revoked = client.get("/api/v2/auth/session")
        assert revoked.status_code == 401 and revoked.json()["code"] == "SESSION_REVOKED"
