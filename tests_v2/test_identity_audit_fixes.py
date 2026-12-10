"""Regression evidence for the focused Phase 2 Identity audit fixes."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from datetime import timedelta
import hashlib
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import (
    InvalidStateError,
    RateLimitedError,
    SessionRevokedError,
    UnauthenticatedError,
)
from app.v2.identity.models import (
    AuditEvent,
    AuthThrottle,
    Invitation,
    PasswordResetToken,
    Role,
    Session,
    User,
    UserRole,
)
from app.v2.identity.security import PasswordService, digest_secret
from app.v2.identity.security import hash_client_address
from app.v2.identity.service import BootstrapResult, IdentityService
from app.v2.main import create_app
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import (
    grant_portal_link,
    AUDIT_HMAC_KEY,
    NOW,
    PASSWORD,
    THROTTLE_HMAC_KEY,
    create_user,
)


def test_identity_cli_standalone_loads_patient_account_link_metadata() -> None:
    """The operator CLI must resolve Invitation's cross-module foreign key."""

    completed = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import app.v2.identity.cli; "
                "from app.v2.platform.database import Base; "
                "assert {'organizations', 'patient_account_links'} <= "
                "set(Base.metadata.tables)"
            ),
        ],
        cwd=Path(__file__).resolve().parents[1],
        check=False,
        capture_output=True,
        text=True,
    )
    assert completed.returncode == 0, completed.stderr


ORIGIN = {"Origin": "http://testserver"}
NEW_PASSWORD = "Nuova password sicura 2026"


class FailingDelivery:
    available = True

    def __init__(self) -> None:
        self.call_count = 0

    def deliver(self, **_kwargs) -> None:
        self.call_count += 1
        raise RuntimeError("simulated post-commit delivery failure")


class ObservingDelivery(InMemoryIdentityDelivery):
    def __init__(self, factory, model) -> None:
        super().__init__()
        self.factory = factory
        self.model = model
        self.committed_before_delivery = False

    def deliver(self, *, kind, recipient, token, expires_at) -> None:
        with self.factory() as db:
            self.committed_before_delivery = (
                db.scalar(
                    select(func.count())
                    .select_from(self.model)
                    .where(self.model.token_hash == digest_secret(token))
                )
                == 1
            )
        super().deliver(
            kind=kind,
            recipient=recipient,
            token=token,
            expires_at=expires_at,
        )


class FailingAudit(AuditWriter):
    def append(self, *_args, **_kwargs):
        raise RuntimeError("simulated audit persistence failure")


def service(*, delivery=None, audit=None, clock=None) -> IdentityService:
    return IdentityService(
        clock=clock or FrozenClock(NOW),
        delivery=delivery or InMemoryIdentityDelivery(),
        audit_writer=audit,
        audit_ip_hmac_key=AUDIT_HMAC_KEY,
        auth_throttle_hmac_key=THROTTLE_HMAC_KEY,
    )


def fail_next_commit(db) -> None:
    def fail(_session) -> None:
        raise RuntimeError("simulated commit failure")

    event.listen(db, "before_commit", fail, once=True)


@pytest.mark.parametrize(
    "valid_from,valid_until,eligible",
    [
        (NOW + timedelta(seconds=1), None, False),
        (NOW, None, True),
        (None, NOW + timedelta(microseconds=1), True),
        (None, NOW, False),
        (None, NOW - timedelta(microseconds=1), False),
    ],
)
def test_login_uses_half_open_user_role_temporal_policy(
    identity_database, valid_from, valid_until, eligible
) -> None:
    grant_portal_link(identity_database, create_user(  # C04.1 F34: PATIENT needs an ACTIVE portal link
        identity_database,
        valid_from=valid_from,
        valid_until=valid_until,
    ))
    with identity_database() as db:
        if eligible:
            assert service().login(
                db,
                email="mario.rossi@example.com",
                password=PASSWORD,
                requested_context="PATIENT",
                client_host="127.0.0.1",
                request_id=None,
            ).context.active_role.role_code == "PATIENT"
        else:
            with pytest.raises(UnauthenticatedError):
                service().login(
                    db,
                    email="mario.rossi@example.com",
                    password=PASSWORD,
                    requested_context="PATIENT",
                    client_host="127.0.0.1",
                    request_id=None,
                )


