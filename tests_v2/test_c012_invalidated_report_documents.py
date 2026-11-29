"""C01.2 (ADR-037 decision 3, review F-04): no document upload on an entered-in-error report."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.v2.documents.models import Document
from app.v2.documents.service import DocumentService
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.identity.errors import DocumentSourceInvalidatedError, InvalidStateError
from app.v2.reports.models import ReportVersion
from tests_v2.test_reports_documents import PDF, change, setup_report


def test_upload_to_entered_in_error_report_version_is_rejected(identity_database, tmp_path) -> None:
    _, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    row = change(identity_database, reports, doctor, row, "entered-in-error", reason_code="WRONG_PATIENT")
    assert row.status == "ENTERED_IN_ERROR"
    with identity_database() as db:
        version_public_id = db.get(ReportVersion, row.current_version_id).public_id
    documents = DocumentService(reports.clock, reports.audit, reports, PrivateDocumentStorage(tmp_path, "test"))
    with identity_database() as db, pytest.raises(InvalidStateError):
        documents.upload(db, doctor, target_type="ReportVersion", target_public_id=version_public_id, kind="CLINICAL",
                         category=None, data=PDF, filename="invalid.pdf", declared_mime="application/pdf")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Document)) == 0
    assert not any(tmp_path.rglob("*.pdf"))


def _invalidated_report_with_attachment(identity_database, tmp_path):
    fixture, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    with identity_database() as db:
        version_public_id = db.get(ReportVersion, row.current_version_id).public_id
    documents = DocumentService(reports.clock, reports.audit, reports, PrivateDocumentStorage(tmp_path, "test"))
    with identity_database() as db:
        uploaded = documents.upload(db, doctor, target_type="ReportVersion", target_public_id=version_public_id, kind="CLINICAL",
                                    category=None, data=PDF, filename="storico.pdf", declared_mime="application/pdf")
    row = change(identity_database, reports, doctor, row, "entered-in-error", reason_code="WRONG_PATIENT")
    from uuid import UUID
    return fixture, doctor, reports, documents, row, UUID(uploaded["public_id"])


def test_attachment_of_an_invalidated_report_stays_downloadable_for_the_authorized_clinician(identity_database, tmp_path) -> None:
    _fixture, doctor, reports, documents, row, document_id = _invalidated_report_with_attachment(identity_database, tmp_path)
    with identity_database() as db:
        # Lotto 2 / MB-15: preserved as an explicitly acknowledged historical consultation; an ordinary open is refused
        assert documents.download(db, doctor, document_id, acknowledge_invalidated=True)[0] == PDF
    with identity_database() as db, pytest.raises(DocumentSourceInvalidatedError):
        documents.download(db, doctor, document_id)
    with identity_database() as db:
        detail = reports.authorized(db, doctor, row.public_id)
        assert detail.status == "ENTERED_IN_ERROR"


@pytest.mark.parametrize("role", ["PATIENT", "RECEPTION", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN"])
def test_attachment_of_an_invalidated_report_is_not_downloadable_by_other_roles(identity_database, tmp_path, role) -> None:
    from dataclasses import replace
    from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError

    fixture, doctor, _reports, documents, _row, document_id = _invalidated_report_with_attachment(identity_database, tmp_path)
    other = replace(fixture.principal, active_role_code=role, permissions=frozenset({"document.read", "report.read"}))
    with identity_database() as db, pytest.raises((ResourceNotFoundError, ForbiddenError)):
        documents.download(db, other, document_id)
