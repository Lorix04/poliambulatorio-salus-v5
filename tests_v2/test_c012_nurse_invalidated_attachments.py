"""C01.2 MB-09 (ADR-037 decision 5): server-side contract behind the NURSE view of invalidated-report attachments.

Regression guards: the NURSE keeps the legitimate, encounter-scoped access (CLINICAL_RECORD assignment on an active
encounter) to an invalidated report and its historical attachments, every other nurse context is rejected as not
found, and the consultation and the download are audited with the NURSE role. No new permission is involved.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import func, select, update

from app.v2.clinical.models import Encounter, EncounterParticipant
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import AuditEvent, Permission, Role, RolePermission
from app.v2.organization.models import StaffMember
from app.v2.reports.models import Report
from tests_v2.test_c012_encounter_invalidation import _assigned_nurse
from tests_v2.test_c012_invalidated_report_documents import _invalidated_report_with_attachment
from tests_v2.test_encounters import VISIT_NOW, staff_principal
from tests_v2.test_reports_documents import PDF

MB09_PERMISSIONS = frozenset({"report.read", "document.read"})


def _role_permissions(factory, role_code):
    """Permissions granted to the role by the migrated schema (not injected by the test)."""
    with factory() as db:
        return frozenset(db.scalars(select(Permission.code).join(RolePermission, RolePermission.permission_id == Permission.id)
                                    .join(Role, Role.id == RolePermission.role_id).where(Role.code == role_code)))


def test_nurse_role_already_holds_exactly_the_permissions_used_by_mb09(identity_database) -> None:
    # Review F3: MB-09 adds no permission; the migrated NURSE role already holds report.read and document.read,
    # and no report or document write permission.
    nurse = _role_permissions(identity_database, "NURSE")
    assert MB09_PERMISSIONS <= nurse
    assert not {"report.manage", "document.upload", "document.lifecycle.manage"} & nurse


def _encounter(factory, row):
    with factory() as db:
        return db.get(Encounter, db.get(Report, row.id).encounter_id)


def _rename_staff_code(factory, principal, code):
    with factory.begin() as db:  # staff_principal always uses "<ROLE>-1"; keep one per organization
        db.execute(update(StaffMember).where(StaffMember.user_id == principal.user_id).values(employee_code=code))


def _nurse(factory, fixture, encounter, scope, email, code):
    nurse = _assigned_nurse(factory, fixture, encounter, scope, email=email) if scope else staff_principal(factory, fixture, "NURSE", email)
    _rename_staff_code(factory, nurse, code)
    return replace(nurse, permissions=_role_permissions(factory, "NURSE"))  # real role grants (review F3)


def _nurse_audit(factory, event_code, target_public_id):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == event_code, AuditEvent.active_role_code == "NURSE",
            AuditEvent.target_public_id == target_public_id))


def test_assigned_nurse_consults_an_invalidated_report_attachment_with_audit(identity_database, tmp_path) -> None:
    fixture, _doctor, reports, documents, row, document_id = _invalidated_report_with_attachment(identity_database, tmp_path)
    encounter = _encounter(identity_database, row)
    assert encounter.status == "IN_PROGRESS"
    nurse = _nurse(identity_database, fixture, encounter, "CLINICAL_RECORD", "nurse.mb09@example.com", "NURSE-MB09")
    reports.document_links = documents.version_links  # same wiring as app/v2/main.py
    with identity_database() as db:
        listed, total = reports.list(db, nurse, encounter_public_id=encounter.public_id)
    assert total == 1 and listed[0]["status"] == "ENTERED_IN_ERROR"
    with identity_database() as db:
        detail = reports.read(db, nurse, row.public_id, request_id="mb09-read")
    assert detail["status"] == "ENTERED_IN_ERROR"  # the client can flag it before any download
    assert [d["public_id"] for v in detail["versions"] for d in v["documents"]] == [str(document_id)]
    with identity_database() as db:
        # Lotto 2 / MB-15: the legitimate history is an acknowledged historical consultation
        assert documents.download(db, nurse, document_id, request_id="mb09-download", acknowledge_invalidated=True)[0] == PDF
    assert _nurse_audit(identity_database, "REPORT_READ", row.public_id) == 1
    assert _nurse_audit(identity_database, "DOCUMENT_DOWNLOAD", document_id) == 1


@pytest.mark.parametrize("context", ["vital_signs_scope", "unassigned", "ended_assignment", "other_site", "other_organization"])
def test_other_nurse_contexts_cannot_reach_the_invalidated_attachment(identity_database, tmp_path, context) -> None:
    fixture, _doctor, reports, documents, row, document_id = _invalidated_report_with_attachment(identity_database, tmp_path)
    encounter = _encounter(identity_database, row)
    scope = {"vital_signs_scope": "VITAL_SIGNS", "unassigned": None}.get(context, "CLINICAL_RECORD")
    nurse = _nurse(identity_database, fixture, encounter, scope, f"nurse.{context}@example.com", f"NURSE-{context[:12]}")
    if context == "ended_assignment":
        with identity_database.begin() as db:
            db.execute(update(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id)
                       .values(status="ENDED", ended_at=VISIT_NOW))  # C03-F08: participants start on the visit day
    elif context == "other_site":
        nurse = replace(nurse, location_id=nurse.location_id + 9999)
    elif context == "other_organization":
        nurse = replace(nurse, organization_id=nurse.organization_id + 9999, location_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, nurse, row.public_id)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, nurse, document_id)
    assert _nurse_audit(identity_database, "DOCUMENT_DOWNLOAD", document_id) == 0
