"""C04.1 F34 (PAT-SEC-01, ADR-003, IDN-INV-01): the PATIENT role is usable only with an ACTIVE portal link.

Every path that completes an authentication (password login, second factor, verified alternative login) and every
authenticated request re-checks the link. The denial after verified credentials is the dedicated 403
PORTAL_ACCESS_UNAVAILABLE; a wrong password stays the generic 401 (no enumeration). A live session whose link stops being
ACTIVE is revoked (401 SESSION_REVOKED, audit reason PATIENT_LINK_NOT_ACTIVE). Nothing is deleted. Synthetic data only.
"""

from __future__ import annotations

import threading

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.identity.models import AuditEvent, AuthThrottle, Session as IdentitySession, UserRole
from app.v2.patients.models import PatientAccountLink
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.mfa_support import StepClock, code_at, mutation_headers, seed_active_totp
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_f32_projections import ORIGIN, application, login as staff_login

EMAIL = "c041.patient@example.com"
WRONG = "Password sbagliata ma lunga"


def _portal_user(factory, fixture, email=EMAIL, *, link_status="ACTIVE"):
    user_id = create_user(factory, email=email, roles=("PATIENT",))
    with factory.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = fixture.organization_id
        if link_status:
            db.add(PatientAccountLink(
                patient_id=fixture.patient_id, user_id=user_id, status=link_status, created_at=NOW,
                created_by=fixture.principal.user_id, activated_at=NOW,
                revoked_at=NOW if link_status == "REVOKED" else None,
            ))
    return user_id


def _login(client, email=EMAIL, password=PASSWORD):
    return client.post("/api/v2/auth/login", headers=ORIGIN,
                       json={"email": email, "password": password, "account_context": "PATIENT"})


def _revoke_link_in_db(factory, user_id) -> None:
    """Simulates a link that stopped being ACTIVE without its sessions being revoked (a race or an older revocation)."""
    with factory.begin() as db:
        db.execute(update(PatientAccountLink).where(PatientAccountLink.user_id == user_id)
                   .values(status="REVOKED", revoked_at=NOW))


def _audit(factory, code, reason=None):
    with factory() as db:
        query = select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code)
        if reason is not None:
            query = query.where(AuditEvent.metadata_json["reason_code"].astext == reason)
        return db.scalar(query)


def _live_sessions(factory, user_id):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(IdentitySession).where(
            IdentitySession.user_id == user_id, IdentitySession.revoked_at.is_(None)))


