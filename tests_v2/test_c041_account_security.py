"""C04.1 F09: own password change and own sessions, shared by the 7 roles («Sicurezza account»).

POST /auth/password/change, GET /auth/sessions, DELETE /auth/sessions/{public_id}, POST /auth/sessions/revoke-others.
Own account only (no capability, like the MFA factor endpoints), application sessions only, CSRF + origin on mutations,
recent authentication (10 min) for the password change, throttle on a wrong current password, audit without secrets.
Synthetic data only.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Session as IdentitySession, User
from tests_v2.identity_support import PASSWORD, complete_mfa_for_tests, create_user, grant_portal_link
from tests_v2.mfa_support import StepClock, mutation_headers
from tests_v2.test_identity_api import ORIGIN, identity_app

NEW = "Una nuova frase segreta 2027"
ROLES = ("PATIENT", "RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN")
CONTEXT = {"PATIENT": "PATIENT", "SYSADMIN": "ADMINISTRATION"}
SESSION_FIELDS = {"public_id", "created_at", "last_seen_at", "idle_expires_at", "absolute_expires_at", "current",
                  "mfa_pending"}


def _account(factory, role="PATIENT", email=None):
    email = email or f"c041.{role.lower()}@example.com"
    user_id = create_user(factory, email=email, roles=(role,))
    if role == "PATIENT":
        grant_portal_link(factory, user_id)
    return email


def _sign_in(client, email, role="PATIENT", password=PASSWORD):
    response = complete_mfa_for_tests(client, client.post("/api/v2/auth/login", headers=ORIGIN, json={
        "email": email, "password": password, "account_context": CONTEXT.get(role, "STAFF")}))
    assert response.status_code == 200, response.text
    return response.json()["data"]["csrf_token"]


def _change(client, csrf, current=PASSWORD, new=NEW):
    return client.post("/api/v2/auth/password/change", headers=mutation_headers(csrf),
                       json={"current_password": current, "new_password": new})


def _audit(factory, code, reason=None):
    with factory() as db:
        query = select(AuditEvent).where(AuditEvent.event_code == code)
        rows = db.scalars(query).all()
    return [row for row in rows if reason is None or (row.metadata_json or {}).get("reason_code") == reason]


@pytest.mark.parametrize("role", ROLES)
def test_every_role_changes_its_own_password_and_the_other_sessions_end(identity_database, runtime_settings, role):
    email = _account(identity_database, role)
    delivery = InMemoryIdentityDelivery()
    app = identity_app(runtime_settings, delivery=delivery)
    with TestClient(app) as client, TestClient(app) as other:
        _sign_in(other, email, role)
        csrf = _sign_in(client, email, role)
        old_cookie = client.cookies.get("salus_session")
        assert client.post("/api/v2/auth/password-recovery", headers=ORIGIN, json={"email": email}).status_code == 202
        changed = _change(client, csrf)
        assert changed.status_code == 200, changed.text
        data = changed.json()["data"]
        assert data["csrf_token"] != csrf and data["mfa_state"] == "SATISFIED"
        assert client.cookies.get("salus_session") != old_cookie  # the current session was rotated
        assert client.get("/api/v2/auth/session").status_code == 200
        assert other.get("/api/v2/auth/session").status_code == 401  # every other session ended
        # the next mutation works with the NEW CSRF token, not with the old one
        assert client.get("/api/v2/auth/sessions").json()["data"]["items"][0]["current"] is True
        assert client.post("/api/v2/auth/sessions/revoke-others", headers=mutation_headers(csrf)).status_code == 403
        assert client.post("/api/v2/auth/sessions/revoke-others",
                           headers=mutation_headers(data["csrf_token"])).status_code == 200
        stale = TestClient(app)
        stale.cookies.set("salus_session", old_cookie)
        assert stale.get("/api/v2/auth/session").status_code == 401
        # a reset token issued before the change is dead
        reset = client.post("/api/v2/auth/password-reset", headers=ORIGIN,
                            json={"token": delivery.deliveries[0].token, "new_password": "Ancora un'altra frase 2028"})
        assert reset.status_code == 400
    with TestClient(app) as fresh:
        old = fresh.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": email, "password": PASSWORD, "account_context": CONTEXT.get(role, "STAFF")})
        assert old.status_code == 401
        _sign_in(fresh, email, role, NEW)
    changed_events = _audit(identity_database, "PASSWORD_CHANGED")
    assert len(changed_events) == 1 and changed_events[0].outcome == "SUCCESS"
    revoked = _audit(identity_database, "SESSION_REVOKED", "PASSWORD_CHANGED")
    assert [event.metadata_json["session_count"] for event in revoked] == [1]
    with identity_database() as db:
        assert db.scalar(select(User.credential_version).where(User.email == email)) == 2
        dump = " ".join(str(row.metadata_json) for row in db.scalars(select(AuditEvent)))
    assert PASSWORD not in dump and NEW not in dump


def test_wrong_current_password_is_refused_and_throttled(identity_database, runtime_settings):
    email = _account(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        csrf = _sign_in(client, email)
        statuses = [_change(client, csrf, current="Password sbagliata ma lunga") for _ in range(5)]
        assert [r.status_code for r in statuses[:4]] == [422] * 4
        assert statuses[0].json()["code"] == "CURRENT_PASSWORD_INVALID"
        assert statuses[4].status_code == 429
        assert client.get("/api/v2/auth/session").status_code == 401  # the budget ends the session that tried
    assert len(_audit(identity_database, "PASSWORD_CHANGE_FAILED")) == 5
    assert len(_audit(identity_database, "AUTH_THROTTLE_ACTIVATED")) == 1
    with TestClient(identity_app(runtime_settings)) as client:  # the password itself never changed
        _sign_in(client, email)


def test_policy_same_password_csrf_and_recent_authentication(identity_database, runtime_settings):
    email = _account(identity_database)
    clock = StepClock()
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        csrf = _sign_in(client, email)
        assert _change(client, csrf, new="troppo corta").json()["code"] == "VALIDATION_ERROR"
        same = _change(client, csrf, new=PASSWORD)
        assert same.status_code == 409 and same.json()["code"] == "INVALID_STATE_TRANSITION"
        no_csrf = client.post("/api/v2/auth/password/change", headers=ORIGIN,
                              json={"current_password": PASSWORD, "new_password": NEW})
        assert no_csrf.status_code == 403
        extra = client.post("/api/v2/auth/password/change", headers=mutation_headers(csrf),
                            json={"current_password": PASSWORD, "new_password": NEW, "user_id": 1})
        assert extra.status_code == 422
        clock.advance(minutes=11)
        stale = _change(client, csrf)
        assert stale.status_code == 403 and stale.json()["code"] == "REAUTHENTICATION_REQUIRED"
    assert _audit(identity_database, "PASSWORD_CHANGED") == []


def test_a_pending_mfa_session_reaches_neither_endpoint(identity_database, runtime_settings):
    email = _account(identity_database, "DOCTOR")
    with TestClient(identity_app(runtime_settings)) as client:
        pending = client.post("/api/v2/auth/login", headers=ORIGIN,
                              json={"email": email, "password": PASSWORD, "account_context": "STAFF"})
        csrf = pending.json()["data"]["csrf_token"]
        assert _change(client, csrf).status_code == 401
        assert client.get("/api/v2/auth/sessions").status_code == 401


def test_own_sessions_are_listed_minimally_and_revoked_one_by_one(identity_database, runtime_settings):
    email = _account(identity_database)
    stranger = _account(identity_database, email="c041.stranger.patient@example.com")
    app = identity_app(runtime_settings)
    with TestClient(app) as client, TestClient(app) as phone, TestClient(app) as foreign:
        _sign_in(phone, email)
        csrf = _sign_in(client, email)
        foreign_csrf = _sign_in(foreign, stranger)
        listed = client.get("/api/v2/auth/sessions")
        assert listed.status_code == 200
        items = listed.json()["data"]["items"]
        assert len(items) == 2 and all(set(item) == SESSION_FIELDS for item in items)
        assert sorted(item["current"] for item in items) == [False, True]
        other_id = next(item["public_id"] for item in items if not item["current"])
        current_id = next(item["public_id"] for item in items if item["current"])
        # another account cannot see or end these sessions
        assert other_id not in {i["public_id"] for i in foreign.get("/api/v2/auth/sessions").json()["data"]["items"]}
        assert foreign.delete(f"/api/v2/auth/sessions/{other_id}", headers=mutation_headers(foreign_csrf)).status_code == 404
        assert phone.get("/api/v2/auth/session").status_code == 200
        # the current session is ended through logout, not here
        own = client.delete(f"/api/v2/auth/sessions/{current_id}", headers=mutation_headers(csrf))
        assert own.status_code == 409
        assert client.delete(f"/api/v2/auth/sessions/{other_id}", headers=ORIGIN).status_code == 403  # CSRF
        ended = client.delete(f"/api/v2/auth/sessions/{other_id}", headers=mutation_headers(csrf))
        assert ended.status_code == 204
        assert phone.get("/api/v2/auth/session").status_code == 401
        assert client.delete(f"/api/v2/auth/sessions/{other_id}", headers=mutation_headers(csrf)).status_code == 404
        assert [i["current"] for i in client.get("/api/v2/auth/sessions").json()["data"]["items"]] == [True]
        assert foreign.get("/api/v2/auth/session").status_code == 200
    events = _audit(identity_database, "SESSION_REVOKED", "OWNER_REVOKED")
    assert len(events) == 1 and events[0].metadata_json["session_count"] == 1


def test_revoke_all_other_sessions_keeps_the_current_one(identity_database, runtime_settings):
    email = _account(identity_database, "RECEPTION")
    app = identity_app(runtime_settings)
    with TestClient(app) as client, TestClient(app) as a, TestClient(app) as b:
        _sign_in(a, email, "RECEPTION")
        _sign_in(b, email, "RECEPTION")
        csrf = _sign_in(client, email, "RECEPTION")
        response = client.post("/api/v2/auth/sessions/revoke-others", headers=mutation_headers(csrf))
        assert response.status_code == 200 and response.json()["data"] == {"revoked_count": 2}
        assert a.get("/api/v2/auth/session").status_code == 401 and b.get("/api/v2/auth/session").status_code == 401
        assert client.get("/api/v2/auth/session").status_code == 200
        again = client.post("/api/v2/auth/sessions/revoke-others", headers=mutation_headers(csrf))
        assert again.json()["data"] == {"revoked_count": 0}
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(IdentitySession).where(IdentitySession.revoked_at.is_(None))) == 1
    assert [e.metadata_json["session_count"] for e in _audit(identity_database, "SESSION_REVOKED", "OWNER_REVOKED_OTHERS")] == [2]
