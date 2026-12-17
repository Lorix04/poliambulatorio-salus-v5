"""C04.3 S4: lock order of the portal-link paths (ADR-046 D7 revised). Real PostgreSQL (guarded test database).

Global order for every path that touches a patient's portal account:
    e-mail advisory lock -> users -> patient -> invitations -> link
The patient's own transactions take users (FOR SHARE, transaction guard) -> link -> patient, so the account row always comes
before the patient row. Before C04.3 the first-time activation locked patient -> account (by e-mail), the opposite of a relink
issue (account -> patient): a relink whose unlocked pre-check passed just before a first-time invitation was activated could
deadlock with it (S4, DB review L36 row 2). Deterministic interleavings use pauses inside the service plus held row locks.
Synthetic data only.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import threading
import time
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import OperationalError

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Invitation, User
from app.v2.identity.service import IdentityService
from app.v2.organization.models import Patient
from app.v2.patients.service import PatientService
from tests_v2.identity_support import PASSWORD
from tests_v2.test_c042_relink import (
    NEW_PASSWORD, _blocked, _capture, _hold, _links, _linked_then_revoked, _live_sessions, _patient_login, _reception, _redeem,
    _relink,
)
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _app, _login, _prepare


def _first_time_invite(application, patient_public_id):
    with TestClient(application) as reception:
        return reception.post(f"/api/v2/patients/{patient_public_id}/portal-invitations",
                              headers=_reception(reception), json={"reason_code": "PORTAL_REQUEST"})


def _event_count(factory, code):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def _users_with_email(factory, email):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(User).where(User.normalized_email == email.lower()))


def _no_errors(results):
    assert not any(str(value).startswith("ERROR") for value in results.values()), results


def test_s4_relink_whose_precheck_passed_never_deadlocks_with_a_first_time_activation(
        identity_database, runtime_settings, monkeypatch):
    """S4. The relink request passes its unlocked pre-check (no live link) and stops. Meanwhile Reception issues a first-time
    invitation and its activation starts. When both continue, the relink locks the account and the patient, the activation
    locks the account found by the patient's e-mail and the patient: they must queue, never deadlock (a deadlock is a 500)."""
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    checked, resume_relink = threading.Event(), threading.Event()
    in_activation, resume_activation = threading.Event(), threading.Event()
    original_blocks = PatientService._live_link_blocks
    original_lock_email = IdentityService.lock_email

    def paused_blocks(db, patient_public_id, organization_id, *, for_relink):
        answer = original_blocks(db, patient_public_id, organization_id, for_relink=for_relink)
        if for_relink:
            checked.set()
            resume_relink.wait(10)
        return answer

    def paused_lock_email(db, normalized_email):
        in_activation.set()
        resume_activation.wait(10)
        return original_lock_email(db, normalized_email)

    results = {}
    # The second Reception client signs in BEFORE the relink pauses: the paused transaction holds the Reception user row
    # FOR SHARE (transaction guard) and a login locks that row FOR UPDATE.
    desk = TestClient(application)
    desk.__enter__()
    desk_headers = _reception(desk)
    monkeypatch.setattr(PatientService, "_live_link_blocks", staticmethod(paused_blocks))
    relink = _capture(results, "relink", lambda: _relink(application, fixture.patient_public_id).status_code)
    assert checked.wait(10)
    try:  # its pre-check is not paused (for_relink=False)
        invited = desk.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations",
                            headers=desk_headers, json={"reason_code": "PORTAL_REQUEST"})
    finally:
        desk.__exit__(None, None, None)
    assert invited.status_code == 202, invited.text
    token = delivery.deliveries[-1].token
    monkeypatch.setattr(IdentityService, "lock_email", staticmethod(paused_lock_email))
    activation = _capture(results, "activation", lambda: _redeem(application, token, PASSWORD).status_code)
    assert in_activation.wait(10)
    resume_relink.set()
    time.sleep(1.5)  # the relink runs (or queues behind the activation); deadlock_timeout is 1 s
    resume_activation.set()
    relink.join(30); activation.join(30)
    _no_errors(results)
    # The relink meets the first-time invitation under lock and refuses it; the activation finds the e-mail already used by
    # the previous account and refuses the token. Nothing is half-done.
    assert results == {"relink": 409, "activation": 400}, results
    assert _links(identity_database, fixture.patient_id) == [("REVOKED", user_id), ("PENDING", None)]
    assert _event_count(identity_database, "PATIENT_ACCOUNT_LINK_RELINK_ISSUED") == 0
    assert _users_with_email(identity_database, PATIENT_EMAIL) == 1


