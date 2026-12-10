"""C04.3 §5: an expired RELINK invitation is refused and changes nothing (real PostgreSQL, synthetic data).

The browser run cannot produce an expired invitation without shifting the clock of the whole web process (sessions and
TOTP would be distorted), so the expiry is proven here with a frozen clock 25 h after the issue (TTL 24 h).
"""

from __future__ import annotations

from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Invitation, Session as IdentitySession, User
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD
from tests_v2.test_c042_relink import _linked_then_revoked, _links, _patient_login, _redeem, _relink
from tests_v2.test_patient_portal import _app


def test_an_expired_relink_invitation_is_refused_and_changes_nothing(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    with identity_database() as db:
        password_before = db.get(User, user_id).password_hash
        relinked_before = db.scalar(select(func.count()).select_from(AuditEvent)
                                    .where(AuditEvent.event_code == "PATIENT_ACCOUNT_LINK_RELINKED"))
    later = _app(runtime_settings, InMemoryIdentityDelivery(), FrozenClock(NOW + timedelta(hours=25)))
    refused = _redeem(later, token)
    assert refused.status_code == 400 and refused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    with identity_database() as db:
        assert db.get(User, user_id).password_hash == password_before  # the password is not changed
        assert db.scalars(select(Invitation.status).order_by(Invitation.id.desc())).first() == "ISSUED"  # not consumed
        assert db.scalar(select(func.count()).select_from(AuditEvent)
                         .where(AuditEvent.event_code == "PATIENT_ACCOUNT_LINK_RELINKED")) == relinked_before
        assert db.scalar(select(func.count()).select_from(IdentitySession).where(
            IdentitySession.user_id == user_id, IdentitySession.revoked_at.is_(None))) == 0
    # the account still has no portal access: the link is not ACTIVE
    with TestClient(later) as client:
        assert _patient_login(client, PASSWORD).status_code != 200
