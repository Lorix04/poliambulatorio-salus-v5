"""Invitation, recovery and synchronous-audit transaction tests."""

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import InMemoryIdentityDelivery, UnavailableIdentityDelivery
from app.v2.identity.errors import InvalidStateError, InvalidTokenError
from app.v2.identity.models import Invitation, PasswordResetToken, Session, User
from app.v2.identity.security import PasswordService, digest_secret, issue_secret
from app.v2.identity.service import IdentityService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import (
    grant_portal_link,
    AUDIT_HMAC_KEY,
    NOW,
    PASSWORD,
    THROTTLE_HMAC_KEY,
    create_user,
)


NEW_PASSWORD = "Nuova password sicura 2026"


def service(delivery=None, audit=None):
    return IdentityService(
        clock=FrozenClock(NOW),
        delivery=delivery or InMemoryIdentityDelivery(),
        audit_writer=audit,
        audit_ip_hmac_key=AUDIT_HMAC_KEY,
        auth_throttle_hmac_key=THROTTLE_HMAC_KEY,
    )


def create_invitation(factory, user_id: int, *, expired=False) -> str:
    raw, token_hash = issue_secret()
    with factory.begin() as db:
        db.add(Invitation(
            user_id=user_id,
            issuer_user_id=None,
            token_hash=token_hash,
            status="ISSUED",
            purpose="ACCOUNT_ACTIVATION",
            source="TEST",
            reason="TEST_FIXTURE",
            created_at=NOW,
            expires_at=NOW - timedelta(seconds=1) if expired else NOW + timedelta(hours=24),
        ))
    return raw


def test_invitation_activation_is_single_use(identity_database) -> None:
    user_id = create_user(identity_database, password=None, status="INVITED")
    raw = create_invitation(identity_database, user_id)
    with identity_database() as db:
        service().activate_invitation(db, raw_token=raw, new_password=NEW_PASSWORD, request_id="r1")
    with identity_database() as db, pytest.raises(InvalidTokenError):
        service().activate_invitation(db, raw_token=raw, new_password=NEW_PASSWORD, request_id="r2")
    with identity_database() as db:
        user = db.get(User, user_id)
        invitation = db.scalar(select(Invitation).where(Invitation.token_hash == digest_secret(raw)))
        assert user.status == "ACTIVE" and PasswordService().verify(NEW_PASSWORD, user.password_hash)
        assert invitation.status == "USED"
        assert raw.encode() not in invitation.token_hash


def test_expired_invitation_does_not_mutate_user(identity_database) -> None:
    user_id = create_user(identity_database, password=None, status="INVITED")
    raw = create_invitation(identity_database, user_id, expired=True)
    with identity_database() as db, pytest.raises(InvalidTokenError):
        service().activate_invitation(db, raw_token=raw, new_password=NEW_PASSWORD, request_id=None)
    with identity_database() as db:
        assert db.get(User, user_id).status == "INVITED"


def test_concurrent_invitation_redemption_has_exactly_one_success(identity_database) -> None:
    user_id = create_user(identity_database, password=None, status="INVITED")
    raw = create_invitation(identity_database, user_id)

    def redeem(_index):
        try:
            with identity_database() as db:
                service().activate_invitation(db, raw_token=raw, new_password=NEW_PASSWORD, request_id=None)
            return "success"
        except InvalidTokenError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(redeem, range(2)))
    assert sorted(results) == ["rejected", "success"]


def test_password_recovery_is_non_enumerating_and_hashes_token(identity_database) -> None:
    user_id = create_user(identity_database)
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        service(delivery).request_password_reset(db, email="mario.rossi@example.com", request_id="r")
    with identity_database() as db:
        service(delivery).request_password_reset(db, email="missing@example.com", request_id="r")
        reset = db.scalar(select(PasswordResetToken).where(PasswordResetToken.user_id == user_id))
    assert len(delivery.deliveries) == 1
    assert delivery.deliveries[0].token.encode() not in reset.token_hash
    assert reset.expires_at == NOW + timedelta(minutes=30)


def test_unavailable_delivery_fails_closed_without_account_lookup_effect(identity_database) -> None:
    create_user(identity_database)
    unavailable = service(UnavailableIdentityDelivery())
    for email in ("mario.rossi@example.com", "missing@example.com"):
        with identity_database() as db:
            unavailable.request_password_reset(db, email=email, request_id=None)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PasswordResetToken)) == 0


