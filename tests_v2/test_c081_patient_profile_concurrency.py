"""C08.1 (C08-Q12): simultaneous saves of the own profile, and a save against a revocation or a relink of the portal access.

Every transaction of a patient opens with the guard of identity/service.py (account and ACTIVE portal link FOR SHARE). A save that
then asked the same link FOR UPDATE deadlocked with another save in the same state: 500 for one of the two. The patient row alone
orders the writers: the second save reads the new version and is a 412. Real PostgreSQL; the order is fixed by barriers placed
between the application's own statements and by pg_blocking_pids. Synthetic data only.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Patient
from app.v2.patients.service import PatientService
from app.v2.shared import lock_wait
from tests_v2.identity_support import PASSWORD
from tests_v2.test_c042_relink import _links, _linked_then_revoked, _reception, _redeem, _relink
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _app, _invite_and_activate, _login, _prepare

ME = "/api/v2/patients/me"


class Portal:
    """The patient's own account in as many real sessions as needed (one TestClient per session)."""

    def __init__(self, factory, settings):
        self.factory, self.fixture = factory, _prepare(factory)
        self.application = _invite_and_activate(factory, settings, self.fixture, InMemoryIdentityDelivery())

    def session(self):
        client = TestClient(self.application, raise_server_exceptions=False)
        csrf = _login(client, PATIENT_EMAIL)["csrf_token"]
        return client, csrf, client.get(ME).headers["etag"]

    def save(self, client, csrf, etag, phone):
        with TestClient(self.application, raise_server_exceptions=False) as other:     # its own connection, the same session cookie
            other.cookies.update(client.cookies)
            return other.patch(ME, headers={**ORIGIN, "X-CSRF-Token": csrf, "If-Match": etag}, json={"phone": phone})

    def row(self):
        with self.factory() as db:
            patient = db.get(Patient, self.fixture.patient_id)
            return patient.phone, patient.version

    def updates(self):
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PATIENT_UPDATED"))


@pytest.fixture
def portal(identity_database, runtime_settings):
    return Portal(identity_database, runtime_settings)


def _meet_after_the_guard(monkeypatch):
    """Both requests are authenticated, then both transactions open: each holds the account and the link FOR SHARE before
    either goes on. (The first meeting is needed by one shared session, whose row the authentication of a request locks.)"""
    original, authenticated, guarded = PatientService.active_link, Barrier(2), Barrier(2)

    def together(self, db, principal, **options):
        authenticated.wait(timeout=10)
        db.connection()                     # fires the guard
        guarded.wait(timeout=10)
        return original(self, db, principal, **options)
    monkeypatch.setattr(PatientService, "active_link", together)


@pytest.mark.parametrize("sessions", ["same-session", "two-sessions"])
def test_two_simultaneous_saves_one_wins_and_the_other_is_told(portal, monkeypatch, sessions):
    one = portal.session()
    two = one if sessions == "same-session" else portal.session()
    assert one[2] == two[2]
    before = portal.row()
    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        _meet_after_the_guard(patch)
        answers = [f.result(timeout=20) for f in (pool.submit(portal.save, *one, "+39 1"), pool.submit(portal.save, *two, "+39 2"))]
    assert sorted(a.status_code for a in answers) == [200, 412], [a.text for a in answers]
    winner, loser = sorted(answers, key=lambda a: a.status_code)
    assert loser.json()["code"] == "PRECONDITION_FAILED"
    # what is stored is the save that was answered 200, once: nothing of the other one, no second attempt by the server
    assert portal.row() == (winner.json()["data"]["phone"], before[1] + 1) and portal.updates() == 1
    current = one[0].get(ME)
    assert current.headers["etag"] == winner.headers["etag"] != one[2]
    # the refused save is repeated only by a person who has read the new version
    assert portal.save(*two[:2], current.headers["etag"], "+39 3").status_code == 200
    assert portal.row() == ("+39 3", before[1] + 2)


def test_repeated_simultaneous_saves_never_fail_and_lose_nothing(portal):
    client, csrf, _ = portal.session()
    for n in range(25):
        etag, barrier, version = client.get(ME).headers["etag"], Barrier(2), portal.row()[1]

        def save(index):
            barrier.wait(timeout=10)
            return portal.save(client, csrf, etag, f"+39 {n} {index}")
        with ThreadPoolExecutor(max_workers=2) as pool:
            answers = list(pool.map(save, range(2)))
        assert sorted(a.status_code for a in answers) == [200, 412], (n, [a.text for a in answers])
        assert portal.row() == (next(a for a in answers if a.status_code == 200).json()["data"]["phone"], version + 1)


