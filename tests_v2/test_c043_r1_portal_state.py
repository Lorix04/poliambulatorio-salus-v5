"""C04.3 R1: a RELINK still pending while the previous account is no longer relinkable (real PostgreSQL, synthetic data).

Before C04.3 `portal_access` reported such a link as {status: INVITED, relink_available: false}, exactly like a first-time
invitation, so the Reception card offered "Reinvia invito", which the server refuses (409: a relink is pending). The
contract now says which kind of invitation is pending (`relink_pending`), so the card shows the real state and offers only
the withdrawal. The server keeps refusing both resends; nothing about the previous account is disclosed.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Invitation, User, UserRole
from app.v2.organization.models import Location, Organization, Patient
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_c042_relink import _linked_then_revoked, _links, _reception, _redeem, _relink
from tests_v2.test_patient_portal import ORIGIN, _app, _login, _prepare

PORTAL_KEYS = {"status", "invitation_expires_at", "relink_available", "relink_pending"}


def _portal(application, patient_public_id, headers=_reception):
    with TestClient(application) as client:
        sent = headers(client)
        response = client.get(f"/api/v2/patients/{patient_public_id}", headers=sent)
        assert response.status_code == 200, response.text
        return response.json()["data"]["portal_access"]


def _post(application, patient_public_id, path, body):
    with TestClient(application) as client:
        return client.post(f"/api/v2/patients/{patient_public_id}/{path}", headers=_reception(client), json=body)


def _not_relinkable(factory, fixture):
    """The patient's registered e-mail changes after the relink was issued (the account mailbox no longer matches)."""
    with factory.begin() as db:
        db.get(Patient, fixture.patient_id).email = "altra.casella@example.com"


