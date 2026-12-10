"""C02.1 / C02-EXT-02 — the session token and the CSRF token are regenerated when a pending session becomes SATISFIED.

External review: ADR-042 kept the pending session's token and CSRF unchanged on completion (deferred as C02-BL-03); the
user did not approve the deferral. Every completion path rotates both in the transaction that completes the session:
TOTP, recovery code and passkey challenge; first enrolment by TOTP or passkey. Login and the verified alternative login
already create a new session row (and F9 ends the presented one). A factor change in an application session is not an
authentication-level change (no rotation) - it ends the OTHER sessions instead (ADR-042 D8).
"""

from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.errors import UnauthenticatedError
from app.v2.identity.mfa_crypto import hash_recovery_code, mfa_keys
from app.v2.identity.models import AuditEvent, MfaFactor, MfaRecoveryCode, Session, User
from app.v2.identity.security import digest_secret
from tests_v2.identity_support import NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, code_at, mutation_headers, raw_login, seed_active_totp
from tests_v2.test_identity_api import ORIGIN, identity_app
from tests_v2.webauthn_support import SoftAuthenticator

DOCTOR = "doctor.rotation@example.com"
PATIENT = "patient.rotation@example.com"
MFA = "/api/v2/auth/mfa"
COOKIE = "salus_session"
RECOVERY = "ROTA-TION-CODE-0001"


def _seed_recovery_code(identity_database, settings, email: str, code: str = RECOVERY) -> None:
    with identity_database.begin() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=hash_recovery_code(mfa_keys(settings).recovery_key, code),
                               created_at=NOW))


def _live_sessions(identity_database, email: str) -> list[Session]:
    with identity_database() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        return list(db.scalars(select(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None))))


def _replay(app, token: str) -> TestClient:
    """A separate client presenting an explicit cookie value (TestClient would otherwise follow Set-Cookie)."""
    client = TestClient(app)
    client.cookies.set(COOKIE, token)
    return client


def _assert_rotated(app, client, pending_token, pending_csrf, completed, identity_database, email) -> tuple[str, str]:
    """Shared assertions: new cookie and CSRF, old ones rejected, new ones accepted, one live session."""
    new_token, new_csrf = client.cookies.get(COOKIE), completed["csrf_token"]
    assert completed["mfa_state"] == "SATISFIED"
    assert new_token and new_token != pending_token
    assert new_csrf and new_csrf != pending_csrf
    with _replay(app, pending_token) as old:
        assert old.get("/api/v2/auth/session").status_code == 401            # old cookie: no session at all
        assert old.post("/api/v2/auth/logout", headers=mutation_headers(pending_csrf)).status_code == 401
    refreshed = client.get("/api/v2/auth/session")                             # refresh: same new CSRF, full session
    assert refreshed.status_code == 200 and refreshed.json()["data"]["csrf_token"] == new_csrf
    assert refreshed.json()["data"]["capabilities"]
    stale_csrf = client.post(f"{MFA}/totp/enroll", headers=mutation_headers(pending_csrf), json={})
    assert (stale_csrf.status_code, stale_csrf.json()["code"]) == (403, "INVALID_CSRF")  # new cookie + old CSRF
    (live,) = _live_sessions(identity_database, email)                         # no duplicate usable session
    assert live.token_hash == digest_secret(new_token) and live.csrf_token == new_csrf and live.mfa_state == "SATISFIED"
    return new_token, new_csrf


@pytest.mark.parametrize("method", ["TOTP", "RECOVERY_CODE"])
def test_code_challenge_completion_rotates_token_and_csrf(identity_database, runtime_settings, method) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    _seed_recovery_code(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
        code = code_at(secret, clock.now()) if method == "TOTP" else RECOVERY
        done = client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]), json={"method": method, "code": code})
        assert done.status_code == 200, done.text
        assert any(h.startswith(f"{COOKIE}=") for h in done.headers.get_list("set-cookie"))
        _, new_csrf = _assert_rotated(app, client, pending_token, pending["csrf_token"], done.json()["data"],
                                      identity_database, DOCTOR)
        regenerated = client.post(f"{MFA}/recovery-codes", headers=mutation_headers(new_csrf), json={})
        assert regenerated.status_code == 201, regenerated.text                # new cookie + new CSRF: application works
        assert client.post("/api/v2/auth/logout", headers=mutation_headers(new_csrf)).status_code == 204
        assert client.get("/api/v2/auth/session").status_code == 401
    assert _live_sessions(identity_database, DOCTOR) == []


