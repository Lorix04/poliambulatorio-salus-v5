"""Lotto 3 B6: session regressions around the SEC-03 throttle change (no C02 auth-UX scope).

Guards behaviour that must survive the throttle fix and was not yet asserted end-to-end:
- a lockout throttles new logins only: it never revokes or blocks the account's existing sessions (availability);
- disabling / suspending an account rejects its existing session cookie on the next API call;
- a role reassignment alone (without the explicit revoke endpoint) ends the session bound to the old assignment;
- logout revokes the session for every later API call.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.models import UserRole
from app.v2.organization.models import Organization
from tests_v2.identity_support import NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.test_authorization import ORIGIN, app, login

WRONG = "Password errata abbastanza lunga"


def _wrong(client: TestClient, email: str, context: str):
    return client.post("/api/v2/auth/login", headers=ORIGIN,
                       json={"email": email, "password": WRONG, "account_context": context})


def test_lockout_does_not_revoke_or_block_existing_sessions(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="paziente@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(app(runtime_settings)) as client:
        assert login(client, "paziente@example.com").status_code == 200
        cookie = client.cookies.get("salus_session")
    with TestClient(app(runtime_settings)) as attacker:
        assert [_wrong(attacker, "paziente@example.com", "PATIENT").status_code for _ in range(6)] == [401] * 4 + [429] * 2
        locked = attacker.post("/api/v2/auth/login", headers=ORIGIN,
                               json={"email": "paziente@example.com", "password": PASSWORD, "account_context": "PATIENT"})
        assert locked.status_code == 429
    with TestClient(app(runtime_settings)) as owner:
        owner.cookies.set("salus_session", cookie)
        assert owner.get("/api/v2/auth/session").status_code == 200


@pytest.mark.parametrize("status", ["SUSPENDED", "DISABLED", "LOCKED"])
def test_status_change_rejects_the_existing_session(identity_database, runtime_settings, status: str) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    grant_portal_link(identity_database, create_user(identity_database, email="paziente@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(app(runtime_settings)) as client:
        assert login(client, "paziente@example.com").status_code == 200
        cookie = client.cookies.get("salus_session")
        client.cookies.clear()
        admin = login(client, "admin@example.com").json()["data"]
        target = next(row for row in client.get("/api/v2/admin/users").json()["items"] if row["email"] == "paziente@example.com")
        etag = client.get(f"/api/v2/admin/users/{target['public_id']}").headers["etag"]
        changed = client.patch(
            f"/api/v2/admin/users/{target['public_id']}/status",
            headers={**ORIGIN, "X-CSRF-Token": admin["csrf_token"], "If-Match": etag},
            json={"status": status, "reason_code": "L3_B6"},
        )
        assert changed.status_code == 200
    with TestClient(app(runtime_settings)) as stale:
        stale.cookies.set("salus_session", cookie)
        assert stale.get("/api/v2/auth/session").status_code == 401
        relogin = stale.post("/api/v2/auth/login", headers=ORIGIN,
                             json={"email": "paziente@example.com", "password": PASSWORD, "account_context": "PATIENT"})
        assert relogin.status_code == 401 and relogin.json()["code"] == "UNAUTHENTICATED"


def test_role_reassignment_alone_ends_the_session_of_the_old_assignment(identity_database, runtime_settings) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(identity_database, email="target.staff@example.com", roles=("DOCTOR",))
    with identity_database.begin() as db:
        organization = Organization(code="L3B6", name="L3 B6", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(organization)
        db.flush()
        db.scalar(select(UserRole).where(UserRole.user_id == target_id)).organization_id = organization.id
        organization_public_id = organization.public_id
    with TestClient(app(runtime_settings)) as client:
        assert login(client, "target.staff@example.com").status_code == 200
        cookie = client.cookies.get("salus_session")
        client.cookies.clear()
        admin = login(client, "admin@example.com").json()["data"]
        target = next(row for row in client.get("/api/v2/admin/users").json()["items"] if row["email"] == "target.staff@example.com")
        etag = client.get(f"/api/v2/admin/users/{target['public_id']}").headers["etag"]
        assigned = client.post(
            f"/api/v2/admin/users/{target['public_id']}/roles",
            headers={**ORIGIN, "X-CSRF-Token": admin["csrf_token"], "If-Match": etag},
            json={"role_code": "NURSE", "organization_public_id": str(organization_public_id), "reason_code": "L3_B6"},
        )
        assert assigned.status_code == 201
    with TestClient(app(runtime_settings)) as stale:
        stale.cookies.set("salus_session", cookie)
        assert stale.get("/api/v2/auth/session").status_code == 401
        fresh = login(stale, "target.staff@example.com")
        assert fresh.status_code == 200
        assert fresh.json()["data"]["active_role"]["role_code"] == "NURSE"


def test_logout_revokes_the_session_for_later_api_calls(identity_database, runtime_settings) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="paziente@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(app(runtime_settings)) as client:
        session = login(client, "paziente@example.com").json()["data"]
        cookie = client.cookies.get("salus_session")
        assert client.post("/api/v2/auth/logout", headers={**ORIGIN, "X-CSRF-Token": session["csrf_token"]}).status_code == 204
    with TestClient(app(runtime_settings)) as stale:
        stale.cookies.set("salus_session", cookie)
        assert stale.get("/api/v2/auth/session").status_code == 401
        assert stale.get("/api/v2/patients/me/access-log").status_code == 401