def test_a_save_that_waits_too_long_is_refused_with_nothing_registered(portal, monkeypatch):
    """Q05: the wait for the row ends at the limit with 409 LOCK_WAIT_TIMEOUT."""
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", 300)
    session, before = portal.session(), portal.row()
    with portal.factory() as db, db.begin():
        db.execute(select(Patient.id).where(Patient.id == portal.fixture.patient_id).with_for_update())
        answer = portal.save(*session, "+39 9")
    assert (answer.status_code, answer.json()["code"]) == (409, "LOCK_WAIT_TIMEOUT"), answer.text
    assert portal.row() == before and portal.updates() == 0
    assert portal.save(*session, "+39 9").status_code == 200       # the same version is still current


def _pause_inside_the_save(monkeypatch, factory):
    """The save has written and stops before its commit."""
    written, go, seen = Event(), Event(), {}
    original = AuditWriter.append

    def append(self, db, **values):
        result = original(self, db, **values)
        if values["event_code"] == "PATIENT_UPDATED" and not written.is_set():
            seen["pid"] = db.scalar(text("SELECT pg_backend_pid()")); written.set()
            assert go.wait(15)
        return result
    monkeypatch.setattr(AuditWriter, "append", append)
    return written, go, seen


def test_a_save_that_starts_before_the_commit_of_another_waits_and_reads_its_version(portal, monkeypatch):
    """The wait on the patient row, fixed in order: the first save has written and not committed when the second one arrives."""
    one, two, before = portal.session(), portal.session(), portal.row()
    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        written, go, seen = _pause_inside_the_save(patch, portal.factory)
        first = pool.submit(portal.save, *one, "+39 8")
        assert written.wait(10)
        second = pool.submit(portal.save, *two, "+39 9")
        try:
            assert _wait_for_lock_wait(portal.factory, seen["pid"])
        finally:
            go.set()
        answers = first.result(timeout=15), second.result(timeout=15)
    assert [answer.status_code for answer in answers] == [200, 412], [answer.text for answer in answers]
    assert portal.row() == ("+39 8", before[1] + 1) and portal.updates() == 1


def _revoke(portal, desk, headers):
    return desk.post(f"/api/v2/patients/{portal.fixture.patient_public_id}/portal-link/revoke", headers=headers, json={"reason_code": "RACE"})


def test_a_revocation_waits_for_the_save_in_progress_and_then_ends_the_access(portal, monkeypatch):
    session = portal.session()
    with TestClient(portal.application, raise_server_exceptions=False) as desk, ThreadPoolExecutor(max_workers=2) as pool:
        headers = _reception(desk)
        with monkeypatch.context() as patch:
            written, go, seen = _pause_inside_the_save(patch, portal.factory)
            saving = pool.submit(portal.save, *session, "+39 4")
            assert written.wait(10)
            revoking = pool.submit(_revoke, portal, desk, headers)
            try:
                assert _wait_for_lock_wait(portal.factory, seen["pid"])
            finally:
                go.set()
            assert (saving.result(timeout=15).status_code, revoking.result(timeout=15).status_code) == (200, 200)
    assert portal.row()[0] == "+39 4" and _links(portal.factory, portal.fixture.patient_id)[-1][0] == "REVOKED"
    assert portal.save(*session, "+39 5").status_code == 401 and portal.row()[0] == "+39 4"


def test_a_save_that_meets_a_revocation_in_progress_writes_nothing(portal, monkeypatch):
    session, before = portal.session(), portal.row()
    written, go, seen, original = Event(), Event(), {}, PatientService._audit

    def audit(self, db, principal, event_code, *rest, **more):
        original(self, db, principal, event_code, *rest, **more)
        if event_code == "PATIENT_ACCOUNT_LINK_REVOKED":
            seen["pid"] = db.scalar(text("SELECT pg_backend_pid()")); written.set()
            assert go.wait(15)
    with TestClient(portal.application, raise_server_exceptions=False) as desk, ThreadPoolExecutor(max_workers=2) as pool:
        headers = _reception(desk)
        monkeypatch.setattr(PatientService, "_audit", audit)
        revoking = pool.submit(_revoke, portal, desk, headers)
        assert written.wait(10)
        saving = pool.submit(portal.save, *session, "+39 6")
        try:
            assert _wait_for_lock_wait(portal.factory, seen["pid"])
        finally:
            go.set()
        assert revoking.result(timeout=15).status_code == 200
        refused = saving.result(timeout=15)
    assert refused.status_code in (401, 403), refused.text
    assert portal.row() == before and portal.updates() == 0


def test_a_relink_asked_during_a_save_is_refused_at_once_and_the_save_stays(portal, monkeypatch):
    """The access is active, so there is nothing to link again: the desk is told so without waiting for the patient's row."""
    session = portal.session()
    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=2) as pool:
        written, go, _ = _pause_inside_the_save(patch, portal.factory)
        saving = pool.submit(portal.save, *session, "+39 7")
        assert written.wait(10)
        try:
            refused = pool.submit(_relink, portal.application, portal.fixture.patient_public_id).result(timeout=4)      # below the 5 s limit
            assert not saving.done()
        finally:
            go.set()
        assert (refused.status_code, refused.json()["code"]) == (409, "INVALID_STATE_TRANSITION"), refused.text
        assert saving.result(timeout=15).status_code == 200
    assert portal.row()[0] == "+39 7" and _links(portal.factory, portal.fixture.patient_id)[-1][0] == "ACTIVE"


