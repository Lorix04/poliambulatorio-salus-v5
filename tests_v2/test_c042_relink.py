"""C04.2 F34: portal revocation hardening and RELINK of an existing account to the SAME patient (ADR-046).

Decisions (artifacts/qa-salus-v5-claude-c04_2-20261209/C04_2_PRODUCT_DECISIONS.md D-01..D-11):
- Reception (`patient.portal.invite`, the existing invitation procedure) explicitly asks to relink; the account is derived only
  from THIS patient's link history, never from an e-mail match; it must be ACTIVE, PATIENT in the same organization, never linked
  to another patient and without any live link;
- the token goes to the patient's registered e-mail; redemption sets a new password (reset policy), opens no session; access needs
  a new full login (second factor kept);
- every relink is a new PatientAccountLink row; REVOKED rows stay; old sessions and tokens never come back; full audit.
Real PostgreSQL (guarded test database). Synthetic data only.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import threading
import time
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import (
    AuditEvent, Invitation, MfaFactor, MfaRecoveryCode, PasswordResetToken, Session as IdentitySession, User, UserRole,
)
from app.v2.identity.security import issue_secret
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.mfa_support import StepClock, seed_active_totp
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _app, _invite_and_activate, _login, _prepare

NEW_PASSWORD = "Nuova password sicura 2026"
RECEPTION = "reception.scheduling@example.com"


def _reception(client):
    context = _login(client, RECEPTION)
    return {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}


def _patient_login(client, password=PASSWORD):
    return client.post("/api/v2/auth/login", headers=ORIGIN,
                       json={"email": PATIENT_EMAIL, "password": password, "account_context": "PATIENT"})


def _revoke(application, fixture):
    with TestClient(application) as reception:
        response = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                  headers=_reception(reception), json={"reason_code": "PATIENT_REQUESTED"})
        assert response.status_code == 200, response.text


def _relink(application, patient_public_id, reason="IDENTITY_VERIFIED_AT_DESK"):
    with TestClient(application) as reception:
        return reception.post(f"/api/v2/patients/{patient_public_id}/portal-link/relink",
                              headers=_reception(reception), json={"reason_code": reason})


def _redeem(application, token, password=NEW_PASSWORD):
    with TestClient(application) as anonymous:
        return anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                              json={"token": token, "new_password": password})


def _linked_then_revoked(factory, settings, *, clock=None):
    fixture = _prepare(factory)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(factory, settings, fixture, delivery)
    if clock is not None:
        application = _app(settings, delivery, clock)
    with factory() as db:
        user_id = db.scalar(select(User.id).where(User.email == PATIENT_EMAIL))
    _revoke(application, fixture)
    return fixture, delivery, application, user_id


def _links(factory, patient_id):
    with factory() as db:
        return [(row.status, row.user_id) for row in db.scalars(
            select(PatientAccountLink).where(PatientAccountLink.patient_id == patient_id).order_by(PatientAccountLink.id))]


def _codes(factory):
    with factory() as db:
        return [row for row in db.scalars(select(AuditEvent.event_code).order_by(AuditEvent.id))]


def _live_sessions(factory, user_id):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(IdentitySession).where(
            IdentitySession.user_id == user_id, IdentitySession.revoked_at.is_(None)))


def _other_patient(factory, organization_id, *, email=None, first="Altra", last="Persona"):
    with factory.begin() as db:
        other = Patient(organization_id=organization_id, first_name=first, last_name=last, email=email,
                        date_of_birth=date(1991, 1, 1), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        return other.id, other.public_id


# --- happy path ---------------------------------------------------------------------------------------------------------


def test_relink_rebinds_the_same_account_after_a_new_password_and_a_new_login(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    with TestClient(application) as client:
        assert _patient_login(client).status_code == 403
    issued = _relink(application, fixture.patient_public_id)
    assert issued.status_code == 202, issued.text
    assert issued.json()["data"]["status"] == "PENDING" and issued.json()["data"]["delivery_succeeded"] is True
    assert delivery.deliveries[-1].recipient == PATIENT_EMAIL
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    with TestClient(application) as client:  # nothing is active before the patient redeems the token
        assert _patient_login(client).status_code == 403
    redeemed = _redeem(application, delivery.deliveries[-1].token)
    assert redeemed.status_code == 204, redeemed.text
    assert "set-cookie" not in {key.lower() for key in redeemed.headers}  # no session from the redemption
    assert _live_sessions(identity_database, user_id) == 0
    with identity_database() as db:  # the SAME account, no new user
        assert db.scalar(select(func.count()).select_from(User).where(User.email == PATIENT_EMAIL)) == 1
    with TestClient(application) as client:
        assert _patient_login(client).status_code == 401  # the old password is gone
        signed = _patient_login(client, NEW_PASSWORD)
        assert signed.status_code == 200 and signed.json()["data"]["mfa_state"] == "SATISFIED"
        own = client.get("/api/v2/patients/me")
        assert own.status_code == 200 and own.json()["data"]["public_id"] == str(fixture.patient_public_id)
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("ACTIVE", user_id)]


def test_relink_audit_trail_and_link_history_are_complete(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    earlier = _codes(identity_database)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    assert _redeem(application, delivery.deliveries[-1].token).status_code == 204
    with identity_database() as db:
        reception_id = db.scalar(select(User.id).where(User.email == RECEPTION))
        rows = list(db.scalars(select(AuditEvent).where(AuditEvent.event_code.in_((
            "PATIENT_ACCOUNT_LINK_RELINK_ISSUED", "PATIENT_ACCOUNT_LINK_RELINKED", "INVITATION_CREATED", "INVITATION_USED",
            "PASSWORD_RESET_COMPLETED"))).order_by(AuditEvent.id)))
        by_code = {row.event_code: row for row in rows[-5:]}
        assert sorted(by_code) == sorted(("PATIENT_ACCOUNT_LINK_RELINK_ISSUED", "PATIENT_ACCOUNT_LINK_RELINKED",
                                          "INVITATION_CREATED", "INVITATION_USED", "PASSWORD_RESET_COMPLETED"))
        assert by_code["PATIENT_ACCOUNT_LINK_RELINK_ISSUED"].actor_user_id == reception_id
        assert by_code["PATIENT_ACCOUNT_LINK_RELINK_ISSUED"].metadata_json == {"reason_code": "IDENTITY_VERIFIED_AT_DESK"}
        assert by_code["PATIENT_ACCOUNT_LINK_RELINKED"].actor_user_id == user_id
        assert by_code["PASSWORD_RESET_COMPLETED"].actor_user_id == user_id
        new_link = db.scalar(select(PatientAccountLink).where(PatientAccountLink.status == "ACTIVE"))
        assert by_code["PATIENT_ACCOUNT_LINK_RELINKED"].target_public_id == new_link.public_id
        assert new_link.created_by == reception_id and new_link.activated_at is not None
        revoked = db.scalar(select(PatientAccountLink).where(PatientAccountLink.status == "REVOKED"))
        assert revoked.revoked_at is not None and revoked.revoked_by == reception_id and revoked.user_id == user_id
    after = _codes(identity_database)
    assert len(after) > len(earlier) and after[:len(earlier)] == earlier  # append-only: nothing earlier changed or disappeared


def test_relink_restores_the_patients_history_and_deletes_nothing(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    with TestClient(application) as client:
        context = _login(client, PATIENT_EMAIL)
        slot = client.get("/api/v2/availability", params={
            "service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
            "date_from": str(fixture.local_day), "date_to": str(fixture.local_day)}).json()["items"][0]
        booked = client.post("/api/v2/appointments", headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"],
                                                              "Idempotency-Key": "c042-history"}, json={
            "service_public_id": str(fixture.service_public_id), "location_public_id": str(fixture.location_public_id),
            "practitioner_public_id": slot["practitioner_public_id"], "starts_at": slot["starts_at"], "slot_id": slot["slot_id"]})
        assert booked.status_code == 201, booked.text
        appointment_id = booked.json()["data"]["public_id"]
    audit_before = _codes(identity_database)
    _revoke(application, fixture)
    with TestClient(application) as reception:  # staff authorizations unchanged by the revocation
        _reception(reception)
        staff_view = reception.get(f"/api/v2/appointments/{appointment_id}")
        assert staff_view.status_code == 200, staff_view.text
    assert _relink(application, fixture.patient_public_id).status_code == 202
    assert _redeem(application, delivery.deliveries[-1].token).status_code == 204
    with TestClient(application) as client:
        assert _patient_login(client, NEW_PASSWORD).status_code == 200
        listed = client.get("/api/v2/appointments")
        assert listed.status_code == 200 and [row["public_id"] for row in listed.json()["items"]] == [appointment_id]
        assert client.get(f"/api/v2/appointments/{appointment_id}").status_code == 200
    assert _codes(identity_database)[:len(audit_before)] == audit_before  # earlier audit preserved in order


# --- refusals -----------------------------------------------------------------------------------------------------------


def test_relink_needs_a_previous_account_of_this_patient_and_no_live_link(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    # never linked
    never = _relink(application, fixture.patient_public_id)
    assert never.status_code == 409 and never.json()["code"] == "INVALID_STATE_TRANSITION"
    # a first-time invitation is pending (no account): relink refused, the invitation untouched
    with TestClient(application) as reception:
        assert reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
                              headers=_reception(reception), json={"reason_code": "FIRST"}).status_code == 202
    pending = _relink(application, fixture.patient_public_id)
    assert pending.status_code == 409
    with identity_database() as db:
        assert [row.status for row in db.scalars(select(Invitation).order_by(Invitation.id))] == ["ISSUED"]
    # an ACTIVE link: relink refused
    assert _redeem(application, delivery.deliveries[-1].token, PASSWORD).status_code == 204
    active = _relink(application, fixture.patient_public_id)
    assert active.status_code == 409
    assert [status for status, _ in _links(identity_database, fixture.patient_id)] == ["ACTIVE"]


def test_relink_never_moves_an_account_to_a_different_patient(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    other_id, other_public_id = _other_patient(identity_database, fixture.organization_id, email=PATIENT_EMAIL)
    # B has no history: the account of A is never offered to B, even with the same e-mail on the record
    refused = _relink(application, other_public_id)
    assert refused.status_code == 409
    assert _links(identity_database, other_id) == []
    # an account that was ever linked to another patient is never relinked (no transfer between people)
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=other_id, user_id=user_id, status="REVOKED", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW, revoked_at=NOW + timedelta(seconds=1)))
    for target in (fixture.patient_public_id, other_public_id):
        response = _relink(application, target)
        assert response.status_code == 409, (target, response.text)
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]


def test_relink_is_refused_across_organizations(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    with identity_database.begin() as db:
        foreign = Organization(code="C042-OTHER", name="Altra organizzazione", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign)
        db.flush()
        foreign_patient = Patient(organization_id=foreign.id, first_name="Fuori", last_name="Perimetro", email="foreign@example.com",
                                  date_of_birth=date(1980, 1, 1), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign_patient)
        db.flush()
        foreign_user = create_user(identity_database, email="foreign.patient@example.com", roles=("PATIENT",))
        db.add(PatientAccountLink(patient_id=foreign_patient.id, user_id=foreign_user, status="REVOKED", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW, revoked_at=NOW))
        foreign_public_id, foreign_org_id = foreign_patient.public_id, foreign.id
    # a patient of another organization is not reachable by this Reception (masked as 404)
    assert _relink(application, foreign_public_id).status_code == 404
    # the previous account's PATIENT assignment belongs to another organization: refused
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = foreign_org_id
    assert _relink(application, fixture.patient_public_id).status_code == 409
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]


def test_relink_is_refused_for_an_account_that_is_not_active(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    with identity_database.begin() as db:
        db.get(User, user_id).status = "SUSPENDED"
    assert _relink(application, fixture.patient_public_id).status_code == 409
    with identity_database.begin() as db:  # suspended after issue: the redemption is refused, nothing activates
        db.get(User, user_id).status = "ACTIVE"
    assert _relink(application, fixture.patient_public_id).status_code == 202
    with identity_database.begin() as db:
        db.get(User, user_id).status = "SUSPENDED"
    refused = _redeem(application, delivery.deliveries[-1].token)
    assert refused.status_code == 400 and refused.json()["code"] == "INVALID_OR_EXPIRED_TOKEN"
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]


def test_only_the_portal_invitation_capability_can_relink(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    create_user(identity_database, email="doctor.relink@example.com", roles=("DOCTOR",))
    with TestClient(application) as doctor:
        context = _login(doctor, "doctor.relink@example.com")
        denied = doctor.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/relink",
                             headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]}, json={"reason_code": "IDENTITY_VERIFIED_AT_DESK"})
        assert denied.status_code == 403
    with TestClient(application) as anonymous:
        assert anonymous.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/relink",
                              headers=ORIGIN, json={"reason_code": "IDENTITY_VERIFIED_AT_DESK"}).status_code == 401
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]


def test_a_first_time_invitation_is_refused_while_a_relink_is_pending(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    relink_token = delivery.deliveries[-1].token
    with TestClient(application) as reception:
        invited = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
                                 headers=_reception(reception), json={"reason_code": "FIRST"})
        assert invited.status_code == 409 and invited.json()["code"] == "INVALID_STATE_TRANSITION"
    assert _redeem(application, relink_token).status_code == 204  # the relink token was left untouched
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(User).where(User.email == PATIENT_EMAIL)) == 1


def test_reception_sees_when_the_relink_action_applies(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)

    def access():
        with TestClient(application) as reception:
            _reception(reception)
            response = reception.get(f"/api/v2/patients/{fixture.patient_public_id}")
            assert response.status_code == 200, response.text
            portal = response.json()["data"]["portal_access"]
            return portal["status"], portal["relink_available"]

    assert access() == ("NONE", False)
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    assert access() == ("ACTIVE", False)
    _revoke(application, fixture)
    assert access() == ("REVOKED", True)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    assert access() == ("INVITED", True)  # a pending relink is reissued with the relink action
    _revoke(application, fixture)
    with identity_database.begin() as db:  # the previous account is no longer usable: the action is not offered
        db.scalar(select(User).where(User.email == PATIENT_EMAIL)).status = "DISABLED"
    assert access() == ("REVOKED", False)


# --- duplicates, tokens and sessions --------------------------------------------------------------------------------------


def test_a_second_relink_request_reissues_the_token_on_the_same_pending_link(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    first = _relink(application, fixture.patient_public_id)
    second = _relink(application, fixture.patient_public_id)
    assert first.status_code == second.status_code == 202
    assert first.json()["data"]["patient_account_link_public_id"] == second.json()["data"]["patient_account_link_public_id"]
    old_token, new_token = delivery.deliveries[-2].token, delivery.deliveries[-1].token
    assert _redeem(application, old_token).status_code == 400
    assert _redeem(application, new_token).status_code == 204
    assert _redeem(application, new_token).status_code == 400  # single use
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("ACTIVE", user_id)]


def test_old_sessions_and_tokens_never_come_back_after_relink(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    first_invitation_token = delivery.deliveries[-1].token
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == PATIENT_EMAIL))
    old_client = TestClient(application)
    with old_client:
        assert _patient_login(old_client).status_code == 200
        raw_reset, reset_hash = issue_secret()
        with identity_database.begin() as db:  # a reset token issued before the revocation
            db.add(PasswordResetToken(user_id=user_id, token_hash=reset_hash, status="ISSUED", created_at=NOW,
                                      expires_at=NOW + timedelta(minutes=30)))
        _revoke(application, fixture)
        assert old_client.get("/api/v2/patients/me").status_code == 401
        with identity_database() as db:
            assert db.scalar(select(PasswordResetToken.status).where(PasswordResetToken.token_hash == reset_hash)) == "REVOKED"
        assert _relink(application, fixture.patient_public_id).status_code == 202
        assert _redeem(application, delivery.deliveries[-1].token).status_code == 204
        # the session cookie from before the revocation stays dead
        assert old_client.get("/api/v2/patients/me").status_code == 401
        assert old_client.get("/api/v2/auth/session").status_code == 401
    with TestClient(application) as anonymous:
        reset = anonymous.post("/api/v2/auth/password-reset", headers=ORIGIN,
                               json={"token": raw_reset, "new_password": "Altra password sicura 2027"})
        assert reset.status_code == 400
        assert _redeem(application, first_invitation_token).status_code == 400
    assert _live_sessions(identity_database, user_id) == 0


def test_the_second_factor_and_recovery_codes_survive_revocation_and_relink(identity_database, runtime_settings):
    clock = StepClock()
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    seed_active_totp(identity_database, runtime_settings, PATIENT_EMAIL)
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == PATIENT_EMAIL))
    with identity_database.begin() as db:
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=issue_secret()[1], created_at=NOW))
    _revoke(application, fixture)
    application = _app(runtime_settings, delivery, clock)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    assert _redeem(application, delivery.deliveries[-1].token).status_code == 204
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(MfaFactor).where(MfaFactor.user_id == user_id,
                                                                            MfaFactor.status == "ACTIVE")) == 1
        assert db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id,
                                                                                  MfaRecoveryCode.used_at.is_(None))) == 1
    with TestClient(application) as client:
        login = _patient_login(client, NEW_PASSWORD)
        assert login.status_code == 200 and login.json()["data"]["mfa_state"] == "CHALLENGE"
        assert client.get("/api/v2/patients/me").status_code in (401, 403)  # nothing before the second factor


def test_a_revoked_account_reaches_no_portal_or_account_surface(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    client = TestClient(application)
    with client:
        csrf = _patient_login(client).json()["data"]["csrf_token"]
        _revoke(application, fixture)
        for path in ("/api/v2/patients/me", "/api/v2/appointments?page=1&page_size=1", "/api/v2/reports?page=1&page_size=1",
                     "/api/v2/patients/me/access-log?page=1&page_size=1", "/api/v2/notifications?page=1&page_size=1",
                     "/api/v2/auth/sessions", "/api/v2/auth/session", "/api/v2/patients/me/consents"):
            assert client.get(path).status_code == 401, path
        headers = {**ORIGIN, "X-CSRF-Token": csrf}
        assert client.post("/api/v2/auth/password/change", headers=headers, json={
            "current_password": PASSWORD, "new_password": NEW_PASSWORD}).status_code == 401
        assert client.post("/api/v2/auth/sessions/revoke-others", headers=headers).status_code == 401
        # a password reset after the revocation changes the password but opens nothing
        assert client.post("/api/v2/auth/password-recovery", headers=ORIGIN, json={"email": PATIENT_EMAIL}).status_code == 202
        reset = [item for item in delivery.deliveries if item.kind == "password-reset"][-1]
        assert client.post("/api/v2/auth/password-reset", headers=ORIGIN,
                           json={"token": reset.token, "new_password": NEW_PASSWORD}).status_code == 204
        denied = _patient_login(client, NEW_PASSWORD)
        assert denied.status_code == 403 and denied.json()["code"] == "PORTAL_ACCESS_UNAVAILABLE"


# --- concurrency (real PostgreSQL, several connections) ---------------------------------------------------------------------


def test_concurrent_relink_redemptions_have_exactly_one_winner(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    barrier = Barrier(3)

    def redeem(_index):
        with TestClient(application) as client:
            barrier.wait()
            return client.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                               json={"token": token, "new_password": NEW_PASSWORD}).status_code

    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = sorted(pool.map(redeem, range(3)))
    assert outcomes == [204, 400, 400]
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("ACTIVE", user_id)]


def test_concurrent_relink_requests_leave_one_pending_link_and_one_live_token(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    barrier = Barrier(3)

    def request(index):
        with TestClient(application) as reception:
            headers = _reception(reception)
            barrier.wait()
            return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/relink",
                                  headers=headers, json={"reason_code": "IDENTITY_VERIFIED_AT_DESK"}).status_code

    with ThreadPoolExecutor(max_workers=3) as pool:
        outcomes = sorted(pool.map(request, range(3)))
    assert outcomes == [202, 202, 202]
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    with identity_database() as db:
        relink_invitations = list(db.scalars(select(Invitation.status).where(Invitation.purpose == "PATIENT_PORTAL_RELINK")))
        assert sorted(relink_invitations) == ["ISSUED", "REVOKED", "REVOKED"]


def test_revocation_racing_a_relink_redemption_never_errors_and_ends_revoked(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    for round_ in range(3):  # several interleavings, each on a fresh relink of the same patient
        assert _relink(application, fixture.patient_public_id).status_code == 202
        token = delivery.deliveries[-1].token
        barrier = Barrier(2)

        def redeem():
            with TestClient(application) as client:
                barrier.wait()
                return client.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                                   json={"token": token, "new_password": f"Nuova password sicura 20{30 + round_}"}).status_code

        def revoke():
            with TestClient(application) as reception:
                headers = _reception(reception)
                barrier.wait()
                return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                      headers=headers, json={"reason_code": "RACE"}).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            redemption, revocation = pool.submit(redeem), pool.submit(revoke)
            outcome = (redemption.result(), revocation.result())
        assert outcome in {(204, 200), (400, 200)}, (round_, outcome)
        statuses = [status for status, _ in _links(identity_database, fixture.patient_id)]
        assert "ACTIVE" not in statuses and "PENDING" not in statuses, statuses
        assert _live_sessions(identity_database, user_id) == 0


def test_revocation_racing_patient_logins_never_errors_and_ends_access(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == PATIENT_EMAIL))
    barrier = Barrier(4)

    def login(_index):
        with TestClient(application) as client:
            barrier.wait()
            return _patient_login(client).status_code

    def revoke():
        with TestClient(application) as reception:
            headers = _reception(reception)
            barrier.wait()
            return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                  headers=headers, json={"reason_code": "RACE"}).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        logins = [pool.submit(login, index) for index in range(3)]
        revocation = pool.submit(revoke)
        statuses = {future.result() for future in logins}
        assert revocation.result() == 200
    assert statuses <= {200, 403}, statuses
    assert _live_sessions(identity_database, user_id) == 0
    with TestClient(application) as client:
        assert _patient_login(client).status_code == 403


def test_relink_issue_racing_a_first_time_activation_never_deadlocks(identity_database, runtime_settings, monkeypatch):
    """C04.2 review (lock order): a first-time activation locks invitation -> link -> patient -> the account found by the
    patient's e-mail, while a relink issue locks the account first. With a first-time invitation pending for a patient whose
    previous account still exists, the two used to wait on each other. Deterministic interleaving: the activation is paused
    right after it locked the patient (before the account lookup) while the relink request runs."""
    from app.v2.identity.service import IdentityService

    fixture, delivery, application, _user_id = _linked_then_revoked(identity_database, runtime_settings)
    with TestClient(application) as reception:
        invited = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
                                 headers=_reception(reception), json={"reason_code": "PORTAL_REQUEST"})
        assert invited.status_code == 202, invited.text
    token = delivery.deliveries[-1].token
    locked, release = threading.Event(), threading.Event()
    original = IdentityService.lock_email

    def paused(db, normalized_email):
        locked.set()
        release.wait(10)
        return original(db, normalized_email)

    monkeypatch.setattr(IdentityService, "lock_email", staticmethod(paused))
    results = {}

    def activate():
        try:
            results["activation"] = _redeem(application, token).status_code
        except Exception as exc:  # noqa: BLE001 - a deadlock must reach the assertion, not kill the thread silently
            results["activation"] = f"ERROR:{type(exc).__name__}:{exc}"[:200]

    def relink():
        try:
            results["relink"] = _relink(application, fixture.patient_public_id).status_code
        except Exception as exc:  # noqa: BLE001
            results["relink"] = f"ERROR:{type(exc).__name__}:{exc}"[:200]

    first = threading.Thread(target=activate); first.start()
    assert locked.wait(10)
    second = threading.Thread(target=relink); second.start()
    time.sleep(1.5)  # let the relink transaction block (deadlock_timeout is 1 s)
    release.set()
    first.join(30); second.join(30)
    assert not any(str(value).startswith("ERROR") for value in results.values()), results
    assert results == {"activation": 400, "relink": 409}, results
    statuses = [status for status, _ in _links(identity_database, fixture.patient_id)]
    assert statuses.count("PENDING") == 1 and "ACTIVE" not in statuses, statuses


# --- C04.2 DB review L36: lock-order cycles, reproduced deterministically -------------------------------------------------
# A test session holds a row lock; the racing requests start in a fixed order and queue behind it (observed through
# pg_stat_activity); releasing the lock replays the interleaving the reviewer described. A deadlock is a 500 here.


def _hold(factory, sql, **params):
    holder = factory()
    holder.execute(text(sql), params)
    return holder


def _blocked(factory, count, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with factory() as db:
            waiting = db.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                     "AND wait_event_type = 'Lock'"))
        if waiting >= count:
            return True
        time.sleep(0.05)
    return False


def _capture(results, key, call):
    def run():
        try:
            results[key] = call()
        except Exception as exc:  # noqa: BLE001 - a deadlock must reach the assertion
            results[key] = f"ERROR:{type(exc).__name__}:{exc}"[:200]
    thread = threading.Thread(target=run)
    thread.start()
    return thread


def _invite_status(application, patient_public_id):
    with TestClient(application) as reception:
        return reception.post(f"/api/v2/patients/{patient_public_id}/portal-invitations",
                              headers=_reception(reception), json={"reason_code": "PORTAL_REQUEST"}).status_code


def test_a_reinvitation_racing_a_first_time_activation_never_deadlocks(identity_database, runtime_settings):
    """L36 row 1: a first-time activation used to lock invitation -> link -> patient while a re-invitation locks patient ->
    link -> invitations. Activation now locks the patient first, like the invitation, so the two serialize."""
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite_status(application, fixture.patient_public_id) == 202
    token = delivery.deliveries[-1].token
    results = {}
    holder = _hold(identity_database, "SELECT id FROM patient_account_links WHERE patient_id = :p FOR UPDATE", p=fixture.patient_id)
    try:
        first = _capture(results, "activation", lambda: _redeem(application, token, PASSWORD).status_code)
        assert _blocked(identity_database, 1)
        second = _capture(results, "invite", lambda: _invite_status(application, fixture.patient_public_id))
        assert _blocked(identity_database, 2)
    finally:
        holder.rollback(); holder.close()
    first.join(30); second.join(30)
    assert not any(str(value).startswith("ERROR") for value in results.values()), results
    assert results == {"activation": 204, "invite": 409}, results
    assert [status for status, _ in _links(identity_database, fixture.patient_id)] == ["ACTIVE"]


def test_a_profile_update_racing_a_reception_invitation_never_deadlocks(identity_database, runtime_settings):
    """L36 row 3: the patient's own update holds the ACTIVE link (transaction guard, then FOR UPDATE) and wants the patient,
    while an invitation or relink request locks the patient and wants the link. Reception requests now refuse an ACTIVE link
    before taking any lock."""
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _invite_and_activate(identity_database, runtime_settings, fixture, delivery)
    patient = TestClient(application)
    patient.__enter__()
    try:
        context = _login(patient, PATIENT_EMAIL)
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        current = patient.get("/api/v2/patients/me")
        assert current.status_code == 200, current.text
        etag = current.headers["ETag"]
        results = {}
        holder = _hold(identity_database, "SELECT id FROM patient_account_links WHERE patient_id = :p FOR UPDATE", p=fixture.patient_id)
        try:
            first = _capture(results, "update", lambda: patient.patch(
                "/api/v2/patients/me", headers={**headers, "If-Match": etag},
                json={"email": PATIENT_EMAIL, "phone": "+39 02 1234567", "address": None}).status_code)
            assert _blocked(identity_database, 1)
            second = _capture(results, "invite", lambda: _invite_status(application, fixture.patient_public_id))
            third = _capture(results, "relink", lambda: _relink(application, fixture.patient_public_id).status_code)
            time.sleep(1.5)  # let any locking request queue (deadlock_timeout is 1 s)
        finally:
            holder.rollback(); holder.close()
        first.join(30); second.join(30); third.join(30)
    finally:
        patient.__exit__(None, None, None)
    assert not any(str(value).startswith("ERROR") for value in results.values()), results
    assert results == {"update": 200, "invite": 409, "relink": 409}, results


def test_a_revocation_that_finds_an_account_it_did_not_lock_asks_to_retry(identity_database, runtime_settings, monkeypatch):
    """L36 row 4: the revocation reads the live link without locks to know whether to lock the account first. If a first-time
    activation commits in between, the link now names an account the revocation did not lock (a login could add a session
    after its session sweep). It now refuses (409, nothing changed) and the retried revocation locks the account."""
    from app.v2.patients.service import PatientService

    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite_status(application, fixture.patient_public_id) == 202
    token = delivery.deliveries[-1].token
    read, release = threading.Event(), threading.Event()
    original = PatientService._live_link_ids

    def paused(db, scoped):
        found = original(db, scoped)
        read.set()
        release.wait(10)
        return found

    monkeypatch.setattr(PatientService, "_live_link_ids", staticmethod(paused))
    results = {}

    def revoke():
        with TestClient(application) as reception:
            return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                  headers=_reception(reception), json={"reason_code": "RACE"}).status_code

    thread = _capture(results, "revoke", revoke)
    assert read.wait(10)
    assert _redeem(application, token, PASSWORD).status_code == 204  # the activation commits in between
    release.set()
    thread.join(30)
    assert results == {"revoke": 409}, results
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == PATIENT_EMAIL))
    assert _links(identity_database, fixture.patient_id) == [("ACTIVE", user_id)]
    monkeypatch.setattr(PatientService, "_live_link_ids", staticmethod(original))
    assert revoke() == 200
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]
    assert _live_sessions(identity_database, user_id) == 0


# --- C04.2 security review L40 ---------------------------------------------------------------------------------------------


def test_relink_accepts_only_the_desk_identity_check_reason(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    refused = _relink(application, fixture.patient_public_id, reason="x")
    assert refused.status_code == 422 and refused.json()["code"] == "VALIDATION_ERROR"
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]
    assert _relink(application, fixture.patient_public_id).status_code == 202


def test_relink_is_refused_when_the_patient_email_is_not_the_account_mailbox(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    with identity_database.begin() as db:
        db.get(Patient, fixture.patient_id).email = "altra.casella@example.com"
    sent = len(delivery.deliveries)
    assert _relink(application, fixture.patient_public_id).status_code == 409
    assert len(delivery.deliveries) == sent
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id)]


def test_relink_redemption_is_refused_if_the_patient_email_changed_after_issue(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    with identity_database.begin() as db:
        db.get(Patient, fixture.patient_id).email = "altra.casella@example.com"
    refused = _redeem(application, token)
    assert refused.status_code == 409 and refused.json()["code"] == "INVALID_STATE_TRANSITION"
    with identity_database() as db:
        assert db.scalars(select(Invitation.status).order_by(Invitation.id.desc())).first() == "ISSUED"
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]


def test_a_relink_redemption_with_the_previous_password_changes_nothing(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    with identity_database() as db:
        before = db.execute(select(User.password_hash, User.credential_version, User.version).where(User.id == user_id)).one()
    refused = _redeem(application, token, PASSWORD)
    assert refused.status_code == 409 and refused.json()["code"] == "INVALID_STATE_TRANSITION"
    with identity_database() as db:
        assert db.execute(select(User.password_hash, User.credential_version, User.version).where(User.id == user_id)).one() == before
        assert db.scalars(select(Invitation.status).order_by(Invitation.id.desc())).first() == "ISSUED"
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", user_id)]
    assert _redeem(application, token).status_code == 204  # the same token still works with a new password


def test_a_reinvitation_racing_a_withdrawal_never_deadlocks(identity_database, runtime_settings):
    """L36 row 1, second partner: a re-invitation (patient -> link -> invitations) racing a withdrawal of the same pending
    invitation (invitations -> link). The invitation now locks the ISSUED invitations before the link, as every other path.
    Both Reception clients sign in before the hold: a login waits on the account row the other request's guard shares."""
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _invite_status(application, fixture.patient_public_id) == 202
    url = f"/api/v2/patients/{fixture.patient_public_id}"
    inviting, withdrawing = TestClient(application), TestClient(application)
    inviting.__enter__(); withdrawing.__enter__()
    try:
        invite_headers, revoke_headers = _reception(inviting), _reception(withdrawing)
        results = {}
        holder = _hold(identity_database, "SELECT id FROM patient_account_links WHERE patient_id = :p FOR UPDATE", p=fixture.patient_id)
        try:
            first = _capture(results, "invite", lambda: inviting.post(f"{url}/portal-invitations", headers=invite_headers,
                                                                       json={"reason_code": "PORTAL_REQUEST"}).status_code)
            assert _blocked(identity_database, 1)
            second = _capture(results, "revoke", lambda: withdrawing.post(f"{url}/portal-link/revoke", headers=revoke_headers,
                                                                           json={"reason_code": "RACE"}).status_code)
            assert _blocked(identity_database, 2)
        finally:
            holder.rollback(); holder.close()
        first.join(30); second.join(30)
    finally:
        inviting.__exit__(None, None, None); withdrawing.__exit__(None, None, None)
    assert not any(str(value).startswith("ERROR") for value in results.values()), results
    assert results == {"invite": 202, "revoke": 200}, results
    assert [status for status, _ in _links(identity_database, fixture.patient_id)] == ["REVOKED"]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Invitation).where(Invitation.status == "ISSUED")) == 0
