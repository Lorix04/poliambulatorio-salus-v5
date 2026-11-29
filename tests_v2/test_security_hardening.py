"""Phase 18 password, proxy-trust and response-header security controls."""

from __future__ import annotations

import asyncio
import ipaddress
from datetime import timedelta
from pathlib import Path

import pytest
import httpx
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent, AuthThrottle, Invitation, PasswordResetToken, User
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import RateLimitedError, UnauthenticatedError
from app.v2.identity.security import PasswordPolicyError, PasswordService, digest_secret, issue_secret, validate_password
from app.v2.identity.service import IdentityService
from app.v2.main import create_app
from app.v2.platform.config import AppEnvironment, ConfigurationError, Settings
from app.v2.security.http import canonical_client_address
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD, THROTTLE_HMAC_KEY, create_user
from tests_v2.test_identity_api import ORIGIN, identity_app, login


@pytest.mark.parametrize(
    "password",
    ["passwordpassword", "PasswordPassword", "AMMINISTRATORE"],
)
def test_common_passwords_are_blocked_case_insensitively(password: str) -> None:
    with pytest.raises(PasswordPolicyError):
        validate_password(password)


@pytest.mark.parametrize(
    "password",
    [
        "Una password lunga e privata 2026",
        "Caffè con simboli 🔐 2026",
        " passwordpassword ",
        "ｐａｓｓｗｏｒｄｐａｓｓｗｏｒｄ",
    ],
)
def test_password_policy_preserves_exact_unicode_and_whitespace(password: str) -> None:
    assert validate_password(password) == password


def _identity(delivery=None) -> IdentityService:
    return IdentityService(
        clock=FrozenClock(NOW),
        delivery=delivery or InMemoryIdentityDelivery(),
        audit_ip_hmac_key=AUDIT_HMAC_KEY,
        auth_throttle_hmac_key=THROTTLE_HMAC_KEY,
    )


def test_common_password_is_rejected_without_consuming_activation_invitation(
    identity_database,
) -> None:
    user_id = create_user(identity_database, password=None, status="INVITED")
    raw, token_hash = issue_secret()
    with identity_database.begin() as db:
        db.add(Invitation(
            user_id=user_id, token_hash=token_hash, status="ISSUED",
            purpose="ACCOUNT_ACTIVATION", source="TEST", reason="TEST",
            created_at=NOW, expires_at=NOW + timedelta(hours=1),
        ))
    with identity_database() as db, pytest.raises(PasswordPolicyError):
        _identity().activate_invitation(
            db, raw_token=raw, new_password="passwordpassword", request_id="activation"
        )
    with identity_database() as db:
        assert db.get(User, user_id).status == "INVITED"
        assert db.scalar(select(Invitation.status)) == "ISSUED"


def test_common_password_is_rejected_without_consuming_reset_token(
    identity_database,
) -> None:
    user_id = create_user(identity_database, password=PASSWORD)
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        assert _identity(delivery).request_password_reset(
            db, email="mario.rossi@example.com", request_id="reset"
        )
    raw = delivery.deliveries[0].token
    with identity_database() as db, pytest.raises(PasswordPolicyError):
        _identity().reset_password(
            db, raw_token=raw, new_password="passwordpassword", request_id="reset"
        )
    with identity_database() as db:
        user = db.get(User, user_id)
        token = db.scalar(select(PasswordResetToken).where(PasswordResetToken.token_hash == digest_secret(raw)))
        assert PasswordService().verify(PASSWORD, user.password_hash)
        assert token.status == "ISSUED"


def _failed_login(identity_database, identity: IdentityService, host: str) -> type[Exception]:
    try:
        with identity_database() as db:
            identity.login(
                db, email="mario.rossi@example.com",
                password="Password errata abbastanza lunga",
                requested_context="PATIENT", client_host=host, request_id=None,
            )
    except (UnauthenticatedError, RateLimitedError) as exc:
        return type(exc)
    raise AssertionError("invalid credentials unexpectedly succeeded")


def test_throttle_window_boundary_and_distinct_clients(identity_database) -> None:
    create_user(identity_database)
    before = _identity()
    assert [_failed_login(identity_database, before, "198.51.100.1") for _ in range(5)] == [
        UnauthenticatedError, UnauthenticatedError, UnauthenticatedError,
        UnauthenticatedError, RateLimitedError,
    ]
    after = IdentityService(
        clock=FrozenClock(NOW + timedelta(minutes=15)),
        delivery=InMemoryIdentityDelivery(), audit_ip_hmac_key=AUDIT_HMAC_KEY,
        auth_throttle_hmac_key=THROTTLE_HMAC_KEY,
    )
    assert _failed_login(identity_database, after, "198.51.100.1") is UnauthenticatedError
    assert all(
        _failed_login(identity_database, before, "198.51.100.2") is UnauthenticatedError
        for _ in range(4)
    )