def _pending_relink(factory, settings):
    fixture, delivery, application, user_id = _linked_then_revoked(factory, settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    return fixture, delivery, application, user_id


def test_a_pending_relink_whose_account_is_no_longer_relinkable_is_reported_as_such(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    _not_relinkable(identity_database, fixture)
    portal = _portal(application, fixture.patient_public_id)
    assert set(portal) == PORTAL_KEYS  # no account e-mail, user id, token or reason is exposed
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("INVITED", True, False)


def test_a_relinkable_pending_relink_is_still_offered_for_reissue(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    portal = _portal(application, fixture.patient_public_id)
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("INVITED", True, True)
    reissued = _relink(application, fixture.patient_public_id)
    assert reissued.status_code == 202
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]


def test_a_first_time_invitation_is_never_reported_as_a_relink(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    application = _app(runtime_settings, InMemoryIdentityDelivery())
    assert _portal(application, fixture.patient_public_id)["relink_pending"] is False  # NONE
    assert _post(application, fixture.patient_public_id, "portal-invitations", {"reason_code": "PORTAL_REQUEST"}).status_code == 202
    portal = _portal(application, fixture.patient_public_id)
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("INVITED", False, False)


def test_both_resends_stay_refused_and_change_nothing(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    token = delivery.deliveries[-1].token
    _not_relinkable(identity_database, fixture)
    sent = len(delivery.deliveries)
    invited = _post(application, fixture.patient_public_id, "portal-invitations", {"reason_code": "PORTAL_REQUEST"})
    relinked = _post(application, fixture.patient_public_id, "portal-link/relink", {"reason_code": "IDENTITY_VERIFIED_AT_DESK"})
    assert (invited.status_code, relinked.status_code) == (409, 409)
    assert invited.json()["code"] == relinked.json()["code"] == "INVALID_STATE_TRANSITION"
    assert len(delivery.deliveries) == sent  # nothing delivered
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    with identity_database() as db:
        assert db.scalars(select(Invitation.status).order_by(Invitation.id.desc())).first() == "ISSUED"
    refused = _redeem(application, token)  # the pending token itself cannot be used while the e-mail mismatches
    assert refused.status_code == 409


def test_the_withdrawal_stays_available_and_closes_the_pending_relink(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    token = delivery.deliveries[-1].token
    _not_relinkable(identity_database, fixture)
    withdrawn = _post(application, fixture.patient_public_id, "portal-link/revoke", {"reason_code": "PATIENT_REQUESTED"})
    assert withdrawn.status_code == 200, withdrawn.text
    portal = _portal(application, fixture.patient_public_id)
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("REVOKED", False, False)
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("REVOKED", user_id)]
    assert _redeem(application, token).status_code == 400  # the withdrawn token is dead
    with identity_database() as db:  # the history is kept: nothing deleted, the account still exists
        assert db.scalar(select(func.count()).select_from(User).where(User.id == user_id)) == 1


def test_concurrent_resends_on_a_non_relinkable_pending_relink_all_fail_cleanly(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    _not_relinkable(identity_database, fixture)
    sent = len(delivery.deliveries)
    issued_before = _event_count(identity_database, "PATIENT_ACCOUNT_LINK_RELINK_ISSUED")
    clients = [TestClient(application) for _ in range(4)]
    headers = [_reception(client) for client in clients]
    barrier = Barrier(4)

    def resend(index):
        barrier.wait(5)
        path = "portal-link/relink" if index % 2 == 0 else "portal-invitations"
        body = {"reason_code": "IDENTITY_VERIFIED_AT_DESK"} if index % 2 == 0 else {"reason_code": "PORTAL_REQUEST"}
        return clients[index].post(f"/api/v2/patients/{fixture.patient_public_id}/{path}", headers=headers[index], json=body).status_code

    try:
        with ThreadPoolExecutor(4) as pool:
            statuses = list(pool.map(resend, range(4)))
    finally:
        for client in clients:
            client.close()
    assert statuses == [409, 409, 409, 409]
    assert len(delivery.deliveries) == sent
    assert _event_count(identity_database, "PATIENT_ACCOUNT_LINK_RELINK_ISSUED") == issued_before
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]


def test_a_site_scoped_reception_sees_the_same_state_and_the_same_refusals(identity_database, runtime_settings):
    """The patient registry is organization-wide (a site-scoped Reception reads every patient of its organization): the
    portal state and the refusals do not depend on the Reception's site."""
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    _not_relinkable(identity_database, fixture)
    site_scoped = create_user(identity_database, email="reception.site@example.com", roles=("RECEPTION",))
    with identity_database.begin() as db:
        other_site = Location(organization_id=fixture.organization_id, code="C043-R1-B", name="Sede B", status="ACTIVE",
                              created_at=NOW, updated_at=NOW)
        db.add(other_site)
        db.flush()
        role = db.scalar(select(UserRole).where(UserRole.user_id == site_scoped))
        role.organization_id, role.location_id = fixture.organization_id, other_site.id

    def site_headers(client):
        return {**ORIGIN, "X-CSRF-Token": _login(client, "reception.site@example.com")["csrf_token"]}

    portal = _portal(application, fixture.patient_public_id, site_headers)
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("INVITED", True, False)
    with TestClient(application) as client:
        headers = site_headers(client)
        assert client.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/relink", headers=headers,
                           json={"reason_code": "IDENTITY_VERIFIED_AT_DESK"}).status_code == 409


def test_another_organization_never_sees_the_pending_relink(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    _not_relinkable(identity_database, fixture)
    outsider = create_user(identity_database, email="reception.other@example.com", roles=("RECEPTION",))
    with identity_database.begin() as db:
        foreign = Organization(code="C043-R1-OTHER", name="Altra organizzazione", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign)
        db.flush()
        db.scalar(select(UserRole).where(UserRole.user_id == outsider)).organization_id = foreign.id
    with TestClient(application) as client:
        headers = {**ORIGIN, "X-CSRF-Token": _login(client, "reception.other@example.com")["csrf_token"]}
        read = client.get(f"/api/v2/patients/{fixture.patient_public_id}", headers=headers)
        assert read.status_code == 404 and "portal_access" not in read.text  # masked, nothing about the link
        for path, body in (("portal-link/relink", {"reason_code": "IDENTITY_VERIFIED_AT_DESK"}),
                           ("portal-invitations", {"reason_code": "PORTAL_REQUEST"}),
                           ("portal-link/revoke", {"reason_code": "PATIENT_REQUESTED"})):
            assert client.post(f"/api/v2/patients/{fixture.patient_public_id}/{path}", headers=headers, json=body).status_code == 404
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]


def _event_count(factory, code):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def test_the_state_does_not_depend_on_why_the_account_stopped_being_relinkable(identity_database, runtime_settings):
    """Another cause than the e-mail: the previous account is suspended after the relink was issued. Same state, same
    refusal, and the cause is not disclosed."""
    fixture, delivery, application, user_id = _pending_relink(identity_database, runtime_settings)
    with identity_database.begin() as db:
        db.get(User, user_id).status = "SUSPENDED"
    portal = _portal(application, fixture.patient_public_id)
    assert set(portal) == PORTAL_KEYS
    assert (portal["status"], portal["relink_pending"], portal["relink_available"]) == ("INVITED", True, False)
    assert _post(application, fixture.patient_public_id, "portal-link/relink", {"reason_code": "IDENTITY_VERIFIED_AT_DESK"}).status_code == 409
    assert _post(application, fixture.patient_public_id, "portal-invitations", {"reason_code": "PORTAL_REQUEST"}).status_code == 409
