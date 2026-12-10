"""C04.1 security review (K42) fixes: C041-S1 lock order and C041-S3/S4 in-flight revoked session.

S1: the own-account operations lock users -> current session -> other sessions; the Reception portal-link revocation
locked link -> sessions in no order. A password change racing a revocation could deadlock (40P01 -> 500). The revocation
now locks the account row first (users -> invitations -> link -> sessions, compatible with the transaction guard's
users -> link) and every multi-session FOR UPDATE is ordered by id.
S3/S4: a session revoked while its request is in flight is answered 401 SESSION_REVOKED (not 409, which the UI shows as
«choose another password»), for the password change and both session revocations. Synthetic data only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, update
from sqlalchemy.engine import Engine

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import SessionRevokedError
from app.v2.identity.models import Session as IdentitySession
from tests_v2.identity_support import NOW, PASSWORD, create_user
from tests_v2.mfa_support import mutation_headers
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c041_portal_link import _login, _portal_user
from tests_v2.test_f32_projections import ORIGIN, application, login as staff_login
from tests_v2.test_identity_api import identity_app


def _statements(run):
    captured: list[str] = []

    def listener(conn, cursor, statement, parameters, context, executemany):
        captured.append(" ".join(statement.split()))

    event.listen(Engine, "before_cursor_execute", listener)
    try:
        result = run()
    finally:
        event.remove(Engine, "before_cursor_execute", listener)
    return result, captured


def _first(statements, *needles, start=0):
    return next(i for i, sql in enumerate(statements) if i >= start and all(needle in sql for needle in needles))


def test_s1_the_portal_link_revocation_locks_the_account_first_and_the_sessions_in_order(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture)
    app = application(runtime_settings)
    with TestClient(app) as patient, TestClient(app) as reception:
        assert _login(patient).status_code == 200
        with TestClient(app) as second:
            assert _login(second).status_code == 200  # a second live session of the same account
        staff = staff_login(reception, "reception.scheduling@example.com")
        response, statements = _statements(lambda: reception.post(
            f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke",
            headers={**ORIGIN, "X-CSRF-Token": staff["csrf_token"]}, json={"reason_code": "REQUESTED"}))
        assert response.status_code == 200, response.text
    # the revocation's own statements (the Reception's authentication runs first and locks its own rows)
    link = _first(statements, "FROM patient_account_links JOIN patients_v2", "FOR UPDATE")
    sessions = _first(statements, "FROM sessions", "FOR UPDATE", start=link)
    assert any("SELECT users.id FROM users" in sql and "FOR UPDATE" in sql for sql in statements[:link])
    assert "ORDER BY sessions.id" in statements[sessions]


def test_s1_the_own_account_operations_lock_the_other_sessions_in_order(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    _portal_user(identity_database, fixture)
    app = application(runtime_settings)
    with TestClient(app) as client, TestClient(app) as other:
        assert _login(other).status_code == 200
        csrf = _login(client).json()["data"]["csrf_token"]
        response, statements = _statements(lambda: client.post("/api/v2/auth/sessions/revoke-others",
                                                               headers=mutation_headers(csrf)))
        assert response.status_code == 200, response.text
    others = [sql for sql in statements if "FROM sessions" in sql and "FOR UPDATE" in sql and "sessions.id !=" in sql]
    assert others and all("ORDER BY sessions.id" in sql for sql in others)


@pytest.mark.parametrize("operation", ["change_password", "revoke_session", "revoke_other_sessions"])
def test_s3_a_session_revoked_in_flight_is_session_revoked(identity_database, runtime_settings, operation):
    fixture = build_scheduling_fixture(identity_database)
    user_id = _portal_user(identity_database, fixture)
    app = application(runtime_settings)
    with TestClient(app) as client:
        assert _login(client).status_code == 200
        raw_token = client.cookies.get("salus_session")
        identity, account, factory = app.state.identity_service, app.state.account_security, app.state.session_factory
        with factory() as db:
            authenticated = identity.authenticate(db, raw_token=raw_token, touch=False)
        # the revocation commits after the request authenticated and before the operation locks the session
        with identity_database.begin() as db:
            db.execute(update(IdentitySession).where(IdentitySession.user_id == user_id).values(revoked_at=NOW))
        kwargs = {"authenticated": authenticated, "client_host": None, "request_id": None}
        with factory() as db, pytest.raises(SessionRevokedError):
            if operation == "change_password":
                account.change_password(db, current_password=PASSWORD, new_password="Una nuova frase segreta 2027", **kwargs)
            elif operation == "revoke_session":
                account.revoke_session(db, public_id=authenticated.session.public_id, **kwargs)
            else:
                account.revoke_other_sessions(db, **kwargs)


def test_f2_1_the_reset_redeem_locks_the_account_before_the_token(identity_database, runtime_settings):
    """C04.1 review C041-F2-1: the password change (users -> session -> ISSUED tokens) and the recovery request
    (users -> ISSUED tokens) lock the account first; the reset redeem locked token -> users, so a change racing a redeem of
    the same account could deadlock (40P01 -> 500). The redeem now locks the account first and re-reads the token."""
    email = "c041.reset@example.com"
    create_user(identity_database, email=email, roles=("RECEPTION",))
    delivery = InMemoryIdentityDelivery()
    app = identity_app(runtime_settings, delivery=delivery)
    with TestClient(app) as client:
        assert client.post("/api/v2/auth/password-recovery", headers=ORIGIN, json={"email": email}).status_code == 202
        token = delivery.deliveries[0].token
        response, statements = _statements(lambda: client.post("/api/v2/auth/password-reset", headers=ORIGIN,
                                                               json={"token": token, "new_password": "Una frase di ripristino 2028"}))
        assert response.status_code in (200, 204), response.text
        again = client.post("/api/v2/auth/password-reset", headers=ORIGIN,
                            json={"token": token, "new_password": "Un'altra frase di ripristino 2028"})
        assert again.status_code == 400  # single use is unchanged
    user_lock = _first(statements, "FROM users", "FOR UPDATE")
    token_lock = _first(statements, "FROM password_reset_tokens", "FOR UPDATE")
    assert user_lock < token_lock, statements
