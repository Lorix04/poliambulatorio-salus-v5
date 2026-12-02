"""Lotto 4 B3 — privacy and audit.

L3-BL-C1: the Patient access log must not reveal accesses to documents the Patient cannot know: attachments of a report
version that was never released (draft, or invalidated before release). Filters apply before count and pagination; the
internal audit keeps every event (never deleted or rewritten).
"""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

from sqlalchemy import func, select

from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.service import PrivacyService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.l2_support import documents_for, role_permissions, upload_to_current_version
from tests_v2.test_reports_documents import change, setup_report


def _patient_log(factory, fixture):
    with factory.begin() as db:
        if db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.patient_id == fixture.patient_id)) is None:
            db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=fixture.principal.user_id, status="ACTIVE",
                                      created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
    patient = replace(fixture.principal, active_role_code="PATIENT",
                      permissions=role_permissions(factory, "PATIENT") | {"privacy.read.own"})
    privacy = PrivacyService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    entries, total = privacy.access_log(factory(), patient, page=1, page_size=100)
    assert total == len(entries)  # count and page use the same filtered statement
    return [e["event_code"] for e in entries]


def _download(factory, documents, principal, document: UUID, *, acknowledge=False) -> None:
    with factory() as db:
        documents.download(db, principal, document, acknowledge_invalidated=acknowledge)


def _internal_audit_count(factory, document: UUID) -> int:
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "DOCUMENT_DOWNLOAD", AuditEvent.target_public_id == document)) or 0


