"""C07 DEC-C07-02 (option A): a Health Manager invites only RECEPTION, DOCTOR and NURSE accounts.

HEALTH_MANAGER and AUDITOR invitations stay on the SysAdmin path (identity.user.manage), which keeps working; a Health
Manager asking for them is refused with 403 and an ACCESS_DENIED audit row (no account, no invitation, no delivery). No
grant is added or removed.
"""
from __future__ import annotations

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, User
from tests_v2.identity_support import create_user
from tests_v2.test_organization import ORIGIN, login, organization_app, organization_fixture, scoped_user


def _invite(client, email, organization_public, role):
    context = login(client, email)
    headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
    return client.post("/api/v2/admin/staff-accounts", headers=headers, json={
        "organization_public_id": str(organization_public), "email": f"c07.{role.lower()}.invitee@example.com", "role_code": role})


def _count(factory, model, *where):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where))


@pytest.mark.parametrize("role", ["HEALTH_MANAGER", "AUDITOR"])
def test_health_manager_cannot_invite_governance_roles(identity_database, runtime_settings, role):
    organization_id, organization_public = organization_fixture(identity_database)
    scoped_user(identity_database, email="c07.invite.manager@example.com", role="HEALTH_MANAGER", organization_id=organization_id)
    delivery = InMemoryIdentityDelivery()
    denials = _count(identity_database, AuditEvent, AuditEvent.event_code == "ACCESS_DENIED")
    with TestClient(organization_app(runtime_settings, delivery)) as client:
        response = _invite(client, "c07.invite.manager@example.com", organization_public, role)
    assert response.status_code == 403, response.text
    assert response.json()["code"] == "FORBIDDEN"
    assert delivery.deliveries == []
    assert _count(identity_database, User, User.email == f"c07.{role.lower()}.invitee@example.com") == 0
    assert _count(identity_database, AuditEvent, AuditEvent.event_code == "ACCESS_DENIED") == denials + 1


@pytest.mark.parametrize("role", ["RECEPTION", "DOCTOR", "NURSE"])
def test_health_manager_invites_operational_roles(identity_database, runtime_settings, role):
    organization_id, organization_public = organization_fixture(identity_database)
    scoped_user(identity_database, email="c07.invite.manager@example.com", role="HEALTH_MANAGER", organization_id=organization_id)
    with TestClient(organization_app(runtime_settings, InMemoryIdentityDelivery())) as client:
        response = _invite(client, "c07.invite.manager@example.com", organization_public, role)
    assert response.status_code == 201, response.text


@pytest.mark.parametrize("role", ["HEALTH_MANAGER", "AUDITOR"])
def test_sysadmin_path_for_governance_roles_still_works(identity_database, runtime_settings, role):
    _organization_id, organization_public = organization_fixture(identity_database)
    create_user(identity_database, email="c07.invite.sysadmin@example.com", roles=("SYSADMIN",))
    with TestClient(organization_app(runtime_settings, InMemoryIdentityDelivery())) as client:
        response = _invite(client, "c07.invite.sysadmin@example.com", organization_public, role)
    assert response.status_code == 201, response.text