def test_expired_active_role_revokes_session_and_audits(identity_database) -> None:
    user_id = create_user(identity_database)
    grant_portal_link(identity_database, user_id)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    identity = service()
    with identity_database() as db:
        login = identity.login(
            db,
            email="mario.rossi@example.com",
            password=PASSWORD,
            requested_context="PATIENT",
            client_host="127.0.0.1",
            request_id="login",
        )
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).valid_until = NOW

    with identity_database() as db, pytest.raises(SessionRevokedError):
        identity.authenticate(db, raw_token=login.raw_session_token, touch=False)

    with identity_database() as db:
        session = db.scalar(
            select(Session).where(
                Session.token_hash == digest_secret(login.raw_session_token)
            )
        )
        event_row = db.scalar(
            select(AuditEvent)
            .where(AuditEvent.event_code == "SESSION_REVOKED")
            .order_by(AuditEvent.id.desc())
        )
        assert session.revoked_at == NOW
        assert event_row.metadata_json["reason_code"] == "ACTIVE_ROLE_NO_LONGER_ELIGIBLE"


def test_expired_active_role_audit_failure_is_fail_closed(identity_database) -> None:
    user_id = create_user(identity_database)
    grant_portal_link(identity_database, user_id)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with identity_database() as db:
        login = service().login(
            db,
            email="mario.rossi@example.com",
            password=PASSWORD,
            requested_context="PATIENT",
            client_host="127.0.0.1",
            request_id=None,
        )
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).valid_until = NOW
    failing = service(
        audit=FailingAudit(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    )
    with identity_database() as db, pytest.raises(RuntimeError):
        failing.authenticate(db, raw_token=login.raw_session_token, touch=False)
    with identity_database() as db:
        persisted = db.scalar(
            select(Session).where(
                Session.token_hash == digest_secret(login.raw_session_token)
            )
        )
        assert persisted.revoked_at is None


def test_login_context_mismatch_is_generic_and_creates_no_session(
    identity_database, runtime_settings
) -> None:
    create_user(identity_database)
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver"})
    with TestClient(
        create_app(
            settings,
            clock=FrozenClock(NOW),
            identity_delivery=InMemoryIdentityDelivery(),
        )
    ) as client:
        mismatch = client.post(
            "/api/v2/auth/login",
            headers=ORIGIN,
            json={
                "email": "mario.rossi@example.com",
                "password": PASSWORD,
                "account_context": "STAFF",
            },
        )
        unknown = client.post(
            "/api/v2/auth/login",
            headers=ORIGIN,
            json={
                "email": "missing@example.com",
                "password": PASSWORD,
                "account_context": "STAFF",
            },
        )
        assert mismatch.status_code == unknown.status_code == 401
        assert mismatch.json() == unknown.json()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Session)) == 0


def test_authenticated_request_returns_401_when_active_role_expires(
    identity_database, runtime_settings
) -> None:
    user_id = create_user(identity_database)
    grant_portal_link(identity_database, user_id)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    settings = runtime_settings.model_copy(update={"trusted_origins": "http://testserver"})
    with TestClient(
        create_app(
            settings,
            clock=FrozenClock(NOW),
            identity_delivery=InMemoryIdentityDelivery(),
        )
    ) as client:
        assert client.post(
            "/api/v2/auth/login",
            headers=ORIGIN,
            json={"email": "mario.rossi@example.com", "password": PASSWORD, "account_context": "PATIENT"},
        ).status_code == 200
        with identity_database.begin() as db:
            db.scalar(select(UserRole).where(UserRole.user_id == user_id)).valid_until = NOW
        response = client.get("/api/v2/auth/session")
        assert response.status_code == 401
        assert response.json()["code"] == "SESSION_REVOKED"


