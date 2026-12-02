"""Lotto 4 B2 — clinical document integrity.

L2-BL-04: a document has exactly one ACTIVE link (the documented model is Document XOR Patient/Encounter/ReportVersion);
visibility is the OR of the active links, so a second active link would let the weakest link open the document.
L2-BL-05: an attachment linked directly to an Encounter that is ENTERED_IN_ERROR follows the same rule as report
attachments (ADR-038 §4): ordinary open refused (409 DOCUMENT_SOURCE_INVALIDATED), explicit historical consultation
by an authorized clinician audited, never for the Patient, decided under a lock shared with the invalidation.
"""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.v2.clinical.models import Encounter
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.documents.models import DocumentLink
from app.v2.identity.errors import DocumentSourceInvalidatedError, ForbiddenError, InvalidStateError, ResourceNotFoundError
from app.v2.reports.service import ReportService
from tests_v2.l2_support import audit_rows, documents_for, longitudinal, role_permissions
from tests_v2.test_c012_final import _eie
from tests_v2.test_encounters import checked_in
from tests_v2.test_reports_documents import PDF

DENIED = (ResourceNotFoundError, ForbiddenError)


def _encounter_with_attachment(factory, tmp_path):
    fixture, doctor, _appointments, relationships, encounters, _appointment, encounter = checked_in(factory)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read", "document.upload", "document.read"})
    with factory() as db:
        encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    documents = documents_for(reports, tmp_path)
    with factory() as db:
        result = documents.upload(db, doctor, target_type="Encounter", target_public_id=encounter.public_id, kind="CLINICAL",
                                  category=None, data=PDF, filename="encounter.pdf", declared_mime="application/pdf")
    return fixture, doctor, encounters, documents, encounter, UUID(result["public_id"])


# ------------------------------------------------------------------ L2-BL-05
def test_responsible_doctor_without_another_relationship_loses_access_after_invalidation(identity_database, tmp_path) -> None:
    # By design (ADR-037): invalidating the encounter revokes the appointment's care relationship.
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    _eie(identity_database, encounters, doctor, encounter)
    for acknowledge in (False, True):
        with identity_database() as db, pytest.raises(DENIED):
            documents.download(db, doctor, document, acknowledge_invalidated=acknowledge)


def test_ordinary_open_of_an_invalidated_encounter_attachment_is_refused_and_audited(identity_database, tmp_path) -> None:
    # The gap: a doctor who keeps another valid relationship (here LONGITUDINAL) opened it as if it were valid.
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    longitudinal(identity_database, fixture, fixture.practitioner_id)
    with identity_database() as db:
        assert documents.download(db, doctor, document)[0] == PDF  # valid encounter: ordinary open
    _eie(identity_database, encounters, doctor, encounter)
    with identity_database() as db, pytest.raises(DocumentSourceInvalidatedError):
        documents.download(db, doctor, document)  # stale page: refused server-side
    with identity_database() as db:
        assert documents.download(db, doctor, document, acknowledge_invalidated=True)[0] == PDF
    events = audit_rows(identity_database, event_code="DOCUMENT_DOWNLOAD", target_public_id=document)
    assert [(o, m.get("reason_code")) for o, _r, m in events] == [
        ("SUCCESS", None), ("DENIED", "SOURCE_INVALIDATED"), ("SUCCESS", "HISTORICAL_ACKNOWLEDGED")]


def test_patient_never_opens_an_invalidated_encounter_attachment(identity_database, tmp_path) -> None:
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    _eie(identity_database, encounters, doctor, encounter)
    patient_role = replace(fixture.principal, active_role_code="PATIENT", permissions=role_permissions(identity_database, "PATIENT"))
    for acknowledge in (False, True):
        with identity_database() as db, pytest.raises(DENIED):
            documents.download(db, patient_role, document, acknowledge_invalidated=acknowledge)


def test_upload_to_an_invalidated_encounter_is_refused(identity_database, tmp_path) -> None:
    fixture, doctor, encounters, documents, encounter, _document = _encounter_with_attachment(identity_database, tmp_path)
    _eie(identity_database, encounters, doctor, encounter)
    with identity_database() as db, pytest.raises((InvalidStateError, *DENIED)):
        documents.upload(db, doctor, target_type="Encounter", target_public_id=encounter.public_id, kind="CLINICAL",
                         category=None, data=PDF, filename="late.pdf", declared_mime="application/pdf")


def test_encounter_invalidation_and_attachment_download_are_serialized(identity_database, tmp_path) -> None:
    """The download decides on the encounter status under a shared row lock: a concurrent invalidation waits."""
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    original_read = documents.storage.read
    observed = {}

    def read_while_invalidating(stored):
        with identity_database() as other:
            other.execute(text("SET lock_timeout = '300ms'"))
            try:
                other.execute(text("UPDATE encounters SET status = status WHERE id = :id"), {"id": encounter.id})
                observed["blocked"] = False
            except Exception as exc:
                observed["blocked"] = "lock" in str(exc).lower()
            other.rollback()
        return original_read(stored)

    documents.storage.read = read_while_invalidating
    try:
        with identity_database() as db:
            assert documents.download(db, doctor, document)[0] == PDF
    finally:
        documents.storage.read = original_read
    assert observed == {"blocked": True}


# ------------------------------------------------------------------ L2-BL-04
def test_a_document_cannot_have_a_second_active_link(identity_database, tmp_path) -> None:
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    with identity_database() as db:
        row = db.scalar(select(DocumentLink).where(DocumentLink.status == "ACTIVE"))
        document_id = row.document_id
        patient_id = db.get(Encounter, encounter.id).patient_id
    with identity_database.begin() as db, pytest.raises(IntegrityError):
        db.add(DocumentLink(document_id=document_id, patient_id=patient_id))  # e.g. a future relink or a bad import
        db.flush()


def test_a_revoked_second_link_is_still_allowed(identity_database, tmp_path) -> None:
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    with identity_database() as db:
        document_id = db.scalar(select(DocumentLink.document_id).where(DocumentLink.status == "ACTIVE"))
        patient_id = db.get(Encounter, encounter.id).patient_id
    with identity_database.begin() as db:
        db.add(DocumentLink(document_id=document_id, patient_id=patient_id, status="REVOKED"))
    with identity_database() as db:
        assert len(list(db.scalars(select(DocumentLink).where(DocumentLink.document_id == document_id)))) == 2


def test_migration_preflight_stops_on_existing_duplicate_active_links(identity_database, tmp_path) -> None:
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "migrations/versions/20261129_0019_document_single_active_link.py"
    spec = importlib.util.spec_from_file_location("l4_migration_0019", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    fixture, doctor, encounters, documents, encounter, document = _encounter_with_attachment(identity_database, tmp_path)
    with identity_database() as db:
        document_id = db.scalar(select(DocumentLink.document_id).where(DocumentLink.status == "ACTIVE"))
        patient_id = db.get(Encounter, encounter.id).patient_id
        db.execute(text("DROP INDEX uq_document_links_one_active"))  # simulate a pre-0019 database with a duplicate
        db.add(DocumentLink(document_id=document_id, patient_id=patient_id))
        db.flush()
        with pytest.raises(RuntimeError, match="review them manually"):
            module.assert_no_duplicate_active_links(db.connection())
        db.rollback()  # transactional DDL: the index and the data are back as before
    with identity_database() as db:
        assert db.scalar(text("SELECT count(*) FROM pg_indexes WHERE indexname = 'uq_document_links_one_active'")) == 1
