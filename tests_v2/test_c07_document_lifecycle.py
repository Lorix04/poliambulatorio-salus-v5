"""C07 DEC-C07-12: the Health Manager document lifecycle is administrative only.

- A Health Manager cannot archive a clinical document: kind CLINICAL, or with an ACTIVE link to an encounter or to a report
  version (attachments of FINAL/AMENDED reports included). 409 INVALID_STATE_TRANSITION, nothing changes, no audit.
- An ADMINISTRATIVE document linked only to the patient can be archived and restored by the organization-wide Health
  Manager (bytes preserved, hash verified on restore, audited).
- Documents and patients have no site: a site-bound Health Manager cannot place a document inside its site, so the
  lifecycle is refused (403, ACCESS_DENIED with OUT_OF_SCOPE). No deletion, no clinical-history change.
"""
from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import func, select

from app.v2.documents.models import Document
from app.v2.documents.service import DocumentService
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.identity.errors import ForbiddenError, InvalidStateError
from app.v2.identity.models import AuditEvent
from app.v2.reports.models import ReportVersion
from tests_v2.test_reports_documents import PDF, change, setup_report


def _services(identity_database, tmp_path):
    fixture, doctor, reports, row = setup_report(identity_database)
    documents = DocumentService(reports.clock, reports.audit, reports, PrivateDocumentStorage(tmp_path, "test"))
    manager = replace(fixture.principal, active_role_code="HEALTH_MANAGER", location_id=None,
                      permissions=frozenset({"document.lifecycle.manage"}))
    return fixture, doctor, reports, row, documents, manager


def _count(factory, code):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))


def _archive(factory, documents, manager, public_id, version=1):
    with factory() as db:
        return documents.change_lifecycle(db, manager, public_id=public_id, action="archive", expected_version=version,
                                          reason_code="RETENTION_POLICY", request_id=None)


@pytest.mark.parametrize("report_action", ["finalize", None])
def test_report_attachment_cannot_be_archived_by_the_manager(identity_database, tmp_path, report_action):
    fixture, doctor, reports, row, documents, manager = _services(identity_database, tmp_path)
    if report_action:
        row = change(identity_database, reports, doctor, row, report_action)
    with identity_database() as db:
        version_id = db.get(ReportVersion, row.current_version_id).public_id
    with identity_database() as db:
        uploaded = documents.upload(db, doctor, target_type="ReportVersion", target_public_id=version_id, kind="CLINICAL",
                                    category=None, data=PDF, filename="referto.pdf", declared_mime="application/pdf")
    before = _count(identity_database, "DOCUMENT_ARCHIVED")
    with pytest.raises(InvalidStateError):
        _archive(identity_database, documents, manager, UUID(uploaded["public_id"]))
    with identity_database() as db:
        assert db.scalar(select(Document.status).where(Document.public_id == UUID(uploaded["public_id"]))) == "AVAILABLE"
    assert _count(identity_database, "DOCUMENT_ARCHIVED") == before


def test_administrative_document_attached_to_a_final_report_cannot_be_archived(identity_database, tmp_path):
    """Defense in depth: kind alone is not enough. Today's upload paths refuse ADMINISTRATIVE on a report version, but a row
    written by another path (demo generator, earlier data) may carry an ACTIVE clinical link: it is clinical record and the
    Health Manager cannot archive it. The single ACTIVE link (migration 0019) is re-targeted directly to build that state."""
    from app.v2.documents.models import DocumentLink
    fixture, doctor, reports, row, documents, manager = _services(identity_database, tmp_path)
    row = change(identity_database, reports, doctor, row, "finalize")
    reception = replace(fixture.principal, permissions=fixture.principal.permissions | {"document.upload", "document.read"})
    with identity_database() as db:
        uploaded = documents.upload(db, reception, target_type="Patient", target_public_id=fixture.patient_public_id,
                                    kind="ADMINISTRATIVE", category="CONSENT", data=PDF, filename="allegato.pdf",
                                    declared_mime="application/pdf")
    public_id = UUID(uploaded["public_id"])
    with identity_database.begin() as db:
        document_id = db.scalar(select(Document.id).where(Document.public_id == public_id))
        link = db.scalar(select(DocumentLink).where(DocumentLink.document_id == document_id, DocumentLink.status == "ACTIVE"))
        link.patient_id, link.report_version_id = None, row.current_version_id
    before = _count(identity_database, "DOCUMENT_ARCHIVED")
    with pytest.raises(InvalidStateError):
        _archive(identity_database, documents, manager, public_id)
    with identity_database() as db:
        assert db.scalar(select(Document.status).where(Document.public_id == public_id)) == "AVAILABLE"
    assert _count(identity_database, "DOCUMENT_ARCHIVED") == before


def test_administrative_patient_document_is_archived_and_restored_by_the_organization_manager(identity_database, tmp_path):
    fixture, _doctor, _reports, _row, documents, manager = _services(identity_database, tmp_path)
    reception = replace(fixture.principal, permissions=fixture.principal.permissions | {"document.upload", "document.read"})
    with identity_database() as db:
        uploaded = documents.upload(db, reception, target_type="Patient", target_public_id=fixture.patient_public_id,
                                    kind="ADMINISTRATIVE", category="CONSENT", data=PDF, filename="consenso.pdf",
                                    declared_mime="application/pdf")
    public_id = UUID(uploaded["public_id"])
    assert _archive(identity_database, documents, manager, public_id)["status"] == "ARCHIVED"
    with identity_database() as db:
        restored = documents.change_lifecycle(db, manager, public_id=public_id, action="restore", expected_version=2,
                                              reason_code="ARCHIVE_REVERSED", request_id=None)
    assert restored["status"] == "AVAILABLE"
    with identity_database() as db:
        assert documents.download(db, reception, public_id)[0] == PDF


def test_site_bound_manager_cannot_run_the_document_lifecycle(identity_database, tmp_path):
    fixture, _doctor, _reports, _row, documents, manager = _services(identity_database, tmp_path)
    reception = replace(fixture.principal, permissions=fixture.principal.permissions | {"document.upload"})
    with identity_database() as db:
        uploaded = documents.upload(db, reception, target_type="Patient", target_public_id=fixture.patient_public_id,
                                    kind="ADMINISTRATIVE", category="CONSENT", data=PDF, filename="consenso.pdf",
                                    declared_mime="application/pdf")
    denials = _count(identity_database, "ACCESS_DENIED")
    with pytest.raises(ForbiddenError):
        _archive(identity_database, documents, replace(manager, location_id=fixture.location_id), UUID(uploaded["public_id"]))
    assert _count(identity_database, "ACCESS_DENIED") == denials + 1
    with identity_database() as db:
        assert db.scalar(select(Document.status).where(Document.public_id == UUID(uploaded["public_id"]))) == "AVAILABLE"