def test_passkey_challenge_completion_rotates_token_and_csrf(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    authenticator = SoftAuthenticator()
    with TestClient(app) as client:  # first login: ENROLLMENT completed by a passkey registration
        pending = raw_login(client, DOCTOR).json()["data"]
        assert pending["mfa_state"] == "ENROLLMENT"
        pending_token = client.cookies.get(COOKIE)
        options = client.post(f"{MFA}/webauthn/registration/options", headers=mutation_headers(pending["csrf_token"]), json={})
        registered = client.post(f"{MFA}/webauthn/registration/verify", headers=mutation_headers(pending["csrf_token"]),
                                 json={"credential": authenticator.create(options.json()["data"]["public_key"])})
        assert registered.status_code == 200, registered.text
        _, new_csrf = _assert_rotated(app, client, pending_token, pending["csrf_token"],
                                      registered.json()["data"]["session"], identity_database, DOCTOR)
        assert client.post("/api/v2/auth/logout", headers=mutation_headers(new_csrf)).status_code == 204
    clock.advance(seconds=30)
    with TestClient(app) as client:  # next login: CHALLENGE completed by a passkey assertion
        pending = raw_login(client, DOCTOR).json()["data"]
        assert pending["mfa_state"] == "CHALLENGE"
        pending_token = client.cookies.get(COOKIE)
        options = client.post(f"{MFA}/webauthn/authentication/options", headers=mutation_headers(pending["csrf_token"]), json={})
        verified = client.post(f"{MFA}/webauthn/authentication/verify", headers=mutation_headers(pending["csrf_token"]),
                               json={"credential": authenticator.get(options.json()["data"]["public_key"])})
        assert verified.status_code == 200, verified.text
        _assert_rotated(app, client, pending_token, pending["csrf_token"], verified.json()["data"], identity_database, DOCTOR)


def test_first_totp_enrolment_rotates_token_and_csrf(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        assert pending["mfa_state"] == "ENROLLMENT"
        pending_token = client.cookies.get(COOKIE)
        enrolment = client.post(f"{MFA}/totp/enroll", headers=mutation_headers(pending["csrf_token"]), json={}).json()["data"]
        confirmed = client.post(f"{MFA}/totp/confirm", headers=mutation_headers(pending["csrf_token"]), json={
            "factor_public_id": enrolment["factor_public_id"], "code": code_at(enrolment["secret"], clock.now())})
        assert confirmed.status_code == 200, confirmed.text
        assert len(confirmed.json()["data"]["recovery_codes"]) == 10
        _assert_rotated(app, client, pending_token, pending["csrf_token"], confirmed.json()["data"]["session"],
                        identity_database, DOCTOR)


def test_a_factor_added_in_an_application_session_is_not_a_level_change(identity_database, runtime_settings) -> None:
    # Patient: optional MFA, SATISFIED by the password. Adding a factor does not authenticate this session more strongly,
    # so its token and CSRF stay (the security page keeps working); the OTHER sessions are ended (ADR-042 D8).
    grant_portal_link(identity_database, create_user(identity_database, email=PATIENT, roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = raw_login(client, PATIENT).json()["data"]["csrf_token"]
        token = client.cookies.get(COOKIE)
        enrolment = client.post(f"{MFA}/totp/enroll", headers=mutation_headers(csrf), json={}).json()["data"]
        confirmed = client.post(f"{MFA}/totp/confirm", headers=mutation_headers(csrf), json={
            "factor_public_id": enrolment["factor_public_id"], "code": code_at(enrolment["secret"], clock.now())})
        assert confirmed.status_code == 200, confirmed.text
        assert confirmed.json()["data"]["session"]["csrf_token"] == csrf and client.cookies.get(COOKIE) == token


def test_a_lost_completion_response_leaves_no_usable_old_token(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
        assert client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                           json={"method": "TOTP", "code": code_at(secret, clock.now())}).status_code == 200
    clock.advance(seconds=30)
    with _replay(app, pending_token) as lost:  # the browser never received Set-Cookie: it retries with the old token
        retry = lost.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                          json={"method": "TOTP", "code": code_at(secret, clock.now())})
        assert retry.status_code == 401
        assert raw_login(lost, DOCTOR).json()["data"]["mfa_state"] == "CHALLENGE"  # a new login is the way back
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "LOGIN_SUCCESS")) == 1


def test_rotated_session_keeps_the_normal_expiry(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        clock.advance(minutes=5)
        done = client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                           json={"method": "TOTP", "code": code_at(secret, clock.now())}).json()["data"]
        (live,) = _live_sessions(identity_database, DOCTOR)
        assert live.mfa_verified_at == clock.now()
        assert (live.idle_expires_at - clock.now()).total_seconds() == 30 * 60
        assert (live.absolute_expires_at - clock.now()).total_seconds() == 8 * 3600
        assert done["idle_expires_at"] == live.idle_expires_at.isoformat()
        clock.advance(minutes=31)
        expired = client.get("/api/v2/auth/session")
        assert (expired.status_code, expired.json()["code"]) == (401, "SESSION_EXPIRED")


def test_completion_is_audited_on_the_same_session_without_token_material(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
        done = client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                           json={"method": "TOTP", "code": code_at(secret, clock.now())}).json()["data"]
        new_token = client.cookies.get(COOKIE)
    (live,) = _live_sessions(identity_database, DOCTOR)
    with identity_database() as db:
        events = db.scalars(select(AuditEvent).order_by(AuditEvent.id)).all()
    by_code = {e.event_code: e for e in events}
    assert by_code["MFA_CHALLENGE_STARTED"].actor_session_id == live.id  # continuity: one logical session
    assert by_code["MFA_CHALLENGE_SUCCEEDED"].actor_session_id == live.id
    assert by_code["LOGIN_SUCCESS"].actor_session_id == live.id
    dumped = repr([(e.metadata_json, e.request_id) for e in events])
    for secret_value in (pending_token, new_token, pending["csrf_token"], done["csrf_token"]):
        assert secret_value not in dumped


def test_concurrent_completions_yield_exactly_one_usable_session(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    _seed_recovery_code(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
    bodies = [{"method": "TOTP", "code": code_at(secret, clock.now())}, {"method": "RECOVERY_CODE", "code": RECOVERY}]
    barrier, results = threading.Barrier(2), [None, None]
    racers = [_replay(app, pending_token) for _ in range(2)]

    def complete(index: int) -> None:
        barrier.wait()
        response = racers[index].post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]), json=bodies[index])
        results[index] = (response.status_code, response.cookies.get(COOKIE), response.json())

    with racers[0], racers[1]:
        threads = [threading.Thread(target=complete, args=(i,)) for i in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
    # The loser always fails on the token check (the digest comparison precedes any state check): 401, never 409
    # (security review C021-SR-09), and it spends nothing - a losing recovery code stays usable.
    assert sorted(result[0] for result in results) == [200, 401], results
    winner_index = next(index for index, result in enumerate(results) if result[0] == 200)
    winner = results[winner_index]
    (live,) = _live_sessions(identity_database, DOCTOR)
    assert live.token_hash == digest_secret(winner[1]) and live.csrf_token == winner[2]["data"]["csrf_token"]
    with _replay(app, pending_token) as old:
        assert old.get("/api/v2/auth/session").status_code == 401
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "LOGIN_SUCCESS")) == 1
        used = db.scalar(select(func.count()).select_from(MfaRecoveryCode).where(MfaRecoveryCode.used_at.is_not(None)))
    assert used == (1 if bodies[winner_index]["method"] == "RECOVERY_CODE" else 0)


