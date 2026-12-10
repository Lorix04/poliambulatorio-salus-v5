"""C04.3 SEC-C043-01: a first-time portal invitation is bound to the e-mail it was sent to (real PostgreSQL, synthetic data).

Before C04.3, when Reception corrected the patient's e-mail, the invitation already sent to the previous address stayed
valid for 24 h and its holder could create the patient's first portal account. Now a change of the registered e-mail
withdraws the pending first-time invitation exactly as "Ritira invito" does (link and ISSUED tokens REVOKED, audit
PATIENT_ACCOUNT_LINK_REVOKED with reason PATIENT_EMAIL_CHANGED); Reception sends a new invitation to the new address.
A pending RELINK is not touched: its redemption already refuses a mismatching e-mail (ADR-046 D2, R1 card state).
"""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Invitation, User
from app.v2.patients.models import PatientAccountLink
from tests_v2.test_c042_relink import _linked_then_revoked, _links, _reception, _redeem, _relink
from tests_v2.test_patient_portal import PATIENT_EMAIL, _app, _prepare

NEW_EMAIL = "nuova.casella@example.com"


def _patch(application, patient_public_id, body):
    with TestClient(application) as client:
        headers = _reception(client)
        etag = client.get(f"/api/v2/patients/{patient_public_id}", headers=headers).headers["etag"]
        return client.patch(f"/api/v2/patients/{patient_public_id}", headers={**headers, "If-Match": etag}, json=body)


def _invite(application, patient_public_id):
    with TestClient(application) as client:
        return client.post(f"/api/v2/patients/{patient_public_id}/portal-invitations", headers=_reception(client),
                           json={"reason_code": "PORTAL_REQUEST"})


def _users(factory, email):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(User).where(User.normalized_email == email.lower()))


def _withdrawn_for_email_change(factory):
    with factory() as db:
        return [event.metadata_json for event in db.scalars(select(AuditEvent).where(
            AuditEvent.event_code == "PATIENT_ACCOUNT_LINK_REVOKED"))
            if (event.metadata_json or {}).get("reason_code") == "PATIENT_EMAIL_CHANGED"]


def test_changing_the_email_withdraws_the_pending_first_time_invitation(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite(application, fixture.patient_public_id).status_code == 202
    old_token = delivery.deliveries[-1].token
    assert _patch(application, fixture.patient_public_id, {"email": NEW_EMAIL}).status_code == 200
    refused = _redeem(application, old_token)
    assert refused.status_code == 400 and refused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
    assert _users(identity_database, PATIENT_EMAIL) == 0 and _users(identity_database, NEW_EMAIL) == 0
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", None)]
    with identity_database() as db:
        assert list(db.scalars(select(Invitation.status))) == ["REVOKED"]
    assert len(_withdrawn_for_email_change(identity_database)) == 1
    # a new invitation goes to the new address and activates the account there
    assert _invite(application, fixture.patient_public_id).status_code == 202
    assert delivery.deliveries[-1].recipient.lower() == NEW_EMAIL
    assert _redeem(application, delivery.deliveries[-1].token).status_code == 204
    assert _users(identity_database, NEW_EMAIL) == 1


def test_a_patch_that_keeps_the_same_mailbox_keeps_the_invitation(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    assert _patch(application, fixture.patient_public_id, {"phone": "+39 02 0000000"}).status_code == 200
    assert _patch(application, fixture.patient_public_id, {"email": PATIENT_EMAIL.upper()}).status_code == 200
    assert _links(identity_database, fixture.patient_id) == [("PENDING", None)]
    assert _withdrawn_for_email_change(identity_database) == []
    assert _redeem(application, token).status_code == 204


def test_clearing_the_email_also_withdraws_the_pending_invitation(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    assert _patch(application, fixture.patient_public_id, {"email": None}).status_code == 200
    assert _redeem(application, token).status_code == 400
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", None)]


def test_a_pending_relink_is_not_withdrawn_by_an_email_change(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    assert _patch(application, fixture.patient_public_id, {"email": NEW_EMAIL}).status_code == 200
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    assert _withdrawn_for_email_change(identity_database) == []
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PatientAccountLink)
                         .where(PatientAccountLink.patient_id == fixture.patient_id)) == 2