def test_reset_is_single_use_and_revokes_all_sessions(identity_database) -> None:
    user_id = create_user(identity_database)
    grant_portal_link(identity_database, user_id)  # C04.1 F34: PATIENT needs an ACTIVE portal link
    identity = service()
    with identity_database() as db:
        login_result = identity.login(
            db, email="mario.rossi@example.com", password=PASSWORD,
            requested_context="PATIENT", client_host="127.0.0.1", request_id=None,
        )
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        service(delivery).request_password_reset(db, email="mario.rossi@example.com", request_id=None)
    raw = delivery.deliveries[0].token
    with identity_database() as db:
        service().reset_password(db, raw_token=raw, new_password=NEW_PASSWORD, request_id=None)
    with identity_database() as db, pytest.raises(InvalidTokenError):
        service().reset_password(db, raw_token=raw, new_password="Terza password sicura 2026", request_id=None)
    with identity_database() as db:
        user = db.get(User, user_id)
        row = db.scalar(select(Session).where(Session.token_hash == digest_secret(login_result.raw_session_token)))
        assert PasswordService().verify(NEW_PASSWORD, user.password_hash)
        assert user.credential_version == 2 and user.version == 2
        assert row.revoked_at == NOW


def test_concurrent_reset_redemption_has_exactly_one_success(identity_database) -> None:
    create_user(identity_database)
    delivery = InMemoryIdentityDelivery()
    with identity_database() as db:
        service(delivery).request_password_reset(db, email="mario.rossi@example.com", request_id=None)
    raw = delivery.deliveries[0].token

    def redeem(index):
        try:
            with identity_database() as db:
                service().reset_password(
                    db, raw_token=raw,
                    new_password=f"Nuova password concorrente {index} 2026",
                    request_id=None,
                )
            return "success"
        except InvalidTokenError:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(redeem, range(2)))
    assert sorted(results) == ["rejected", "success"]


def test_expired_reset_is_rejected(identity_database) -> None:
    user_id = create_user(identity_database)
    raw, token_hash = issue_secret()
    with identity_database.begin() as db:
        db.add(PasswordResetToken(
            user_id=user_id, token_hash=token_hash, status="ISSUED",
            created_at=NOW - timedelta(hours=1), expires_at=NOW - timedelta(seconds=1),
        ))
    with identity_database() as db, pytest.raises(InvalidTokenError):
        service().reset_password(db, raw_token=raw, new_password=NEW_PASSWORD, request_id=None)


def test_first_sysadmin_bootstrap_is_invited_and_single(identity_database) -> None:
    delivery = InMemoryIdentityDelivery()
    identity = service(delivery)
    with identity_database() as db:
        result = identity.bootstrap_sysadmin(db, email="admin@example.com")
    assert result.delivered is True and result.raw_token is not None
    raw = result.raw_token
    with identity_database() as db:
        reissue = identity.bootstrap_sysadmin(db, email="admin@example.com")
    assert reissue.delivered is True and reissue.reissued is True
    assert reissue.raw_token is not None and reissue.raw_token != raw
    with identity_database() as db:
        user = db.scalar(select(User).where(User.normalized_email == "admin@example.com"))
        invitations = list(
            db.scalars(
                select(Invitation)
                .where(Invitation.user_id == user.id)
                .order_by(Invitation.id)
            )
        )
        assert user.status == "INVITED" and user.password_hash is None
        assert [invitation.status for invitation in invitations] == ["REVOKED", "ISSUED"]
        assert invitations[-1].expires_at == NOW + timedelta(hours=24)
        assert invitations[-1].token_hash == digest_secret(reissue.raw_token)
    assert [item.token for item in delivery.deliveries] == [raw, reissue.raw_token]

    with identity_database.begin() as db:
        persisted_user = db.scalar(
            select(User).where(User.normalized_email == "admin@example.com")
        )
        persisted_user.status = "ACTIVE"
        persisted_user.password_hash = PasswordService().hash(PASSWORD)
    with identity_database() as db, pytest.raises(InvalidStateError):
        identity.bootstrap_sysadmin(db, email="admin@example.com")


class FailingAudit(AuditWriter):
    def append(self, *args, **kwargs):
        raise RuntimeError("simulated audit persistence failure")


def test_mandatory_audit_failure_rolls_back_login(identity_database) -> None:
    create_user(identity_database)
    identity = service(
        audit=FailingAudit(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    )
    with identity_database() as db, pytest.raises(RuntimeError):
        identity.login(
            db, email="mario.rossi@example.com", password=PASSWORD,
            requested_context="PATIENT", client_host="127.0.0.1", request_id=None,
        )
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Session)) == 0
