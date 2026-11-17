"""Adversarial final-gate checks between authentication and protected command."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.models import Permission, Session, User, UserRole
from app.v2.organization.models import Location, Organization
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_authorization import ORIGIN, app, login


@pytest.mark.parametrize("change", [
    "assignment_expiry", "valid_from_future", "idle_expiry", "absolute_expiry",
    "organization_scope", "location_scope", "capability", "revoked",
    "historical", "suspended",
])
def test_command_revalidates_binding_after_authorization(
    identity_database, runtime_settings, monkeypatch, change,
):
    actor_id = create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(identity_database, email="target@example.com")

    class AdvancingClock:
        instant = NOW

        def now(self):
            return self.instant

    application = app(runtime_settings)
    clock = AdvancingClock()
    application.state.identity_service.clock = clock
    application.state.authorization_service.clock = clock
    application.state.clock = clock
    with identity_database() as db:
        target_public_id = db.get(User, target_id).public_id

    with TestClient(application) as client:
        context = login(client, "admin@example.com").json()["data"]
        etag = client.get(f"/api/v2/admin/users/{target_public_id}").headers["etag"]
        if change == "assignment_expiry":
            with identity_database.begin() as db:
                db.scalar(select(UserRole).where(UserRole.user_id == actor_id)).valid_until = NOW + timedelta(seconds=1)

        original = application.state.authorization_service.require

        def interleave(*args, **kwargs):
            principal = original(*args, **kwargs)
            # require() has committed: simulate another connection winning before
            # the command starts, or elapsed time while the request is suspended.
            if change.endswith("expiry"):
                clock.instant = NOW + (
                    timedelta(seconds=1) if change == "assignment_expiry"
                    else timedelta(minutes=30, microseconds=1) if change == "idle_expiry"
                    else timedelta(hours=8, microseconds=1)
                )
            else:
                with identity_database.begin() as db:
                    actor = db.get(User, actor_id, with_for_update=True)
                    assignment = db.scalar(select(UserRole).where(UserRole.user_id == actor_id))
                    if change == "valid_from_future":
                        assignment.valid_from = NOW + timedelta(microseconds=1)
                    elif change in {"organization_scope", "location_scope"}:
                        organization = Organization(code="GUARD", name="Guard", status="ACTIVE", created_at=NOW, updated_at=NOW)
                        db.add(organization)
                        db.flush()
                        assignment.organization_id = organization.id
                        if change == "location_scope":
                            location = Location(
                                organization_id=organization.id,
                                code="GUARD-LOCATION",
                                name="Guard Location",
                                status="ACTIVE",
                                created_at=NOW,
                                updated_at=NOW,
                            )
                            db.add(location)
                            db.flush()
                            assignment.location_id = location.id
                    elif change == "capability":
                        db.scalar(
                            select(Permission).where(Permission.code == "identity.user.manage")
                        ).active = False
                    elif change == "revoked":
                        db.scalar(select(Session).where(Session.user_id == actor_id)).revoked_at = NOW
                    elif change == "historical":
                        assignment.is_current = False
                    elif change == "suspended":
                        actor.status = "SUSPENDED"
            return principal

        monkeypatch.setattr(application.state.authorization_service, "require", interleave)
        response = client.patch(
            f"/api/v2/admin/users/{target_public_id}/status",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag},
            json={"status": "SUSPENDED", "reason_code": "GUARD_TEST"},
        )
    if change == "capability":
        with identity_database.begin() as db:
            db.scalar(
                select(Permission).where(Permission.code == "identity.user.manage")
            ).active = True
    assert response.status_code == 401
    with identity_database() as db:
        assert db.get(User, target_id).status == "ACTIVE"


@pytest.mark.parametrize(
    ("boundary", "delta"),
    [
        ("valid_until_before", timedelta(microseconds=999_999)),
        ("valid_from_exact", timedelta(0)),
    ],
)
def test_assignment_half_open_boundaries_allow_command(
    identity_database, runtime_settings, monkeypatch, boundary, delta,
):
    actor_id = create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(identity_database, email="target@example.com")

    class BoundaryClock:
        instant = NOW

        def now(self):
            return self.instant

    application = app(runtime_settings)
    clock = BoundaryClock()
    application.state.identity_service.clock = clock
    application.state.authorization_service.clock = clock
    application.state.clock = clock
    with identity_database() as db:
        target_public_id = db.get(User, target_id).public_id

    with TestClient(application) as client:
        context = login(client, "admin@example.com").json()["data"]
        etag = client.get(f"/api/v2/admin/users/{target_public_id}").headers["etag"]
        original = application.state.authorization_service.require

        def interleave(*args, **kwargs):
            principal = original(*args, **kwargs)
            with identity_database.begin() as db:
                assignment = db.scalar(select(UserRole).where(UserRole.user_id == actor_id))
                if boundary == "valid_until_before":
                    assignment.valid_until = NOW + timedelta(seconds=1)
                else:
                    assignment.valid_from = NOW
            clock.instant = NOW + delta
            return principal

        monkeypatch.setattr(application.state.authorization_service, "require", interleave)
        response = client.patch(
            f"/api/v2/admin/users/{target_public_id}/status",
            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": etag},
            json={"status": "SUSPENDED", "reason_code": "BOUNDARY_TEST"},
        )
        assert response.status_code == 200
    with identity_database() as db:
        assert db.get(User, target_id).status == "SUSPENDED"