def test_repeated_cycles_of_relink_redemption_and_saves_against_a_revocation_never_fail(identity_database, runtime_settings):
    """Relink and redemption, then two saves and a revocation in free order: every answer is a documented one, and what was answered 200 is stored."""
    fixture, delivery, application, _ = _linked_then_revoked(identity_database, runtime_settings)
    portal = Portal.__new__(Portal)
    portal.factory, portal.fixture, portal.application = identity_database, fixture, application
    for n in range(6):
        assert _relink(application, fixture.patient_public_id).status_code == 202
        password = f"Nuova password sicura 31{n:02d}"
        assert _redeem(application, delivery.deliveries[-1].token, password).status_code == 204
        client = TestClient(application, raise_server_exceptions=False)
        answer = client.post("/api/v2/auth/login", headers=ORIGIN, json={"email": PATIENT_EMAIL, "password": password, "account_context": "PATIENT"})
        assert answer.status_code == 200, answer.text
        csrf, etag, barrier = answer.json()["data"]["csrf_token"], client.get(ME).headers["etag"], Barrier(3)
        with TestClient(application, raise_server_exceptions=False) as desk, ThreadPoolExecutor(max_workers=3) as pool:
            headers = _reception(desk)

            def save(index):
                barrier.wait(timeout=10)
                return portal.save(client, csrf, etag, f"+39 {n} {index}")

            def revoke():
                barrier.wait(timeout=10)
                return _revoke(portal, desk, headers)
            saves, revoked = [pool.submit(save, i) for i in range(2)], pool.submit(revoke)
            assert revoked.result(timeout=20).status_code == 200
            answers = [f.result(timeout=20) for f in saves]
        codes = sorted(a.status_code for a in answers)
        assert set(codes) <= {200, 401, 403, 412} and codes.count(200) <= 1, (n, [a.text for a in answers])
        for stored in (a for a in answers if a.status_code == 200):
            assert portal.row()[0] == stored.json()["data"]["phone"]
        assert _links(identity_database, fixture.patient_id)[-1][0] == "REVOKED"


def test_a_withdrawal_whose_invitation_was_activated_meanwhile_never_deadlocks_with_a_save(identity_database, runtime_settings, monkeypatch):
    """Sibling window: the withdrawal reads a PENDING link, without an account to lock first, and stops. The invitation is activated,
    the patient signs in and saves (link FOR SHARE, patient row wanted). The withdrawal must not hold the patient row and then ask the
    link: it looks at the link again under the patient row (every move to ACTIVE takes that row first) and refuses."""
    fixture, delivery = _prepare(identity_database), InMemoryIdentityDelivery()
    application = _app(runtime_settings, delivery)
    portal = Portal.__new__(Portal)
    portal.factory, portal.fixture, portal.application = identity_database, fixture, application
    with TestClient(application, raise_server_exceptions=False) as desk, ThreadPoolExecutor(max_workers=2) as pool:
        headers = _reception(desk)
        assert desk.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers,
                         json={"reason_code": "PORTAL_REQUEST"}).status_code == 202
        read, resume, holding, go, seen = Event(), Event(), Event(), Event(), {}
        ids, own = PatientService._live_link_ids, PatientService.active_link

        def paused_ids(*args, **kwargs):
            answer = ids(*args, **kwargs)
            if not read.is_set():
                read.set(); assert resume.wait(20)
            return answer

        def paused_link(self, db, principal, **options):
            link = own(self, db, principal, **options)
            if not holding.is_set():
                seen["pid"] = db.scalar(text("SELECT pg_backend_pid()")); holding.set(); assert go.wait(15)
            return link
        monkeypatch.setattr(PatientService, "_live_link_ids", staticmethod(paused_ids))
        withdrawal = pool.submit(_revoke, portal, desk, headers)
        assert read.wait(10)
        assert _redeem(application, delivery.deliveries[-1].token, PASSWORD).status_code == 204
        session = portal.session()
        monkeypatch.setattr(PatientService, "active_link", paused_link)
        saving = pool.submit(portal.save, *session, "+39 7")
        assert holding.wait(10)
        resume.set()
        waited = _wait_for_lock_wait(identity_database, seen["pid"], timeout=2)     # only a withdrawal that asks for the link waits here
        go.set()
        assert (saving.result(timeout=20).status_code, withdrawal.result(timeout=20).status_code) == (200, 409)
        assert not waited
    assert portal.row()[0] == "+39 7" and _links(identity_database, fixture.patient_id)[-1][0] == "ACTIVE"