def test_password_recovery_delivery_is_strictly_post_commit(identity_database) -> None:
    create_user(identity_database)
    delivery = ObservingDelivery(identity_database, PasswordResetToken)
    with identity_database() as db:
        assert service(delivery=delivery).request_password_reset(
            db,
            email="mario.rossi@example.com",
            request_id="recovery",
        )
    assert delivery.committed_before_delivery is True


def test_password_recovery_commit_failure_never_calls_delivery(identity_database) -> None:
    create_user(identity_database)
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        fail_next_commit(db)
        with pytest.raises(RuntimeError):
            service(delivery=delivery).request_password_reset(
                db,
                email="mario.rossi@example.com",
                request_id="recovery",
            )
    assert delivery.deliveries == []
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PasswordResetToken)) == 0


def test_password_recovery_delivery_failure_is_reissuable(identity_database) -> None:
    user_id = create_user(identity_database)
    failing = FailingDelivery()
    with identity_database() as db:
        assert service(delivery=failing).request_password_reset(
            db, email="mario.rossi@example.com", request_id="first"
        ) is False
    assert failing.call_count == 1
    successful = InMemoryIdentityDelivery()
    with identity_database() as db:
        assert service(delivery=successful).request_password_reset(
            db, email="mario.rossi@example.com", request_id="second"
        ) is True
    delivered = successful.deliveries[0]
    with identity_database() as db:
        tokens = list(
            db.scalars(
                select(PasswordResetToken)
                .where(PasswordResetToken.user_id == user_id)
                .order_by(PasswordResetToken.id)
            )
        )
        assert [token.status for token in tokens] == ["REVOKED", "ISSUED"]
        assert tokens[-1].token_hash == digest_secret(delivered.token)


def test_sysadmin_bootstrap_delivery_order_failure_and_reissue(identity_database) -> None:
    observing = ObservingDelivery(identity_database, Invitation)
    with identity_database() as db:
        first = service(delivery=observing).bootstrap_sysadmin(
            db, email="admin@example.com"
        )
    assert first.delivered and observing.committed_before_delivery

    with identity_database.begin() as db:
        for invitation in db.scalars(select(Invitation)):
            invitation.status = "REVOKED"
            invitation.revoked_at = NOW

    failing = FailingDelivery()
    with identity_database() as db:
        failed = service(delivery=failing).bootstrap_sysadmin(
            db, email="admin@example.com"
        )
    assert failed.delivered is False and failed.raw_token is None and failed.reissued
    recovered_delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        recovered = service(delivery=recovered_delivery).bootstrap_sysadmin(
            db, email="admin@example.com"
        )
    assert recovered.delivered and recovered.reissued
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 1
        invitations = list(db.scalars(select(Invitation).order_by(Invitation.id)))
        assert [item.status for item in invitations] == [
            "REVOKED",
            "REVOKED",
            "ISSUED",
        ]
        assert invitations[-1].token_hash == digest_secret(recovered.raw_token)


def test_sysadmin_bootstrap_commit_failure_never_calls_delivery(identity_database) -> None:
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        fail_next_commit(db)
        with pytest.raises(RuntimeError):
            service(delivery=delivery).bootstrap_sysadmin(db, email="admin@example.com")
    assert delivery.deliveries == []
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 0


def test_throttle_concurrency_serializes_bucket_updates(identity_database) -> None:
    create_user(identity_database)

    def attempt(_index: int) -> str:
        try:
            with identity_database() as db:
                service().login(
                    db,
                    email="mario.rossi@example.com",
                    password="Password errata abbastanza lunga",
                    requested_context="PATIENT",
                    client_host="127.0.0.1",
                    request_id=None,
                )
        except RateLimitedError:
            return "limited"
        except UnauthenticatedError:
            return "denied"
        return "unexpected"

    with ThreadPoolExecutor(max_workers=5) as executor:
        outcomes = list(executor.map(attempt, range(5)))
    assert outcomes.count("limited") == 1
    assert outcomes.count("denied") == 4
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.attempt_count)) == 5
        assert db.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(AuditEvent.event_code == "LOGIN_FAILED")
        ) == 5


