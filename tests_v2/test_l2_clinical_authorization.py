"""Lotto 2 — clinical authorization and data access (SEC-02, SEC-04, MB-14, MB-15, F-A site scope, denial audit).

Policies (ADR-038): drafts belong to their author; a care relationship never grants another author's draft or a
never-finalized report. A NURSE sees only what the assigned task needs: observations of the assigned encounter, the
patient's allergies (clinical alert) and, with CLINICAL_RECORD, current problems and medications. The report list
obeys the same predicate as detail and download, before pagination. An attachment of an invalidated report is served
only as an explicitly acknowledged historical consultation, decided server-side in the same transaction.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from decimal import Decimal
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import DocumentSourceInvalidatedError, ForbiddenError, ResourceNotFoundError
from app.v2.organization.models import ClinicalCode
from app.v2.reports.service import ReportService
from tests_v2.identity_support import NOW
from tests_v2.l2_support import (audit_rows, documents_for, encounter_of, end_assignments, longitudinal, nurse, other_location,
                                 revoke_relationship, role_permissions, second_doctor, upload_to_current_version)
from tests_v2.test_c012_final import _codes, _eie, _second_encounter, _started
from tests_v2.test_reports_documents import PDF, change, setup_report

DENIED = (ResourceNotFoundError, ForbiddenError)


# ------------------------------------------------------------------ B1 / SEC-02: drafts of other doctors
def _draft_with_other_doctor(factory, tmp_path):
    fixture, author, reports, row = setup_report(factory)
    documents = documents_for(reports, tmp_path)
    other, practitioner_id = second_doctor(factory, fixture, email="dottoressa.l2@example.com", code="DOC-L2", location_id=fixture.location_id)
    relationship = longitudinal(factory, fixture, practitioner_id)
    return fixture, author, reports, documents, row, other, relationship


def test_longitudinal_relationship_does_not_grant_another_authors_draft(identity_database, tmp_path) -> None:
    _fixture, author, reports, documents, row, other, _rel = _draft_with_other_doctor(identity_database, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db:
        assert reports.read(db, author, row.public_id)["status"] == "DRAFT"  # the author keeps access
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, other, row.public_id)  # SEC-02: was 200 with the draft body
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, other, document)  # attachment of another author's draft
    with identity_database() as db:
        assert documents.download(db, author, document)[0] == PDF
    with identity_database() as db, pytest.raises(DENIED):
        reports.mutate(db, other, public_id=row.public_id, expected_version=row.version, action="draft", body="tentativo")
    with identity_database() as db, pytest.raises(DENIED):
        reports.mutate(db, other, public_id=row.public_id, expected_version=row.version, action="finalize")


def test_a_never_finalized_report_invalidated_as_draft_stays_private_to_its_author(identity_database, tmp_path) -> None:
    _fixture, author, reports, _documents, row, other, _rel = _draft_with_other_doctor(identity_database, tmp_path)
    row = change(identity_database, reports, author, row, "entered-in-error", reason_code="DRAFT_ERROR")
    assert row.status == "ENTERED_IN_ERROR"
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, other, row.public_id)  # its only version is a DRAFT body
    with identity_database() as db:
        assert reports.read(db, author, row.public_id)["status"] == "ENTERED_IN_ERROR"


def test_longitudinal_doctor_keeps_reading_finalized_reports_until_revocation(identity_database, tmp_path) -> None:
    _fixture, author, reports, documents, row, other, relationship = _draft_with_other_doctor(identity_database, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db:
        detail = reports.read(db, other, row.public_id)
    assert detail["status"] == "FINAL" and [v["status"] for v in detail["versions"]] == ["FINAL"]  # legitimate continuity
    with identity_database() as db:
        assert documents.download(db, other, document)[0] == PDF
    revoke_relationship(identity_database, relationship)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, other, row.public_id)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, other, document)


def test_report_list_never_contains_what_the_detail_refuses(identity_database, tmp_path) -> None:
    fixture, author, reports, _documents, row, other, _rel = _draft_with_other_doctor(identity_database, tmp_path)
    for principal in (author, other):
        with identity_database() as db:
            items, total = reports.list(db, principal, page=1, page_size=100)
        assert total == len(items)
        for item in items:
            with identity_database() as db:
                reports.read(db, principal, item["public_id"])  # must not raise


# ------------------------------------------------------------------ F-A: the relationship's site scope applies to reports
def test_relationship_snapshotted_to_another_site_does_not_open_reports_of_this_site(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, author, row, "finalize")
    site_b, _ = other_location(identity_database, fixture.organization_id, "L2-SITE-B")
    other, practitioner_id = second_doctor(identity_database, fixture, email="sede.b.l2@example.com", code="DOC-L2B", location_id=fixture.location_id)
    longitudinal(identity_database, fixture, practitioner_id, location_id=site_b)  # continuity granted at site B only
    clinical = ClinicalRecordService(reports.clock, reports.audit, reports.clinical.encounters, reports.clinical.relationships)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, other, fixture.patient_public_id, request_id=None)  # dossier already applies the site scope
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, other, row.public_id)  # the report detail must apply it too


# ------------------------------------------------------------------ B2 / SEC-04: nurse perimeter
def _nurse_scenario(factory):
    fixture, doctor, appointments, relationships, encounters, clinical, _appointment, first = _started(factory)
    hr, pen = _codes(factory, fixture)
    with factory.begin() as db:
        cond = ClinicalCode(organization_id=fixture.organization_id, category="PROBLEM", system="urn:salus:demo", code="PB-L2",
                            version_label="1", display="Problema sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        med = ClinicalCode(organization_id=fixture.organization_id, category="MEDICATION", system="urn:salus:demo", code="MD-L2",
                           version_label="1", display="Farmaco sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([cond, med]); db.flush(); cond_id, med_id = cond.public_id, med.public_id
    with factory() as db:  # E0: previous encounter of another episode, not assigned to the nurse
        old_obs = clinical.create_observation(db, doctor, encounter_public_id=first.public_id, clinical_code_public_id=hr, value_type="QUANTITY",
                                              value_numeric=Decimal("71"), unit_code="/min", effective_at=NOW - timedelta(hours=2), status="FINAL", request_id=None)
    for kind, code, payload in (("allergy", pen, {"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}),
                                ("problem", cond_id, {"status": "ACTIVE"}), ("medication", med_id, {"status": "ACTIVE"})):
        with factory() as db:
            clinical.create_assertion(db, doctor, kind=kind, encounter_public_id=first.public_id, clinical_code_public_id=code, payload=payload, request_id=None)
    second = _second_encounter(factory, fixture, doctor, appointments, encounters)
    with factory() as db:  # E1: the assigned encounter
        new_obs = clinical.create_observation(db, doctor, encounter_public_id=second.public_id, clinical_code_public_id=hr, value_type="QUANTITY",
                                              value_numeric=Decimal("88"), unit_code="/min", effective_at=NOW - timedelta(minutes=5), status="FINAL", request_id=None)
    return fixture, doctor, encounters, clinical, first, second, old_obs, new_obs


@pytest.mark.parametrize("scope", ["VITAL_SIGNS", "CLINICAL_RECORD"])
def test_nurse_dossier_is_limited_to_the_assigned_task(identity_database, scope) -> None:
    fixture, doctor, _encounters, clinical, _first, second, old_obs, new_obs = _nurse_scenario(identity_database)
    assigned = nurse(identity_database, fixture, second, scope, email=f"nurse.{scope.lower()}.l2@example.com", code=f"N-{scope[:4]}")
    with identity_database() as db:
        dossier = clinical.dossier(db, assigned, fixture.patient_public_id, request_id=None)
    observations = {o["public_id"] for o in dossier["observations"]}
    assert str(new_obs.public_id) in observations  # the assigned encounter
    assert str(old_obs.public_id) not in observations  # SEC-04: no longitudinal history from another encounter
    assert [a["assertion"] for a in dossier["allergies"]] == ["PRESENT"]  # clinical alert stays visible
    if scope == "VITAL_SIGNS":
        assert dossier["problems"] == [] and dossier["medications"] == []
    else:
        assert len(dossier["problems"]) == 1 and len(dossier["medications"]) == 1
    with identity_database() as db:  # the doctor's longitudinal dossier is unchanged
        full = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)
    assert {str(old_obs.public_id), str(new_obs.public_id)} <= {o["public_id"] for o in full["observations"]}


@pytest.mark.parametrize("state", ["ended_assignment", "invalidated_encounter", "unassigned"])
def test_nurse_without_a_live_assignment_gets_no_dossier(identity_database, state) -> None:
    fixture, doctor, encounters, clinical, _first, second, _old, _new = _nurse_scenario(identity_database)
    scope = None if state == "unassigned" else "VITAL_SIGNS"
    assigned = nurse(identity_database, fixture, second, scope, email=f"nurse.{state}.l2@example.com", code=f"N-{state[:6]}")
    if state == "ended_assignment":
        end_assignments(identity_database, second)
    elif state == "invalidated_encounter":
        _eie(identity_database, encounters, doctor, second)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, assigned, fixture.patient_public_id, request_id=None)


# ------------------------------------------------------------------ B3 / MB-14: nurse report list
def _report_on_encounter_with_nurses(factory, tmp_path):
    fixture, author, reports, row = setup_report(factory)
    row = change(factory, reports, author, row, "finalize")
    encounter = encounter_of(factory, row)
    vital = nurse(factory, fixture, encounter, "VITAL_SIGNS", email="nurse.vital.list.l2@example.com", code="N-VS-L")
    record = nurse(factory, fixture, encounter, "CLINICAL_RECORD", email="nurse.record.list.l2@example.com", code="N-CR-L")
    return fixture, author, reports, row, encounter, vital, record


def test_vital_signs_nurse_receives_no_report_metadata(identity_database, tmp_path) -> None:
    _fixture, _author, reports, row, encounter, vital, record = _report_on_encounter_with_nurses(identity_database, tmp_path)
    with identity_database() as db:
        items, total = reports.list(db, vital, page=1, page_size=25, encounter_public_id=encounter.public_id)
    assert (items, total) == ([], 0)  # MB-14: was 200 with type, status and date
    with identity_database() as db:
        items, total = reports.list(db, vital, page=1, page_size=25, status="FINAL")
    assert (items, total) == ([], 0)  # count and filters obey the same predicate
    with identity_database() as db:
        items, total = reports.list(db, record, page=1, page_size=25, encounter_public_id=encounter.public_id)
    assert total == 1 and items[0]["public_id"] == str(row.public_id)


def test_nurse_list_count_and_pages_exclude_drafts(identity_database, tmp_path) -> None:
    fixture, author, reports, row, encounter, _vital, record = _report_on_encounter_with_nurses(identity_database, tmp_path)
    with identity_database() as db:  # a second report kept as draft by its author
        reports.create(db, author, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Bozza sintetica", request_id=None)
    with identity_database() as db:
        page1, total = reports.list(db, record, page=1, page_size=1, encounter_public_id=encounter.public_id)
    with identity_database() as db:
        page2, _ = reports.list(db, record, page=2, page_size=1, encounter_public_id=encounter.public_id)
    assert total == 1 and len(page1) == 1 and page2 == []  # the draft is neither counted nor paged
    with identity_database() as db:
        assert reports.read(db, record, row.public_id)["status"] == "FINAL"


# ------------------------------------------------------------------ B4 / MB-15: server-side guard on invalidated attachments
def _invalidated_with_attachment(factory, tmp_path):
    fixture, author, reports, row = setup_report(factory)
    documents = documents_for(reports, tmp_path)
    row = change(factory, reports, author, row, "finalize")
    document = upload_to_current_version(factory, documents, author, row)
    return fixture, author, reports, documents, row, document


def test_ordinary_open_of_an_invalidated_attachment_is_refused_and_audited(identity_database, tmp_path) -> None:
    fixture, author, reports, documents, row, document = _invalidated_with_attachment(identity_database, tmp_path)
    with identity_database() as db:
        assert documents.download(db, author, document)[0] == PDF  # valid report: ordinary open
    change(identity_database, reports, author, row, "entered-in-error", reason_code="WRONG_PATIENT")
    with identity_database() as db, pytest.raises(DocumentSourceInvalidatedError):
        documents.download(db, author, document)  # stale page: ordinary open refused server-side
    with identity_database() as db:
        data = documents.download(db, author, document, acknowledge_invalidated=True)[0]
    assert data == PDF  # legitimate, explicitly acknowledged historical consultation
    events = audit_rows(identity_database, event_code="DOCUMENT_DOWNLOAD", target_public_id=document)
    assert [(o, m.get("reason_code")) for o, _r, m in events] == [
        ("SUCCESS", None), ("DENIED", "SOURCE_INVALIDATED"), ("SUCCESS", "HISTORICAL_ACKNOWLEDGED")]


def test_acknowledgement_does_not_widen_access(identity_database, tmp_path) -> None:
    fixture, author, reports, documents, row, document = _invalidated_with_attachment(identity_database, tmp_path)
    change(identity_database, reports, author, row, "entered-in-error", reason_code="WRONG_PATIENT")
    encounter = encounter_of(identity_database, row)
    vital = nurse(identity_database, fixture, encounter, "VITAL_SIGNS", email="nurse.ack.l2@example.com", code="N-ACK")
    patient_role = replace(fixture.principal, active_role_code="PATIENT", permissions=role_permissions(identity_database, "PATIENT"))
    for outsider in (vital, patient_role):
        with identity_database() as db, pytest.raises(DENIED):
            documents.download(db, outsider, document, acknowledge_invalidated=True)


def test_invalidation_and_download_are_serialized(identity_database, tmp_path) -> None:
    """The download decides on the report status under a row lock: a concurrent invalidation waits (no stale open)."""
    fixture, author, reports, documents, row, document = _invalidated_with_attachment(identity_database, tmp_path)
    original_read = documents.storage.read
    observed = {}

    def read_while_invalidating(stored):
        with identity_database() as other:
            other.execute(text("SET lock_timeout = '300ms'"))
            try:
                other.execute(text("UPDATE reports SET status = status WHERE id = :id"), {"id": row.id})
                observed["blocked"] = False
            except Exception as exc:  # lock timeout: the report row is held by the download transaction
                observed["blocked"] = "lock" in str(exc).lower()
            other.rollback()
        return original_read(stored)

    documents.storage.read = read_while_invalidating
    try:
        with identity_database() as db:
            assert documents.download(db, author, document)[0] == PDF
    finally:
        documents.storage.read = original_read
    assert observed == {"blocked": True}


# ------------------------------------------------------------------ B6: denied sensitive reads are audited without content
def test_denied_report_and_document_reads_are_audited_without_clinical_content(identity_database, tmp_path) -> None:
    _fixture, author, reports, documents, row, other, _rel = _draft_with_other_doctor(identity_database, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, other, row.public_id, request_id="l2-denied-read")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, other, document, request_id="l2-denied-download")
    report_events = audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=row.public_id)
    document_events = audit_rows(identity_database, event_code="ACCESS_DENIED", target_public_id=document)
    assert report_events == [("DENIED", "DOCTOR", {"permission_code": "report.read", "reason_code": "OUT_OF_SCOPE"})]
    assert document_events == [("DENIED", "DOCTOR", {"permission_code": "document.read", "reason_code": "OUT_OF_SCOPE"})]