def test_client_address_uses_peer_without_explicit_trust() -> None:
    assert canonical_client_address("198.51.100.4", "203.0.113.8", ()) == "198.51.100.4"
    assert canonical_client_address("198.51.100.4", "", ()) == "198.51.100.4"


def test_client_address_resolves_trusted_proxy_chain_from_the_right() -> None:
    networks = (ipaddress.ip_network("10.0.0.0/8"),)
    assert canonical_client_address("10.0.0.2", "203.0.113.7", networks) == "203.0.113.7"
    assert canonical_client_address(
        "10.0.0.2", "198.51.100.9, 10.0.0.3", networks
    ) == "198.51.100.9"
    assert canonical_client_address(
        "10.0.0.2", "192.168.1.8, 10.0.0.3", networks
    ) == "192.168.1.8"


@pytest.mark.parametrize("forwarded", ["bad address", "203.0.113.7,", "[]"])
def test_malformed_forwarded_chain_fails_closed_to_peer(forwarded: str) -> None:
    networks = (ipaddress.ip_network("10.0.0.0/8"),)
    assert canonical_client_address("10.0.0.2", forwarded, networks) == "10.0.0.2"


def test_trusted_proxy_configuration_is_explicit_and_validated(runtime_settings: Settings) -> None:
    assert runtime_settings.trusted_proxy_networks() == ()
    invalid = runtime_settings.model_copy(update={"trusted_proxies": "*"})
    with pytest.raises(ConfigurationError):
        invalid.trusted_proxy_networks()


def test_invalid_proxy_configuration_fails_before_engine_creation(
    runtime_settings: Settings, monkeypatch
) -> None:
    reached = False

    def engine_sentinel(_settings):
        nonlocal reached
        reached = True
        raise AssertionError("engine factory must not be reached")

    monkeypatch.setattr("app.v2.main.create_v2_engine", engine_sentinel)
    invalid = runtime_settings.model_copy(update={"trusted_proxies": "not-a-cidr"})
    with pytest.raises(ConfigurationError):
        create_app(invalid)
    assert reached is False


@pytest.mark.parametrize("environment,hsts", [("development", False), ("test", False), ("demo", False), ("production_like", True)])
def test_api_security_headers_follow_environment_policy(
    runtime_settings: Settings, environment: str, hsts: bool
) -> None:
    settings = runtime_settings.model_copy(update={"app_env": AppEnvironment(environment)})
    with TestClient(create_app(settings, identity_delivery=InMemoryIdentityDelivery())) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["x-frame-options"] == "DENY"
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"
    assert ("strict-transport-security" in response.headers) is hsts


def test_untrusted_forwarded_header_cannot_bypass_throttle_or_audit_source(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        responses = [
            client.post(
                "/api/v2/auth/login",
                headers={**ORIGIN, "X-Forwarded-For": f"203.0.113.{index}"},
                json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga", "account_context": "PATIENT"},
            )
            for index in range(1, 6)
        ]
    assert [response.status_code for response in responses] == [401, 401, 401, 401, 429]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuthThrottle)) == 1
        source_hashes = set(
            db.scalars(select(AuditEvent.source_ip_hash).where(AuditEvent.event_code == "LOGIN_FAILED"))
        )
        assert len(source_hashes) == 1


def test_trusted_forwarded_address_drives_throttle_and_audit_consistently(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(
        update={"trusted_origins": "http://testserver", "trusted_proxies": "127.0.0.1/32"}
    )
    async def attempt() -> None:
        application = create_app(settings)
        transport = httpx.ASGITransport(
            app=application, client=("127.0.0.1", 50000)
        )
        try:
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                for _ in range(2):
                    response = await client.post(
                        "/api/v2/auth/login",
                        headers={**ORIGIN, "X-Forwarded-For": "198.51.100.22"},
                        json={"email": "mario.rossi@example.com", "password": "Password errata abbastanza lunga", "account_context": "PATIENT"},
                    )
                    assert response.status_code == 401
        finally:
            application.state.engine.dispose()

    asyncio.run(attempt())
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuthThrottle)) == 1
        audit_hash = db.scalar(
            select(AuditEvent.source_ip_hash)
            .where(AuditEvent.event_code == "LOGIN_FAILED")
            .limit(1)
        )
        assert audit_hash is not None


def test_deployment_proxy_and_frontend_header_configuration_is_fail_closed() -> None:
    root = Path(__file__).resolve().parents[1]
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    compose = (root / "compose.v2.yml").read_text(encoding="utf-8")
    nginx = (root / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    assert "--no-proxy-headers" in dockerfile
    assert "--proxy-headers" not in dockerfile
    assert "SALUS_TRUSTED_PROXIES:?" in compose
    assert nginx.count("add_header Content-Security-Policy") == 2
    assert "unsafe-inline" not in nginx and "unsafe-eval" not in nginx
    # Lotto 3 F-B (ADR-039): the edge overwrites the client-supplied chain instead of appending to it.
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in nginx
    assert "$proxy_add_x_forwarded_for" not in nginx
    assert 'https "max-age=31536000; includeSubDomains"' in nginx