def test_revoked_or_missing_link_is_refused_after_the_password_with_a_dedicated_code(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    revoked = _portal_user(identity_database, fixture, link_status="REVOKED")
    unlinked = _portal_user(identity_database, fixture, "c041.unlinked@example.com", link_status=None)
    with TestClient(application(runtime_settings)) as client:
        for email, user_id in ((EMAIL, revoked), ("c041.unlinked@example.com", unlinked)):
            denied = _login(client, email)
            assert denied.status_code == 403, denied.text
            assert denied.json()["code"] == "PORTAL_ACCESS_UNAVAILABLE"
            assert client.get("/api/v2/auth/session").status_code == 401
            assert _live_sessions(identity_database, user_id) == 0
        # a wrong password never reveals the link state
        wrong = _login(client, EMAIL, WRONG)
        assert wrong.status_code == 401 and wrong.json()["code"] == "UNAUTHENTICATED"
    assert _audit(identity_database, "LOGIN_FAILED", "PATIENT_LINK_NOT_ACTIVE") == 2
    assert _audit(identity_database, "LOGIN_SUCCESS") == 0


def test_the_denial_neither_counts_against_nor_resets_the_password_throttle(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture, link_status="REVOKED")
    with TestClient(application(runtime_settings)) as client:
        assert [_login(client, password=WRONG).status_code for _ in range(2)] == [401, 401]
        with identity_database() as db:
            before = db.scalar(select(AuthThrottle.attempt_count))
        assert _login(client).status_code == 403
        with identity_database() as db:
            assert db.scalar(select(AuthThrottle.attempt_count)) == before == 2


def test_an_active_link_still_signs_in(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture)
    with TestClient(application(runtime_settings)) as client:
        response = _login(client)
        assert response.status_code == 200 and response.json()["data"]["mfa_state"] == "SATISFIED"
        assert client.get("/api/v2/patients/me").status_code == 200


def test_a_live_session_loses_every_patient_surface_when_the_link_stops_being_active(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    user_id = _portal_user(identity_database, fixture)
    with TestClient(application(runtime_settings)) as client:
        csrf = _login(client).json()["data"]["csrf_token"]
        assert client.get("/api/v2/notifications?page=1&page_size=1").status_code == 200
        _revoke_link_in_db(identity_database, user_id)
        first = client.get("/api/v2/notifications?page=1&page_size=1")
        assert first.status_code == 401 and first.json()["code"] == "SESSION_REVOKED"
        for path in ("/api/v2/auth/session", "/api/v2/patients/me", "/api/v2/appointments?page=1&page_size=1",
                     "/api/v2/reports?page=1&page_size=1", "/api/v2/patients/me/access-log?page=1&page_size=1",
                     "/api/v2/notifications?state=UNREAD&page=1&page_size=1"):
            assert client.get(path).status_code == 401, path
        write = client.post("/api/v2/notifications/read-all", headers=mutation_headers(csrf))
        assert write.status_code == 401
    assert _live_sessions(identity_database, user_id) == 0
    assert _audit(identity_database, "SESSION_REVOKED", "PATIENT_LINK_NOT_ACTIVE") == 1
    with identity_database() as db:  # nothing deleted: the historical link stays
        assert db.scalar(select(PatientAccountLink.status).where(PatientAccountLink.user_id == user_id)) == "REVOKED"


def test_second_factor_completion_is_refused_without_an_active_link_and_burns_the_code(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    user_id = _portal_user(identity_database, fixture)
    secret = seed_active_totp(identity_database, runtime_settings, EMAIL)
    clock = StepClock()
    code = code_at(secret, clock.now())
    with TestClient(application(runtime_settings, clock)) as client:
        pending = _login(client)
        assert pending.status_code == 200 and pending.json()["data"]["mfa_state"] == "CHALLENGE"
        _revoke_link_in_db(identity_database, user_id)
        csrf = pending.json()["data"]["csrf_token"]
        denied = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": code})
        assert denied.status_code == 403 and denied.json()["code"] == "PORTAL_ACCESS_UNAVAILABLE"
        assert client.get("/api/v2/auth/session").status_code == 401
    assert _live_sessions(identity_database, user_id) == 0
    assert _audit(identity_database, "LOGIN_SUCCESS") == 0
    assert _audit(identity_database, "LOGIN_FAILED", "PATIENT_LINK_NOT_ACTIVE") == 1
    with identity_database.begin() as db:  # re-link: the consumed TOTP step must stay consumed (no replay)
        db.execute(update(PatientAccountLink).where(PatientAccountLink.user_id == user_id)
                   .values(status="ACTIVE", revoked_at=None))
    with TestClient(application(runtime_settings, clock)) as client:
        csrf = _login(client).json()["data"]["csrf_token"]
        replay = client.post("/api/v2/auth/mfa/verify", headers=mutation_headers(csrf), json={"method": "TOTP", "code": code})
        assert replay.status_code == 401 and replay.json()["code"] == "MFA_CODE_INVALID"


def test_verified_alternative_login_is_refused_without_an_active_link(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture, link_status="REVOKED")
    secret = seed_active_totp(identity_database, runtime_settings, EMAIL)
    clock = StepClock()
    with TestClient(application(runtime_settings, clock)) as client:
        denied = client.post("/api/v2/auth/login/verified", headers=ORIGIN, json={
            "email": EMAIL, "password": PASSWORD, "account_context": "PATIENT", "method": "TOTP",
            "code": code_at(secret, clock.now())})
        assert denied.status_code == 403 and denied.json()["code"] == "PORTAL_ACCESS_UNAVAILABLE"
        assert client.get("/api/v2/auth/session").status_code == 401
    assert _audit(identity_database, "LOGIN_SUCCESS") == 0


def test_reception_revocation_racing_patient_requests_never_errors_and_ends_access(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    user_id = _portal_user(identity_database, fixture)
    app = application(runtime_settings)
    with TestClient(app) as patient, TestClient(app) as reception:
        assert _login(patient).status_code == 200
        staff = staff_login(reception, "reception.scheduling@example.com")
        statuses: list[int] = []
        stop = threading.Event()

        def hammer():
            while not stop.is_set():
                for path in ("/api/v2/patients/me", "/api/v2/notifications?page=1&page_size=1"):
                    statuses.append(patient.get(path).status_code)

        worker = threading.Thread(target=hammer)
        worker.start()
        try:
            revoked = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
                                     headers={**ORIGIN, "X-CSRF-Token": staff["csrf_token"]},
                                     json={"reason_code": "REQUESTED"})
        finally:
            stop.set()
            worker.join(timeout=30)
        assert revoked.status_code == 200, revoked.text
        assert set(statuses) <= {200, 401}, statuses
        assert patient.get("/api/v2/patients/me").status_code == 401
        assert _login(patient).status_code == 403
    assert _live_sessions(identity_database, user_id) == 0