def test_attachment_of_a_never_released_draft_is_not_in_the_patient_log(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    _download(identity_database, documents, author, document)
    assert "DOCUMENT_DOWNLOAD" not in _patient_log(identity_database, fixture)  # RED: leaked before Lotto 4
    assert _internal_audit_count(identity_database, document) == 1  # internal audit preserved


def test_attachment_of_a_report_invalidated_before_release_is_not_in_the_patient_log(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    change(identity_database, reports, author, row, "entered-in-error", reason_code="DRAFT_ERROR")
    _download(identity_database, documents, author, document, acknowledge=True)  # historical consultation by the author
    assert "DOCUMENT_DOWNLOAD" not in _patient_log(identity_database, fixture)  # RED: leaked before Lotto 4
    assert _internal_audit_count(identity_database, document) == 1


def test_attachments_of_released_versions_are_in_the_patient_log(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    final_document = upload_to_current_version(identity_database, documents, author, row, name="final.pdf")
    _download(identity_database, documents, author, final_document)
    row = change(identity_database, reports, author, row, "amendments", body="Corrected result", reason_code="CORRECTION", base_version=1)
    amended_document = upload_to_current_version(identity_database, documents, author, row, name="amended.pdf")
    _download(identity_database, documents, author, amended_document)
    assert _patient_log(identity_database, fixture).count("DOCUMENT_DOWNLOAD") == 2  # finalized + amended: disclosed


def test_attachment_of_a_report_invalidated_after_release_stays_in_the_patient_log(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    _download(identity_database, documents, author, document)
    change(identity_database, reports, author, row, "entered-in-error", reason_code="WRONG_PATIENT")
    _download(identity_database, documents, author, document, acknowledge=True)
    assert _patient_log(identity_database, fixture).count("DOCUMENT_DOWNLOAD") == 2  # the patient knew the released report


def test_draft_attachment_access_appears_only_after_the_draft_is_released(identity_database, tmp_path) -> None:
    # Documented choice (C1-b): visibility is evaluated when the log is read, as for REPORT_READ (Lotto 2, S-F6).
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    _download(identity_database, documents, author, document)
    assert "DOCUMENT_DOWNLOAD" not in _patient_log(identity_database, fixture)
    change(identity_database, reports, author, row, "finalize")  # the same version becomes FINAL
    assert "DOCUMENT_DOWNLOAD" in _patient_log(identity_database, fixture)


# ------------------------------------------------------------------ L2-BL-03: refused dossier / encounter reads are audited
import pytest  # noqa: E402

from app.v2.identity.errors import ResourceNotFoundError  # noqa: E402
from tests_v2.l2_support import (audit_rows, end_assignments, longitudinal, nurse, other_location, other_organization,  # noqa: E402
                                 revoke_relationship, second_doctor)
from tests_v2.test_c012_final import _started  # noqa: E402


def _deny_case(factory, case):
    fixture, doctor, _appointments, _relationships, encounters, clinical, _appointment, encounter = _started(factory)
    if case == "doctor_without_relationship":
        principal, _p = second_doctor(factory, fixture, email="l4.norel@example.com", code="L4-NR", location_id=fixture.location_id)
    elif case == "doctor_revoked_relationship":
        principal, practitioner = second_doctor(factory, fixture, email="l4.rev@example.com", code="L4-RV", location_id=fixture.location_id)
        revoke_relationship(factory, longitudinal(factory, fixture, practitioner))
    elif case == "doctor_other_site":
        _loc_id, _loc_public = other_location(factory, fixture.organization_id, "L4-OTHER")
        principal, practitioner = second_doctor(factory, fixture, email="l4.site@example.com", code="L4-ST", location_id=_loc_id)
        longitudinal(factory, fixture, practitioner, location_id=fixture.location_id)  # relationship of site A, doctor at site B
    elif case == "doctor_other_organization":
        org_id, loc_id = other_organization(factory, "L4ORG")
        principal, _p = second_doctor(factory, fixture, email="l4.org@example.com", code="L4-OG", location_id=loc_id, organization_id=org_id)
    elif case == "nurse_without_assignment":
        principal = nurse(factory, fixture, encounter, None, email="l4.nurse.none@example.com", code="L4-NN")
    elif case == "nurse_assignment_ended":
        principal = nurse(factory, fixture, encounter, "CLINICAL_RECORD", email="l4.nurse.end@example.com", code="L4-NE")
        end_assignments(factory, encounter)
    else:
        raise AssertionError(case)
    return fixture, clinical, encounters, encounter, principal


DENY_CASES = ["doctor_without_relationship", "doctor_revoked_relationship", "doctor_other_site", "doctor_other_organization",
              "nurse_without_assignment", "nurse_assignment_ended"]


@pytest.mark.parametrize("case", DENY_CASES)
def test_refused_dossier_read_is_audited_without_clinical_content(identity_database, case) -> None:
    fixture, clinical, _encounters, _encounter, principal = _deny_case(identity_database, case)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, principal, fixture.patient_public_id, request_id=f"l4-deny-{case}")
    rows = audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=fixture.patient_public_id)
    assert rows == [("DENIED", principal.active_role_code,
                     {"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})]
    assert "ACCESS_DENIED" not in _patient_log(identity_database, fixture)  # never shown to the patient


@pytest.mark.parametrize("case", ["doctor_without_relationship", "doctor_other_organization", "nurse_assignment_ended"])
def test_refused_encounter_read_is_audited_without_clinical_content(identity_database, case) -> None:
    fixture, _clinical, encounters, encounter, principal = _deny_case(identity_database, case)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, principal, encounter.public_id, request_id=f"l4-deny-enc-{case}")
    rows = audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=encounter.public_id)
    assert rows == [("DENIED", principal.active_role_code,
                     {"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})]


def test_refused_read_of_an_unknown_patient_does_not_reveal_existence(identity_database) -> None:
    # Same 404 and the same constant metadata whether the patient exists elsewhere or not at all.
    from uuid import uuid4
    fixture, clinical, _encounters, _encounter, principal = _deny_case(identity_database, "doctor_without_relationship")
    unknown = uuid4()
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, principal, unknown, request_id="l4-deny-unknown")
    assert audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=unknown) == [
        ("DENIED", "DOCTOR", {"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})]


def test_refused_read_of_an_unknown_encounter_does_not_reveal_existence(identity_database) -> None:
    # Independent review F6: the same 404 and constant metadata for an encounter id that does not exist at all.
    from uuid import uuid4
    _fixture, _clinical, encounters, _encounter, principal = _deny_case(identity_database, "doctor_without_relationship")
    unknown = uuid4()
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, principal, unknown, request_id="l4-deny-unknown-encounter")
    assert audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=unknown) == [
        ("DENIED", "DOCTOR", {"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})]