def test_a_first_time_activation_rechecks_the_patient_email_under_the_patient_lock(
        identity_database, runtime_settings, monkeypatch):
    """C04.3 lock order: the activation reads the patient's e-mail before locking the account and the patient. If Reception
    changes the e-mail in between, the activation must notice it under the patient lock and change nothing (409), never
    create an account for the old address. A second attempt uses the current e-mail."""
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _first_time_invite(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    original_lock_email = IdentityService.lock_email
    calls, edits = [], []
    changed_email = "paziente.nuova.casella@example.com"

    def change_then_lock(db, normalized_email):
        calls.append(normalized_email)
        if len(calls) == 1:
            other = identity_database()
            try:
                other.execute(text("SET lock_timeout = '500ms'"))
                other.execute(update(Patient).where(Patient.id == fixture.patient_id)
                              .values(email=changed_email, version=Patient.version + 1))
                other.commit()
                edits.append("committed")
            except OperationalError:  # before C04.3 the patient row is already locked here: Reception's edit must wait
                other.rollback()
                edits.append("blocked")
            finally:
                other.close()
        return original_lock_email(db, normalized_email)

    monkeypatch.setattr(IdentityService, "lock_email", staticmethod(change_then_lock))
    first = _redeem(application, token, PASSWORD)
    assert edits == ["committed"], edits  # Reception's e-mail change ran while the activation was under way
    assert first.status_code == 409, first.text
    assert _users_with_email(identity_database, PATIENT_EMAIL) == 0
    assert _users_with_email(identity_database, changed_email) == 0
    with identity_database() as db:
        assert db.scalar(select(Invitation.status).where(Invitation.token_hash.is_not(None)).order_by(Invitation.id.desc())) == "ISSUED"
    second = _redeem(application, token, PASSWORD)
    assert second.status_code == 204, second.text
    assert _users_with_email(identity_database, changed_email) == 1
    assert _users_with_email(identity_database, PATIENT_EMAIL) == 0


def test_an_invitation_whose_link_turned_active_never_deadlocks_with_the_patients_own_update(
        identity_database, runtime_settings, monkeypatch):
    """Sibling window of S4. A re-invitation passes its unlocked pre-check (first-time invitation pending) and stops; the
    invitation is then activated, the patient signs in and updates the profile (link locked, patient wanted). The
    invitation must not lock the patient and then wait for the link: it rechecks the link under the patient lock (every
    move to ACTIVE takes the patient lock first) and refuses."""
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _first_time_invite(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    checked, resume_invite = threading.Event(), threading.Event()
    holding, resume_update = threading.Event(), threading.Event()
    original_blocks = PatientService._live_link_blocks
    original_active_link = PatientService.active_link

    def paused_blocks(db, patient_public_id, organization_id, *, for_relink):
        answer = original_blocks(db, patient_public_id, organization_id, for_relink=for_relink)
        if not for_relink and not checked.is_set():
            checked.set()
            resume_invite.wait(10)
        return answer

    def paused_active_link(self, db, principal):         # installed after the only read: the next call is the update
        link = original_active_link(self, db, principal)
        holding.set()
        resume_update.wait(10)
        return link

    results = {}
    monkeypatch.setattr(PatientService, "_live_link_blocks", staticmethod(paused_blocks))
    invite = _capture(results, "invite", lambda: _first_time_invite(application, fixture.patient_public_id).status_code)
    assert checked.wait(10)
    assert _redeem(application, token, PASSWORD).status_code == 204
    patient = TestClient(application)
    patient.__enter__()
    try:
        context = _login(patient, PATIENT_EMAIL)
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        current = patient.get("/api/v2/patients/me")
        assert current.status_code == 200, current.text
        monkeypatch.setattr(PatientService, "active_link", paused_active_link)
        update = _capture(results, "update", lambda: patient.patch(
            "/api/v2/patients/me", headers={**headers, "If-Match": current.headers["ETag"]},
            json={"email": PATIENT_EMAIL, "phone": "+39 02 7654321", "address": None}).status_code)
        assert holding.wait(10)
        resume_invite.set()
        time.sleep(1.5)  # the invitation runs (or queues behind the update); deadlock_timeout is 1 s
        resume_update.set()
        invite.join(30); update.join(30)
    finally:
        patient.__exit__(None, None, None)
    _no_errors(results)
    assert results == {"invite": 409, "update": 200}, results
    assert [status for status, _ in _links(identity_database, fixture.patient_id)] == ["ACTIVE"]


# --- concurrent RELINK operations on real PostgreSQL (several interleavings each) ----------------------------------------


def _two(first, second):
    barrier = Barrier(2)

    def wrap(call):
        def run():
            barrier.wait()
            return call()
        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.submit(wrap(first)), pool.submit(wrap(second))
        return a.result(), b.result()


def _pending_invitations(factory, patient_id):
    with factory() as db:
        return list(db.scalars(text(
            "SELECT i.status FROM invitations i JOIN patient_account_links l ON l.id = i.patient_account_link_id "
            "WHERE l.patient_id = :p AND i.status = 'ISSUED'"), {"p": patient_id}))


def test_a_reissue_racing_a_relink_redemption_has_one_coherent_outcome(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    for round_ in range(4):
        statuses = [status for status, _ in _links(identity_database, fixture.patient_id)]
        if "ACTIVE" in statuses:
            with TestClient(application) as reception:
                assert reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                      headers=_reception(reception), json={"reason_code": "RACE"}).status_code == 200
        assert _relink(application, fixture.patient_public_id).status_code == 202
        token = delivery.deliveries[-1].token
        password = f"Nuova password sicura 21{round_:02d}"
        redemption, reissue = _two(lambda: _redeem(application, token, password).status_code,
                                   lambda: _relink(application, fixture.patient_public_id).status_code)
        assert (redemption, reissue) in {(204, 409), (400, 202)}, (round_, redemption, reissue)
        links = _links(identity_database, fixture.patient_id)
        live = [status for status, _ in links if status in ("PENDING", "ACTIVE")]
        assert live == (["ACTIVE"] if redemption == 204 else ["PENDING"]), (round_, links)
        assert all(account == user_id for _, account in links)
        issued = _pending_invitations(identity_database, fixture.patient_id)
        assert len(issued) == (0 if redemption == 204 else 1), (round_, issued)


def test_a_reissue_racing_a_withdrawal_ends_in_one_coherent_state(identity_database, runtime_settings):
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    for round_ in range(4):
        if not any(status == "PENDING" for status, _ in _links(identity_database, fixture.patient_id)):
            assert _relink(application, fixture.patient_public_id).status_code == 202

        def withdraw():
            with TestClient(application) as reception:
                return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                      headers=_reception(reception), json={"reason_code": "RACE"}).status_code

        withdrawal, reissue = _two(withdraw, lambda: _relink(application, fixture.patient_public_id).status_code)
        assert withdrawal in {200, 404} and reissue in {202, 409}, (round_, withdrawal, reissue)
        links = _links(identity_database, fixture.patient_id)
        live = [status for status, _ in links if status in ("PENDING", "ACTIVE")]
        assert live in ([], ["PENDING"]), (round_, links)
        issued = _pending_invitations(identity_database, fixture.patient_id)
        assert len(issued) == len(live), (round_, issued, links)  # a live token only on a pending link
        assert "ACTIVE" not in [status for status, _ in links]
        assert _live_sessions(identity_database, user_id) == 0


def test_after_any_relink_race_the_account_reaches_the_portal_only_through_an_active_link(identity_database, runtime_settings):
    """No illegitimate access: whatever the interleaving of redemption, reissue and withdrawal, a patient login succeeds only
    when the link of the account is ACTIVE, and the audit records exactly one RELINKED event per successful redemption."""
    fixture, delivery, application, user_id = _linked_then_revoked(identity_database, runtime_settings)
    assert _relink(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token

    def withdraw():
        with TestClient(application) as reception:
            return reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                  headers=_reception(reception), json={"reason_code": "RACE"}).status_code

    barrier = Barrier(3)

    def at_once(call):
        barrier.wait()
        return call()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(at_once, call) for call in (
            lambda: _redeem(application, token, NEW_PASSWORD).status_code,
            lambda: _relink(application, fixture.patient_public_id).status_code,
            withdraw,
        )]
        outcomes = [future.result() for future in futures]
    assert all(isinstance(value, int) and value < 500 for value in outcomes), outcomes
    statuses = [status for status, _ in _links(identity_database, fixture.patient_id)]
    active = statuses.count("ACTIVE")
    assert active <= 1 and statuses.count("PENDING") + active <= 1, statuses
    # audit integrity: one RELINKED event per successful redemption (a later withdrawal may have revoked that link again)
    assert _event_count(identity_database, "PATIENT_ACCOUNT_LINK_RELINKED") == (1 if outcomes[0] == 204 else 0), outcomes
    if active:
        assert outcomes[0] == 204, (outcomes, statuses)
    with TestClient(application) as client:
        login = _patient_login(client, NEW_PASSWORD if outcomes[0] == 204 else PASSWORD)
        assert login.status_code == (200 if active else 403), (outcomes, statuses, login.status_code)
    if not active:
        assert _live_sessions(identity_database, user_id) == 0


