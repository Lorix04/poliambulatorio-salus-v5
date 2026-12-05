"""Phase 4 organization, scope, provisioning and master-data tests."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent, Invitation, User, UserRole
from app.v2.authorization.service import Principal
from app.v2.main import create_app
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    PractitionerService,
    ProfessionalCredential,
    Room,
    Specialty,
    StaffMember,
)
from app.v2.organization.service import OrganizationService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, PASSWORD, complete_mfa_for_tests, create_user


ORIGIN = {"Origin": "http://testserver"}


def organization_app(settings, delivery=None):
    return create_app(
        settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=FrozenClock(NOW),
        identity_delivery=delivery or InMemoryIdentityDelivery(),
    )


def login(client: TestClient, email: str) -> dict[str, object]:
    context = "ADMINISTRATION" if "admin" in email else "STAFF"
    response = complete_mfa_for_tests(client, client.post(
        "/api/v2/auth/login",
        headers=ORIGIN,
        json={"email": email, "password": PASSWORD, "account_context": context},
    ))
    assert response.status_code == 200, response.text
    return response.json()["data"]


def scoped_user(factory, *, email: str, role: str, organization_id: int, location_id=None):
    user_id = create_user(factory, email=email, roles=(role,))
    with factory.begin() as db:
        link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        link.organization_id = organization_id
        link.location_id = location_id
    return user_id


def organization_fixture(factory, code="SALUS"):
    with factory.begin() as db:
        organization = Organization(
            code=code,
            name=f"Organization {code}",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(organization)
        db.flush()
        return organization.id, organization.public_id


def test_health_manager_bootstraps_single_organization_and_scoped_location(
    identity_database, runtime_settings,
) -> None:
    create_user(identity_database, email="manager@example.com", roles=("HEALTH_MANAGER",))
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "manager@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        created = client.post(
            "/api/v2/admin/organizations",
            headers=headers,
            json={"code": "salus", "name": "Salus"},
        )
        assert created.status_code == 201, created.text
        organization_id = created.json()["data"]["public_id"]
        duplicate = client.post(
            "/api/v2/admin/organizations",
            headers=headers,
            json={"code": "other", "name": "Other"},
        )
        assert duplicate.status_code == 409
        location = client.post(
            "/api/v2/admin/locations",
            headers=headers,
            json={"organization_public_id": organization_id, "code": "rm", "name": "Roma"},
        )
        assert location.status_code == 201, location.text
    with identity_database() as db:
        link = db.scalar(select(UserRole))
        assert link.organization_id is not None
        assert db.scalar(select(AuditEvent).where(AuditEvent.event_code == "ORGANIZATION_CREATED"))


def test_reception_patient_api_masks_cross_organization_and_audits_read(
    identity_database, runtime_settings,
) -> None:
    first_id, first_public = organization_fixture(identity_database, "ONE")
    second_id, _ = organization_fixture(identity_database, "TWO")
    scoped_user(identity_database, email="reception@example.com", role="RECEPTION", organization_id=first_id)
    with identity_database.begin() as db:
        hidden = Patient(
            organization_id=second_id,
            first_name="Hidden",
            last_name="Patient",
            date_of_birth=date(1990, 1, 1),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(hidden)
        db.flush()
        hidden_public = hidden.public_id
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "reception@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        created = client.post(
            "/api/v2/patients",
            headers=headers,
            json={
                "organization_public_id": str(first_public),
                "first_name": "Luigia",
                "last_name": "Verdi",
                "date_of_birth": "1985-05-06",
                "fiscal_code": "vrd lgu 85e46 h501x",
            },
        )
        assert created.status_code == 201, created.text
        public_id = created.json()["data"]["public_id"]
        duplicate = client.post(
            "/api/v2/patients",
            headers=headers,
            json={
                "organization_public_id": str(first_public),
                "first_name": "Duplicate",
                "last_name": "Patient",
                "date_of_birth": "1985-05-06",
                "fiscal_code": "VRDLGU85E46H501X",
            },
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["code"] == "RESOURCE_CONFLICT"
        assert "uq_patients" not in duplicate.text
        page = client.get("/api/v2/patients?page=1&page_size=1")
        assert page.status_code == 200
        assert (page.json()["page"], page.json()["page_size"], page.json()["total"]) == (1, 1, 1)
        assert len(page.json()["items"]) == 1
        assert client.get("/api/v2/patients?page_size=101").status_code == 422
        assert client.get(f"/api/v2/patients/{hidden_public}").status_code == 404
        visible = client.get(f"/api/v2/patients/{public_id}")
        assert visible.status_code == 200
        changed = client.patch(
            f"/api/v2/patients/{public_id}",
            headers={**headers, "If-Match": visible.headers["etag"]},
            json={"email": "luigia@example.com"},
        )
        assert changed.status_code == 200
        assert changed.json()["data"]["version"] == 2
        assert changed.headers["etag"].endswith(':2"')
    with identity_database() as db:
        codes = set(db.scalars(select(AuditEvent.event_code)))
        assert {"PATIENT_CREATED", "PATIENT_RECORD_READ", "PATIENT_UPDATED"} <= codes


def test_staff_account_provisioning_is_scoped_and_delivered_after_commit(
    identity_database, runtime_settings,
) -> None:
    organization_id, organization_public = organization_fixture(identity_database)
    with identity_database.begin() as db:
        location = Location(
            organization_id=organization_id,
            code="RM",
            name="Roma",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(location)
        db.flush()
        location_public = location.public_id
        location_id = location.id
    scoped_user(identity_database, email="manager@example.com", role="HEALTH_MANAGER", organization_id=organization_id)
    delivery = InMemoryIdentityDelivery()
    with TestClient(organization_app(runtime_settings, delivery)) as client:
        context = login(client, "manager@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        account = client.post(
            "/api/v2/admin/staff-accounts",
            headers=headers,
            json={
                "organization_public_id": str(organization_public),
                "location_public_id": str(location_public),
                "email": "doctor@example.com",
                "role_code": "DOCTOR",
            },
        )
        assert account.status_code == 201, account.text
        assert account.json()["data"]["delivery_succeeded"] is True
        staff = client.post(
            "/api/v2/admin/staff",
            headers=headers,
            json={
                "organization_public_id": str(organization_public),
                "location_public_id": str(location_public),
                "user_public_id": account.json()["data"]["public_id"],
                "role_code": "DOCTOR",
                "employee_code": "D-001",
                "first_name": "Ada",
                "last_name": "Lovelace",
                "email": "doctor@example.com",
            },
        )
        assert staff.status_code == 201, staff.text
    assert len(delivery.deliveries) == 1
    assert delivery.deliveries[0].kind == "staff-invitation"
    with identity_database() as db:
        user = db.scalar(select(User).where(User.email == "doctor@example.com"))
        link = db.scalar(select(UserRole).where(UserRole.user_id == user.id))
        invitation = db.scalar(select(Invitation).where(Invitation.user_id == user.id))
        assert user.status == "INVITED"
        assert (link.organization_id, link.location_id) == (organization_id, location_id)
        assert invitation.purpose == "STAFF_ACCOUNT"


def test_sysadmin_can_invite_staff_account_without_staff_master_access(
    identity_database, runtime_settings,
) -> None:
    organization_id, organization_public = organization_fixture(identity_database)
    create_user(identity_database, email="sysadmin.invite@example.com", roles=("SYSADMIN",))
    delivery = InMemoryIdentityDelivery()

    with TestClient(organization_app(runtime_settings, delivery)) as client:
        context = login(client, "sysadmin.invite@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        account = client.post(
            "/api/v2/admin/staff-accounts",
            headers=headers,
            json={
                "organization_public_id": str(organization_public),
                "email": "sysadmin-created@example.com",
                "role_code": "RECEPTION",
            },
        )
        assert account.status_code == 201, account.text
        assert account.json()["data"]["delivery_succeeded"] is True

        staff_master = client.post(
            "/api/v2/admin/staff",
            headers=headers,
            json={
                "organization_public_id": str(organization_public),
                "user_public_id": account.json()["data"]["public_id"],
                "role_code": "RECEPTION",
                "employee_code": "SYSADMIN-MUST-NOT-CREATE",
                "first_name": "Synthetic",
                "last_name": "Staff",
                "email": "sysadmin-created@example.com",
            },
        )
        assert staff_master.status_code == 403

    assert len(delivery.deliveries) == 1
    with identity_database() as db:
        created = db.scalar(select(User).where(User.email == "sysadmin-created@example.com"))
        assert created is not None and created.status == "INVITED"
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == created.id))
        assert assignment.organization_id == organization_id


def test_failed_staff_delivery_can_be_reissued_without_duplicate_user(
    identity_database, runtime_settings,
) -> None:
    organization_id, organization_public = organization_fixture(identity_database)
    scoped_user(identity_database, email="manager@example.com", role="HEALTH_MANAGER", organization_id=organization_id)

    class FailOnceDelivery(InMemoryIdentityDelivery):
        def __init__(self):
            super().__init__()
            self.failed = False

        def deliver(self, **kwargs):
            if not self.failed:
                self.failed = True
                raise RuntimeError("temporary delivery failure")
            super().deliver(**kwargs)

    delivery = FailOnceDelivery()
    payload = {
        "organization_public_id": str(organization_public),
        "email": "retry@example.com",
        "role_code": "DOCTOR",
    }
    with TestClient(organization_app(runtime_settings, delivery)) as client:
        context = login(client, "manager@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        first = client.post("/api/v2/admin/staff-accounts", headers=headers, json=payload)
        second = client.post("/api/v2/admin/staff-accounts", headers=headers, json=payload)
        assert first.status_code == second.status_code == 201
        assert first.json()["data"]["delivery_succeeded"] is False
        assert second.json()["data"]["delivery_succeeded"] is True
        assert second.json()["data"]["reissued"] is True
    with identity_database() as db:
        users = db.scalars(select(User).where(User.email == "retry@example.com")).all()
        invitations = db.scalars(select(Invitation).where(Invitation.user_id == users[0].id).order_by(Invitation.id)).all()
        assert len(users) == 1
        assert [row.status for row in invitations] == ["REVOKED", "ISSUED"]


def test_catalog_is_scope_filtered_and_sysadmin_has_no_master_bypass(
    identity_database, runtime_settings,
) -> None:
    organization_id, _ = organization_fixture(identity_database)
    scoped_user(identity_database, email="doctor@example.com", role="DOCTOR", organization_id=organization_id)
    create_user(identity_database, email="admin@example.com", roles=("SYSADMIN",))
    with identity_database.begin() as db:
        specialty = Specialty(code="CARD", normalized_name="cardiology", name="Cardiology", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(specialty)
        db.flush()
        db.add_all([
            HealthcareService(organization_id=organization_id, specialty_id=specialty.id, code="ACTIVE", name="Active", duration_minutes=30, price_amount=Decimal("50.00"), price_currency="EUR", status="ACTIVE", created_at=NOW, updated_at=NOW),
            HealthcareService(organization_id=organization_id, specialty_id=specialty.id, code="DRAFT", name="Draft", duration_minutes=30, price_currency="EUR", status="DRAFT", created_at=NOW, updated_at=NOW),
        ])
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "doctor@example.com")
        services = client.get("/api/v2/services")
        assert services.status_code == 200
        assert [row["code"] for row in services.json()["items"]] == ["ACTIVE"]
        client.cookies.clear()
        login(client, "admin@example.com")
        assert client.get("/api/v2/services").status_code == 403


def test_database_constraints_reject_invalid_room_and_cross_org_user_role(
    identity_database,
) -> None:
    first_id, _ = organization_fixture(identity_database, "ONE")
    second_id, _ = organization_fixture(identity_database, "TWO")
    user_id = create_user(identity_database, email="scope@example.com", roles=("RECEPTION",))
    with identity_database.begin() as db:
        location = Location(organization_id=second_id, code="TWO", name="Two", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(location)
        db.flush()
        location_id = location.id
    with pytest.raises(IntegrityError):
        with identity_database.begin() as db:
            link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            link.organization_id = first_id
            link.location_id = location_id
    with pytest.raises(IntegrityError):
        with identity_database.begin() as db:
            location = db.get(Location, location_id)
            db.add(Room(location_id=location.id, code="BAD", name="Bad", room_type="EXAM", capacity=0, status="ACTIVE", created_at=NOW, updated_at=NOW))
            db.flush()


def test_catalog_exposes_only_currently_qualified_practitioners(
    identity_database, runtime_settings,
) -> None:
    organization_id, _ = organization_fixture(identity_database)
    scoped_user(identity_database, email="reader@example.com", role="DOCTOR", organization_id=organization_id)
    with identity_database.begin() as db:
        specialty = Specialty(code="CARD", normalized_name="cardiology", name="Cardiology", status="ACTIVE", created_at=NOW, updated_at=NOW)
        staff = StaffMember(organization_id=organization_id, employee_code="D1", first_name="Ada", last_name="Qualified", email="ada@example.com", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([specialty, staff]); db.flush()
        service = HealthcareService(organization_id=organization_id, specialty_id=specialty.id, code="VISIT", name="Visit", duration_minutes=30, price_currency="EUR", status="ACTIVE", created_at=NOW, updated_at=NOW)
        practitioner = Practitioner(staff_member_id=staff.id, registration_scheme="ORDER", registration_number="1", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([service, practitioner]); db.flush()
        practitioner_id = practitioner.id
        service_id = service.id
        db.add(PractitionerService(practitioner_id=practitioner.id, healthcare_service_id=service.id, status="ACTIVE", created_at=NOW, updated_at=NOW))
    with pytest.raises(IntegrityError):
        with identity_database.begin() as db:
            db.add(PractitionerService(practitioner_id=practitioner_id, healthcare_service_id=service_id, location_id=None, status="ACTIVE", created_at=NOW, updated_at=NOW))
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "reader@example.com")
        assert client.get("/api/v2/practitioners").json()["items"] == []
    with identity_database.begin() as db:
        db.add(ProfessionalCredential(practitioner_id=practitioner_id, issuer="Order", credential_number="A1", valid_from=NOW.date() - timedelta(days=1), valid_until=NOW.date() + timedelta(days=1), verified_at=NOW, status="VALID", created_at=NOW, updated_at=NOW))
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "reader@example.com")
        rows = client.get("/api/v2/practitioners").json()["items"]
        assert [row["last_name"] for row in rows] == ["Qualified"]
    with identity_database.begin() as db:
        credential = db.scalar(select(ProfessionalCredential).where(ProfessionalCredential.practitioner_id == practitioner_id))
        credential.valid_from = NOW.date() - timedelta(days=3)
        credential.valid_until = NOW.date() - timedelta(days=1)
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "reader@example.com")
        assert client.get("/api/v2/practitioners").json()["items"] == []


def test_audit_failure_rolls_back_master_mutation(identity_database) -> None:
    organization_id, organization_public = organization_fixture(identity_database)

    class RejectingAudit:
        def append(self, *_args, **_kwargs):
            raise RuntimeError("audit unavailable")

    principal = Principal(
        user_id=1,
        user_public_id="actor",
        session_id=1,
        active_user_role_id=1,
        active_role_code="RECEPTION",
        permissions=frozenset({"patient.create"}),
        organization_id=organization_id,
    )
    service = OrganizationService(FrozenClock(NOW), RejectingAudit())
    with identity_database() as db:
        with pytest.raises(RuntimeError, match="audit unavailable"):
            service.create_patient(
                db,
                principal,
                organization_public_id=organization_public,
                first_name="Rollback",
                last_name="Required",
                date_of_birth=date(2000, 1, 1),
                fiscal_code=None,
                email=None,
                phone=None,
                address=None,
                request_id=None,
            )
    with identity_database() as db:
        assert db.scalar(select(Patient).where(Patient.first_name == "Rollback")) is None


def test_patient_pagination_has_stable_reachable_pages_over_one_hundred_rows(
    identity_database, runtime_settings,
) -> None:
    organization_id, _ = organization_fixture(identity_database)
    scoped_user(
        identity_database,
        email="reception@example.com",
        role="RECEPTION",
        organization_id=organization_id,
    )
    with identity_database.begin() as db:
        for index in range(101):
            db.add(
                Patient(
                    organization_id=organization_id,
                    first_name=f"Patient{index:03d}",
                    last_name="Paged",
                    date_of_birth=date(1990, 1, 1),
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                )
            )
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "reception@example.com")
        first = client.get("/api/v2/patients?page=1&page_size=100").json()
        second = client.get("/api/v2/patients?page=2&page_size=100").json()
        assert (len(first["items"]), len(second["items"]), first["total"]) == (100, 1, 101)
        assert "page=2" in first["links"]["next"]
        assert "page=1" in second["links"]["previous"]
        ids = [row["public_id"] for row in first["items"] + second["items"]]
        assert len(ids) == len(set(ids)) == 101


def test_patient_if_match_is_strong_resource_bound_and_stale_safe(
    identity_database, runtime_settings,
) -> None:
    organization_id, _ = organization_fixture(identity_database)
    scoped_user(
        identity_database,
        email="reception@example.com",
        role="RECEPTION",
        organization_id=organization_id,
    )
    with identity_database.begin() as db:
        rows = [
            Patient(
                organization_id=organization_id,
                first_name=name,
                last_name="Versioned",
                date_of_birth=date(1990, 1, 1),
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
            for name in ("First", "Second")
        ]
        db.add_all(rows)
        db.flush()
        public_ids = [row.public_id for row in rows]
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "reception@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        first_etag = client.get(f"/api/v2/patients/{public_ids[0]}").headers["etag"]
        second_etag = client.get(f"/api/v2/patients/{public_ids[1]}").headers["etag"]
        assert client.patch(
            f"/api/v2/patients/{public_ids[0]}",
            headers=headers,
            json={"phone": "1"},
        ).status_code == 428
        assert client.patch(
            f"/api/v2/patients/{public_ids[0]}",
            headers={**headers, "If-Match": second_etag},
            json={"phone": "2"},
        ).status_code == 412
        success = client.patch(
            f"/api/v2/patients/{public_ids[0]}",
            headers={**headers, "If-Match": first_etag},
            json={"phone": "3"},
        )
        assert success.status_code == 200
        assert client.patch(
            f"/api/v2/patients/{public_ids[0]}",
            headers={**headers, "If-Match": first_etag},
            json={"phone": "4"},
        ).status_code == 412


def test_scoped_identity_admin_cannot_cross_organization(
    identity_database, runtime_settings,
) -> None:
    first_id, _ = organization_fixture(identity_database, "ONE")
    second_id, _ = organization_fixture(identity_database, "TWO")
    admin_id = scoped_user(
        identity_database,
        email="scoped-admin@example.com",
        role="SYSADMIN",
        organization_id=first_id,
    )
    target_id = scoped_user(
        identity_database,
        email="other@example.com",
        role="RECEPTION",
        organization_id=second_id,
    )
    with identity_database() as db:
        admin = db.get(User, admin_id)
        target = db.get(User, target_id)
        admin_public_id, target_public_id = admin.public_id, target.public_id
    with TestClient(organization_app(runtime_settings)) as client:
        context = login(client, "scoped-admin@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        assert client.get(f"/api/v2/admin/users/{target_public_id}").status_code == 404
        assert client.post(
            f"/api/v2/admin/users/{target_public_id}/sessions/revoke",
            headers=headers,
        ).status_code == 404
        assert client.post(
            f"/api/v2/admin/users/{target_public_id}/roles",
            headers=headers,
                json={"role_code": "SYSADMIN", "reason_code": "CROSS_SCOPE"},
        ).status_code == 404
        assert client.post(
            f"/api/v2/admin/users/{admin_public_id}/roles",
            headers=headers,
                json={"role_code": "SYSADMIN", "reason_code": "SELF_ESCALATION"},
        ).status_code == 403


def test_concurrent_patient_updates_with_same_etag_have_one_winner(
    identity_database, runtime_settings,
) -> None:
    organization_id, _ = organization_fixture(identity_database)
    scoped_user(
        identity_database,
        email="reception@example.com",
        role="RECEPTION",
        organization_id=organization_id,
    )
    with identity_database.begin() as db:
        patient = Patient(
            organization_id=organization_id,
            first_name="Concurrent",
            last_name="Update",
            date_of_birth=date(1990, 1, 1),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(patient)
        db.flush()
        patient_public_id = patient.public_id
    with TestClient(organization_app(runtime_settings)) as client:
        login(client, "reception@example.com")
        etag = client.get(f"/api/v2/patients/{patient_public_id}").headers["etag"]
    barrier = Barrier(2)

    def update(phone: str) -> int:
        with TestClient(organization_app(runtime_settings)) as client:
            context = login(client, "reception@example.com")
            barrier.wait(timeout=5)
            return client.patch(
                f"/api/v2/patients/{patient_public_id}",
                headers={
                    **ORIGIN,
                    "X-CSRF-Token": context["csrf_token"],
                    "If-Match": etag,
                },
                json={"phone": phone},
            ).status_code

    with ThreadPoolExecutor(max_workers=2) as executor:
        statuses = sorted(executor.map(update, ("1", "2")))
    assert statuses == [200, 412]