def test_persisted_audit_source_is_keyed_not_plain_sha256(identity_database) -> None:
    with identity_database() as db, pytest.raises(UnauthenticatedError):
        service().login(
            db,
            email="unknown@example.com",
            password="Password errata abbastanza lunga",
            requested_context="PATIENT",
            client_host="198.51.100.42",
            request_id=None,
        )
    with identity_database() as db:
        persisted = db.scalar(
            select(AuditEvent.source_ip_hash).where(
                AuditEvent.event_code == "LOGIN_FAILED"
            )
        )
    assert persisted == hash_client_address(
        "198.51.100.42", "2026-08-27", key=AUDIT_HMAC_KEY
    )
    assert persisted != hashlib.sha256(b"198.51.100.42").digest()


def test_audit_failure_rolls_back_activation(identity_database) -> None:
    user_id = create_user(identity_database, status="INVITED", password=None)
    from app.v2.identity.security import issue_secret

    raw, token_hash = issue_secret()
    with identity_database.begin() as db:
        db.add(
            Invitation(
                user_id=user_id,
                issuer_user_id=None,
                token_hash=token_hash,
                status="ISSUED",
                purpose="ACCOUNT_ACTIVATION",
                source="TEST",
                reason="TEST_FIXTURE",
                created_at=NOW,
                expires_at=NOW + timedelta(hours=24),
            )
        )
    failing = service(
        audit=FailingAudit(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    )
    with identity_database() as db, pytest.raises(RuntimeError):
        failing.activate_invitation(
            db,
            raw_token=raw,
            new_password=NEW_PASSWORD,
            request_id=None,
        )
    with identity_database() as db:
        assert db.get(User, user_id).status == "INVITED"
        assert db.scalar(select(Invitation.status)) == "ISSUED"


def test_audit_failure_rolls_back_password_reset(identity_database) -> None:
    user_id = create_user(identity_database)
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        service(delivery=delivery).request_password_reset(
            db, email="mario.rossi@example.com", request_id=None
        )
    reset_token = delivery.deliveries[0].token
    failing = service(
        audit=FailingAudit(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    )
    with identity_database() as db, pytest.raises(RuntimeError):
        failing.reset_password(
            db,
            raw_token=reset_token,
            new_password=NEW_PASSWORD,
            request_id=None,
        )
    with identity_database() as db:
        user = db.get(User, user_id)
        reset = db.scalar(
            select(PasswordResetToken).where(
                PasswordResetToken.token_hash == digest_secret(reset_token)
            )
        )
        assert PasswordService().verify(PASSWORD, user.password_hash)
        assert user.credential_version == 1
        assert reset.status == "ISSUED"


def test_bootstrap_cli_reports_post_commit_delivery_failure_without_secret(
    monkeypatch, runtime_settings, capsys
) -> None:
    import app.v2.identity.cli as cli_module

    class FakeEngine:
        def dispose(self) -> None:
            return None

    class FakeService:
        def __init__(self, **_kwargs) -> None:
            return None

        def bootstrap_sysadmin(self, _db, *, email: str) -> BootstrapResult:
            assert email == "admin@example.com"
            return BootstrapResult(raw_token=None, delivered=False, reissued=True)

    monkeypatch.setattr(cli_module, "load_settings", lambda: runtime_settings)
    monkeypatch.setattr(cli_module, "create_v2_engine", lambda _settings: FakeEngine())
    monkeypatch.setattr(
        cli_module,
        "create_session_factory",
        lambda _engine: lambda: nullcontext(object()),
    )
    monkeypatch.setattr(cli_module, "IdentityService", FakeService)
    assert cli_module.main(["bootstrap-sysadmin", "--email", "admin@example.com"]) == 3
    captured = capsys.readouterr()
    assert "persisted but delivery failed" in captured.err
    assert "token" not in captured.out.lower()
