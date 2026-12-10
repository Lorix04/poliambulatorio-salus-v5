"""Phase 3 deny-by-default and active-role-only authorization tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Permission, Role, RolePermission, Session, User, UserRole
from app.v2.main import create_app
from app.v2.organization.models import Organization
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, complete_mfa_for_tests, create_user, grant_portal_link


ORIGIN = {"Origin": "http://testserver"}


def app(settings):
    settings = settings.model_copy(update={"trusted_origins": "http://testserver"})
    return create_app(
        settings,
        clock=FrozenClock(NOW),
        identity_delivery=InMemoryIdentityDelivery(),
    )


def login(client: TestClient, email: str):
    lowered = email.lower()
    context = (
        "ADMINISTRATION"
        if "admin" in lowered
        else "STAFF"
        if "staff" in lowered or "auditor" in lowered
        else "PATIENT"
    )
    payload = {"email": email, "password": PASSWORD, "account_context": context}
    return complete_mfa_for_tests(client, client.post("/api/v2/auth/login", headers=ORIGIN, json=payload))


def test_permission_catalog_is_deterministic_and_sysadmin_has_no_clinical_access(
    identity_database,
) -> None:
    with identity_database() as db:
        permissions = list(db.scalars(select(Permission).order_by(Permission.code)))
        assert len(permissions) == 37
        assert len({row.public_id for row in permissions}) == 37
        sysadmin = db.scalar(select(Role).where(Role.code == "SYSADMIN"))
        codes = set(
            db.scalars(
                select(Permission.code)
                .join(RolePermission, RolePermission.permission_id == Permission.id)
                .where(RolePermission.role_id == sysadmin.id)
            )
        )
        assert "identity.user.manage" in codes
        assert not codes & {
            "clinical.dossier.read", "report.manage", "document.read",
            "patient.read.demographics",
        }


def test_role_permission_matrix_is_exact_and_has_no_implicit_escalation(
    identity_database,
) -> None:
    expected = {
        "PATIENT": {"catalog.read", "appointment.search", "appointment.create", "notification.read", "patient.read.own", "patient.update.own"},
        "RECEPTION": {"catalog.read", "patient.read.demographics", "patient.create", "patient.update", "patient.portal.invite", "appointment.search", "appointment.create", "appointment.manage", "appointment.check_in", "notification.read"},
        "DOCTOR": {"catalog.read", "appointment.search", "clinical.dossier.read", "observation.create", "encounter.manage", "report.manage", "document.read", "notification.read"},
        "NURSE": {"catalog.read", "appointment.search", "clinical.dossier.read", "observation.create", "encounter.manage", "document.read", "notification.read"},
        "HEALTH_MANAGER": {"organization.read", "organization.manage", "catalog.read", "catalog.manage", "staff.read", "staff.manage", "appointment.manage", "care_relationship.manage", "notification.read", "document.lifecycle.manage"},
        "AUDITOR": {"identity.user.read", "identity.role.read", "organization.read", "catalog.read", "staff.read", "audit.read", "audit.export", "notification.read"},
        "SYSADMIN": {"identity.user.read", "identity.user.manage", "identity.role.read", "identity.user_role.manage", "identity.session.manage", "notification.read", "audit.read.security"},
    }
    with identity_database() as db:
        actual = {
            role.code: set(
                db.scalars(
                    select(Permission.code)
                    .join(RolePermission, RolePermission.permission_id == Permission.id)
                    .where(RolePermission.role_id == role.id)
                )
            )
            for role in db.scalars(select(Role).order_by(Role.code))
        }
    expected["PATIENT"].update({"report.read", "document.read"})
    expected["PATIENT"].add("privacy.read.own")
    expected["RECEPTION"].update({"document.upload", "document.read"})
    expected["RECEPTION"].add("privacy.consent.collect")
    expected["DOCTOR"].update({"report.read", "document.upload"})
    expected["NURSE"].add("report.read")
    expected["HEALTH_MANAGER"].add("privacy.notice.manage")
    assert actual == expected


def test_session_capabilities_use_only_current_assignment(
    identity_database, runtime_settings,
) -> None:
    create_user(
        identity_database,
        email="admin.single@example.com",
        roles=("SYSADMIN",),
    )
    with TestClient(app(runtime_settings)) as client:
        sysadmin_data = login(client, "admin.single@example.com").json()["data"]
        assert "identity.user.manage" in sysadmin_data["capabilities"]
        assert "clinical.dossier.read" not in sysadmin_data["capabilities"]
        assert "eligible_roles" not in sysadmin_data


def test_default_deny_is_audited_and_does_not_expose_admin_data(
    identity_database, runtime_settings,
) -> None:
    grant_portal_link(identity_database, create_user(identity_database, email="patient@example.com", roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(app(runtime_settings)) as client:
        assert login(client, "patient@example.com").status_code == 200
        denied = client.get("/api/v2/admin/users")
        assert denied.status_code == 403
        assert denied.json()["code"] == "FORBIDDEN"
    with identity_database() as db:
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED"))
        assert event is not None
        assert event.metadata_json == {"permission_code": "identity.user.read"}


def test_field_policy_limits_auditor_but_sysadmin_can_manage_identity(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    create_user(identity_database, email="auditor@example.com", roles=("AUDITOR",))
    create_user(identity_database, email="target@example.com", roles=("PATIENT",))
    with TestClient(app(runtime_settings)) as client:
        admin = login(client, "admin@example.com").json()["data"]
        users = client.get("/api/v2/admin/users").json()["items"]
        target = next(row for row in users if row.get("email") == "target@example.com")
        assert set(target) == {
            "public_id", "email", "status", "version", "created_at", "updated_at",
            "display_name", "employee_code", "assignment", "last_access_at",
            "active_session_count",
        }
        assert not ({"password_hash", "token_hash", "csrf_token"} & set(target))
        detail = client.get(f"/api/v2/admin/users/{target['public_id']}")
        changed = client.patch(
            f"/api/v2/admin/users/{target['public_id']}/status",
            headers={**ORIGIN, "X-CSRF-Token": admin["csrf_token"], "If-Match": detail.headers["etag"]},
            json={"status": "SUSPENDED", "reason_code": "POLICY"},
        )
        assert changed.status_code == 200 and changed.json()["data"]["status"] == "SUSPENDED"
        client.cookies.clear()
        login(client, "auditor@example.com")
        auditor_rows = client.get("/api/v2/admin/users").json()["items"]
        assert all(set(row) == {"public_id", "status"} for row in auditor_rows)
        denied = client.patch(
            f"/api/v2/admin/users/{target['public_id']}/status",
            headers={**ORIGIN, "X-CSRF-Token": "not-the-session-token"},
            json={"status": "ACTIVE", "reason_code": "NO"},
        )
        assert denied.status_code == 403


def test_role_assignment_and_session_revocation_require_sysadmin(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(identity_database, email="target.staff@example.com", roles=("DOCTOR",))
    with identity_database.begin() as db:
        organization = Organization(
            code="AUTH", name="Authorization", status="ACTIVE",
            created_at=NOW, updated_at=NOW,
        )
        db.add(organization)
        db.flush()
        target_assignment = db.scalar(select(UserRole).where(UserRole.user_id == target_id))
        target_assignment.organization_id = organization.id
        organization_public_id = organization.public_id
    with TestClient(app(runtime_settings)) as client:
        login(client, "target.staff@example.com")
        target_cookie = client.cookies.get("salus_session")
        client.cookies.clear()
        admin = login(client, "admin@example.com").json()["data"]
        users = client.get("/api/v2/admin/users").json()["items"]
        target = next(row for row in users if row["email"] == "target.staff@example.com")
        etag = client.get(f"/api/v2/admin/users/{target['public_id']}").headers["etag"]
        assigned = client.post(
            f"/api/v2/admin/users/{target['public_id']}/roles",
            headers={**ORIGIN, "X-CSRF-Token": admin["csrf_token"], "If-Match": etag},
            json={
                "role_code": "NURSE",
                "organization_public_id": str(organization_public_id),
                "reason_code": "JOB_CHANGE",
            },
        )
        assert assigned.status_code == 201
        revoked = client.post(
            f"/api/v2/admin/users/{target['public_id']}/sessions/revoke",
            headers={**ORIGIN, "X-CSRF-Token": admin["csrf_token"]},
        )
        assert revoked.status_code == 204
    with TestClient(app(runtime_settings)) as stale:
        stale.cookies.set("salus_session", target_cookie)
        response = stale.get("/api/v2/auth/session")
        assert response.status_code == 401
        assert response.json()["code"] == "SESSION_REVOKED"
    with identity_database() as db:
        target_user = db.scalar(select(User).where(User.email == "target.staff@example.com"))
        assert db.scalar(select(func.count()).select_from(Session).where(Session.user_id == target_user.id, Session.revoked_at.is_(None))) == 0
        assignments = list(db.scalars(select(UserRole).where(UserRole.user_id == target_user.id).order_by(UserRole.id)))
        assert len(assignments) == 2
        assert [assignment.is_current for assignment in assignments] == [False, True]
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "USER_ROLE_REASSIGNED"))
        assert event.metadata_json == {
            "reason_code": "JOB_CHANGE",
            "role_code": "NURSE",
            "session_count": 1,
        }


def test_identity_admin_cannot_self_escalate_or_use_unscoped_staff_role(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    create_user(identity_database, email="target@example.com", roles=("PATIENT",))
    with TestClient(app(runtime_settings)) as client:
        context = login(client, "admin@example.com").json()["data"]
        users = client.get("/api/v2/admin/users").json()["items"]
        admin = next(row for row in users if row["email"] == "admin@example.com")
        target = next(row for row in users if row["email"] == "target@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        self_assign = client.post(
            f"/api/v2/admin/users/{admin['public_id']}/roles",
            headers=headers,
            json={"role_code": "SYSADMIN", "reason_code": "SELF_ESCALATION"},
        )
        assert self_assign.status_code == 403
        unscoped = client.post(
            f"/api/v2/admin/users/{target['public_id']}/roles",
            headers=headers,
            json={"role_code": "DOCTOR", "reason_code": "UNSCOPED"},
        )
        assert unscoped.status_code == 409


def test_versioned_user_mutation_requires_resource_bound_strong_etag(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    create_user(identity_database, email="first@example.com", roles=("PATIENT",))
    create_user(identity_database, email="second@example.com", roles=("PATIENT",))
    with TestClient(app(runtime_settings)) as client:
        context = login(client, "admin@example.com").json()["data"]
        users = client.get("/api/v2/admin/users").json()["items"]
        first = next(row for row in users if row["email"] == "first@example.com")
        second = next(row for row in users if row["email"] == "second@example.com")
        first_etag = client.get(f"/api/v2/admin/users/{first['public_id']}").headers["etag"]
        second_etag = client.get(f"/api/v2/admin/users/{second['public_id']}").headers["etag"]
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        assert client.patch(
            f"/api/v2/admin/users/{first['public_id']}/status",
            headers=headers,
            json={"status": "SUSPENDED", "reason_code": "MISSING"},
        ).status_code == 428
        assert client.patch(
            f"/api/v2/admin/users/{first['public_id']}/status",
            headers={**headers, "If-Match": second_etag},
            json={"status": "SUSPENDED", "reason_code": "WRONG_RESOURCE"},
        ).status_code == 412
        success = client.patch(
            f"/api/v2/admin/users/{first['public_id']}/status",
            headers={**headers, "If-Match": first_etag},
            json={"status": "SUSPENDED", "reason_code": "VALID"},
        )
        assert success.status_code == 200
        assert success.headers["etag"] != first_etag


def test_concurrent_role_reassignment_has_one_optimistic_winner(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(
        identity_database, email="concurrent.staff@example.com", roles=("DOCTOR",)
    )
    with identity_database.begin() as db:
        organization = Organization(
            code="CONCURRENT", name="Concurrent", status="ACTIVE",
            created_at=NOW, updated_at=NOW,
        )
        db.add(organization)
        db.flush()
        db.scalar(select(UserRole).where(UserRole.user_id == target_id)).organization_id = organization.id
        target = db.get(User, target_id)
        target_public_id = target.public_id
        organization_public_id = organization.public_id
    application = app(runtime_settings)
    clients = [TestClient(application), TestClient(application)]
    barrier = Barrier(2)
    try:
        contexts = [login(client, "admin@example.com").json()["data"] for client in clients]
        etag = clients[0].get(f"/api/v2/admin/users/{target_public_id}").headers["etag"]

        def reassign(item) -> int:
            client, context, role = item
            barrier.wait(timeout=5)
            return client.post(
                f"/api/v2/admin/users/{target_public_id}/roles",
                headers={
                    **ORIGIN,
                    "X-CSRF-Token": context["csrf_token"],
                    "If-Match": etag,
                },
                json={
                    "role_code": role,
                    "organization_public_id": str(organization_public_id),
                    "reason_code": "CONCURRENT_CHANGE",
                },
            ).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(
                reassign,
                zip(clients, contexts, ("NURSE", "RECEPTION")),
            ))
        assert sorted(statuses) == [201, 412]
    finally:
        for client in clients:
            client.close()
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(UserRole).where(
            UserRole.user_id == target_id, UserRole.is_current.is_(True)
        )) == 1


def test_reassignment_audit_failure_rolls_back_history_and_version(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    target_id = create_user(
        identity_database, email="rollback.staff@example.com", roles=("DOCTOR",)
    )
    with identity_database.begin() as db:
        organization = Organization(
            code="ROLLBACK", name="Rollback", status="ACTIVE",
            created_at=NOW, updated_at=NOW,
        )
        db.add(organization)
        db.flush()
        db.scalar(select(UserRole).where(UserRole.user_id == target_id)).organization_id = organization.id
        target = db.get(User, target_id)
        target_public_id = target.public_id
        organization_public_id = organization.public_id
        original_version = target.version

    class FailingAudit:
        calls = 0

        def append(self, *_args, **_kwargs):
            FailingAudit.calls += 1
            raise RuntimeError("synthetic audit failure")

    application = app(runtime_settings)
    with TestClient(application) as client:
        context = login(client, "admin@example.com").json()["data"]
        etag = client.get(f"/api/v2/admin/users/{target_public_id}").headers["etag"]
        application.state.identity_service.audit = FailingAudit()
        # Lotto 4 / L3-BL-17: an unhandled failure is answered with the generic 500 envelope instead of
        # propagating to the server (which logged SQL and values); the rollback guarantees below are unchanged.
        response = client.post(
            f"/api/v2/admin/users/{target_public_id}/roles",
            headers={
                **ORIGIN,
                "X-CSRF-Token": context["csrf_token"],
                "If-Match": etag,
            },
            json={
                "role_code": "NURSE",
                "organization_public_id": str(organization_public_id),
                "reason_code": "ROLLBACK_TEST",
            },
        )
        assert response.status_code == 500 and response.json()["code"] == "INTERNAL_ERROR"
        assert FailingAudit.calls == 1  # the 500 comes from the injected audit failure, after the writes were attempted
    with identity_database() as db:
        target = db.get(User, target_id)
        assignments = list(db.scalars(select(UserRole).where(UserRole.user_id == target_id)))
        assert target.version == original_version
        assert len(assignments) == 1 and assignments[0].is_current
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "USER_ROLE_REASSIGNED"
        )) == 0