# --- C04.3 DB review F1: withdrawal of a first-time invitation --------------------------------------------------------
# revoke() locked `links JOIN patients FOR UPDATE` (both tables) after the ISSUED invitations: invitations -> link ->
# patient, the reverse of the invitation and of the first-time activation (patient -> invitations -> link). The tests
# queue both requests behind a held invitation lock, so when it is released the withdrawal takes the invitations first.

ISSUED_INVITATIONS = ("SELECT i.id FROM invitations i JOIN patient_account_links l ON l.id = i.patient_account_link_id "
                      "WHERE l.patient_id = :p AND i.status = 'ISSUED' FOR UPDATE OF i")


def test_a_withdrawal_racing_a_reinvitation_never_deadlocks(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    application = _app(runtime_settings, InMemoryIdentityDelivery())
    assert _first_time_invite(application, fixture.patient_public_id).status_code == 202
    url = f"/api/v2/patients/{fixture.patient_public_id}"
    withdrawing, inviting = TestClient(application), TestClient(application)
    withdrawing.__enter__(); inviting.__enter__()
    try:
        revoke_headers, invite_headers = _reception(withdrawing), _reception(inviting)
        results = {}
        holder = _hold(identity_database, ISSUED_INVITATIONS, p=fixture.patient_id)
        try:
            first = _capture(results, "revoke", lambda: withdrawing.post(f"{url}/portal-link/revoke", headers=revoke_headers,
                                                                          json={"reason_code": "RACE"}).status_code)
            assert _blocked(identity_database, 1)
            second = _capture(results, "invite", lambda: inviting.post(f"{url}/portal-invitations", headers=invite_headers,
                                                                        json={"reason_code": "PORTAL_REQUEST"}).status_code)
            assert _blocked(identity_database, 2)
        finally:
            holder.rollback(); holder.close()
        first.join(30); second.join(30)
    finally:
        withdrawing.__exit__(None, None, None); inviting.__exit__(None, None, None)
    _no_errors(results)
    # either order is coherent: withdrawn then a new invitation (200, 202), or reinvited then withdrawn (200 on the same link)
    assert results["revoke"] == 200 and results["invite"] in (202, 409), results
    assert results["invite"] != 500 and results["revoke"] != 500, results


def test_a_withdrawal_racing_a_first_time_activation_never_deadlocks(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    assert _first_time_invite(application, fixture.patient_public_id).status_code == 202
    token = delivery.deliveries[-1].token
    url = f"/api/v2/patients/{fixture.patient_public_id}"
    withdrawing, activating = TestClient(application), TestClient(application)
    withdrawing.__enter__(); activating.__enter__()
    try:
        revoke_headers = _reception(withdrawing)
        results = {}
        holder = _hold(identity_database, ISSUED_INVITATIONS, p=fixture.patient_id)
        try:
            first = _capture(results, "revoke", lambda: withdrawing.post(f"{url}/portal-link/revoke", headers=revoke_headers,
                                                                          json={"reason_code": "RACE"}).status_code)
            assert _blocked(identity_database, 1)
            second = _capture(results, "activation", lambda: activating.post(
                "/api/v2/auth/invitations/activate", headers=ORIGIN, json={"token": token, "new_password": NEW_PASSWORD}).status_code)
            assert _blocked(identity_database, 2)
        finally:
            holder.rollback(); holder.close()
        first.join(30); second.join(30)
    finally:
        withdrawing.__exit__(None, None, None); activating.__exit__(None, None, None)
    _no_errors(results)
    assert results in ({"revoke": 200, "activation": 400}, {"revoke": 409, "activation": 204}), results
    users = _users_with_email(identity_database, PATIENT_EMAIL)
    assert users == (1 if results["activation"] == 204 else 0)
