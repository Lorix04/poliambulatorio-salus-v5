"""Lotto 2 shared fixtures: a second doctor with an explicit care relationship, nurses with distinct task scopes,
additional sites and organizations. Synthetic data only; used with the guarded test database."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from sqlalchemy import select, update

from app.v2.authorization.service import Principal
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.documents.service import DocumentService
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.identity.models import AuditEvent, Permission, Role, RolePermission, User, UserRole
from app.v2.organization.models import Location, Organization, Practitioner, StaffMember
from app.v2.reports.models import Report, ReportVersion
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_reports_documents import PDF


def role_permissions(factory, role_code: str) -> frozenset[str]:
    """Permissions granted to a role by the migrated schema (never injected by hand)."""
    with factory() as db:
        return frozenset(db.scalars(
            select(Permission.code).join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(Role, Role.id == RolePermission.role_id).where(Role.code == role_code)))


def other_location(factory, organization_id: int, code: str) -> tuple[int, UUID]:
    with factory.begin() as db:
        row = Location(organization_id=organization_id, code=code, name=f"Sede sintetica {code}", status="ACTIVE",
                       created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        return row.id, row.public_id


def other_organization(factory, code: str) -> tuple[int, int]:
    with factory.begin() as db:
        org = Organization(code=code, name=f"Organizzazione sintetica {code}", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(org); db.flush()
        loc = Location(organization_id=org.id, code=f"{code}-L1", name="Sede sintetica", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(loc); db.flush()
        return org.id, loc.id


def second_doctor(factory, fixture, *, email: str, code: str, location_id: int | None, organization_id: int | None = None) -> tuple[Principal, int]:
    """A distinct DOCTOR (own StaffMember and Practitioner) with the real DOCTOR role permissions."""
    organization_id = organization_id or fixture.organization_id
    user_id = create_user(factory, email=email, roles=("DOCTOR",))
    with factory.begin() as db:
        user = db.get(User, user_id)
        user_role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        user_role.organization_id = organization_id
        user_role.location_id = location_id
        staff = StaffMember(organization_id=organization_id, user_id=user_id, employee_code=code, first_name="Dora",
                            last_name="Seconda", email=email, status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(staff); db.flush()
        practitioner = Practitioner(staff_member_id=staff.id, registration_scheme="OMCEO", registration_number=f"L2-{code}",
                                    status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(practitioner); db.flush()
        principal = Principal(user_id=user_id, user_public_id=user.public_id, session_id=None, active_user_role_id=user_role.id,
                              active_role_code="DOCTOR", permissions=frozenset(), organization_id=organization_id,
                              location_id=location_id)
        practitioner_id = practitioner.id
    return replace(principal, permissions=role_permissions(factory, "DOCTOR")), practitioner_id


def longitudinal(factory, fixture, practitioner_id: int, *, location_id: int | None = None, status: str = "ACTIVE") -> int:
    """An explicit LONGITUDINAL care relationship snapshotted to a site (scope_level LOCATION)."""
    with factory.begin() as db:
        row = CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id, practitioner_id=practitioner_id,
                               location_id=location_id or fixture.location_id, scope_level="LOCATION", source="MANUAL",
                               scope="LONGITUDINAL", status=status, valid_from=NOW - timedelta(days=1),
                               valid_until=NOW + timedelta(days=30), created_by=fixture.principal.user_id, version=1,
                               created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        return row.id


def revoke_relationship(factory, relationship_id: int) -> None:
    with factory.begin() as db:
        db.execute(update(CareRelationship).where(CareRelationship.id == relationship_id).values(status="REVOKED", updated_at=NOW))


def nurse(factory, fixture, encounter, scope: str | None, *, email: str, code: str) -> Principal:
    """A NURSE with the real NURSE role permissions; scope None = no assignment on the encounter."""
    from tests_v2.test_encounters import staff_principal
    principal = staff_principal(factory, fixture, "NURSE", email)
    with factory.begin() as db:
        staff = db.scalar(select(StaffMember).where(StaffMember.user_id == principal.user_id))
        staff.employee_code = code
        if scope:
            db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff.id, role_code="NURSE",
                                        task_scope=scope, status="ACTIVE", started_at=NOW, version=1))
    return replace(principal, permissions=role_permissions(factory, "NURSE"))


def end_assignments(factory, encounter) -> None:
    with factory.begin() as db:
        db.execute(update(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id,
                                                      EncounterParticipant.role_code == "NURSE")
                   .values(status="ENDED", ended_at=NOW))


def documents_for(reports, tmp_path) -> DocumentService:
    documents = DocumentService(reports.clock, reports.audit, reports, PrivateDocumentStorage(tmp_path, "test"))
    reports.document_links = documents.version_links  # same wiring as app/v2/main.py
    return documents


def upload_to_current_version(factory, documents, author, report_row, name="l2.pdf") -> UUID:
    with factory() as db:
        version_public_id = db.get(ReportVersion, db.get(Report, report_row.id).current_version_id).public_id
    with factory() as db:
        result = documents.upload(db, author, target_type="ReportVersion", target_public_id=version_public_id, kind="CLINICAL",
                                  category=None, data=PDF, filename=name, declared_mime="application/pdf")
    return UUID(result["public_id"])


def encounter_of(factory, report_row) -> Encounter:
    with factory() as db:
        return db.get(Encounter, db.get(Report, report_row.id).encounter_id)


def audit_rows(factory, *, event_code: str, target_public_id) -> list[tuple[str, str | None, dict]]:
    with factory() as db:
        return [(row.outcome, row.active_role_code, dict(row.metadata_json or {})) for row in db.scalars(
            select(AuditEvent).where(AuditEvent.event_code == event_code, AuditEvent.target_public_id == target_public_id)
            .order_by(AuditEvent.id))]