def test_a_request_authenticated_with_the_pending_token_cannot_act_after_completion(identity_database, runtime_settings) -> None:
    # Race window: a request authenticated with the pending token, then the completion (rotation) commits, then the
    # request takes the session lock. The locked row is now SATISFIED; it must not act on it with the old token.
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
        identity, mfa = app.state.identity_service, app.state.mfa_service
        # ONE database session, as in a request: the service's locked re-read refreshes the very object the stale
        # authentication returned, so a check against that object's token_hash would wrongly pass.
        with app.state.session_factory() as db:
            stale = identity.authenticate(db, raw_token=pending_token, touch=False, allow_pending=True)
            assert client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                               json={"method": "TOTP", "code": code_at(secret, clock.now())}).status_code == 200
            with pytest.raises(UnauthenticatedError):
                mfa.enroll_totp(db, authenticated=stale, label=None)
            with pytest.raises(UnauthenticatedError):
                mfa.webauthn_registration_options(db, authenticated=stale)
    assert len(_live_sessions(identity_database, DOCTOR)) == 1
    with identity_database() as db:  # the stale request created nothing
        assert db.scalar(select(func.count()).select_from(MfaFactor).where(MfaFactor.status == "PENDING")) == 0


def test_a_logout_authenticated_with_the_pending_token_is_rejected_after_completion(identity_database, runtime_settings) -> None:
    # Security review C021-SR-06: logout was the one pending-capable mutation without the token check. In the same race
    # window it ended the rotated SATISFIED session with the OLD cookie; the old cookie must be rejected instead.
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]
        pending_token = client.cookies.get(COOKIE)
        identity = app.state.identity_service
        with app.state.session_factory() as db:  # one database session, as in a request (see the test above)
            stale = identity.authenticate(db, raw_token=pending_token, touch=False, allow_pending=True)
            assert client.post(f"{MFA}/verify", headers=mutation_headers(pending["csrf_token"]),
                               json={"method": "TOTP", "code": code_at(secret, clock.now())}).status_code == 200
            with pytest.raises(UnauthenticatedError):
                identity.logout(db, authenticated=stale, request_id=None, client_host=None)
        assert client.get("/api/v2/auth/session").status_code == 200  # the completed session is untouched
    assert len(_live_sessions(identity_database, DOCTOR)) == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "LOGOUT")) == 0


def test_alternative_login_issues_a_new_session_and_ends_the_presented_one(identity_database, runtime_settings) -> None:
    create_user(identity_database, email=DOCTOR, roles=("DOCTOR",))
    secret = seed_active_totp(identity_database, runtime_settings, DOCTOR)
    clock = StepClock()
    app = identity_app(runtime_settings, clock=clock)
    with TestClient(app) as client:
        pending = raw_login(client, DOCTOR).json()["data"]  # the browser still presents a pending session
        pending_token = client.cookies.get(COOKIE)
        clock.advance(seconds=30)
        done = client.post("/api/v2/auth/login/verified", headers=ORIGIN, json={
            "email": DOCTOR, "password": PASSWORD, "account_context": "STAFF", "method": "TOTP",
            "code": code_at(secret, clock.now())})
        assert done.status_code == 200, done.text
        _assert_rotated(app, client, pending_token, pending["csrf_token"], done.json()["data"], identity_database, DOCTOR)
