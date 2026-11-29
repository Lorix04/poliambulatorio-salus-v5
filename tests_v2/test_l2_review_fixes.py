"""Lotto 2 — fixes from the independent security and clinical-safety reviews (RED first).

S-F1: a CLINICAL_RECORD nurse receives only CURRENT problems and medications (ADR-038 §2), not resolved/completed history.
S-F3: the attachment decision locks the report rows BEFORE the visibility check (no race), and a PATIENT can never use the
      historical acknowledgement.
S-F2: the patient access log lists only successful accesses (a refused download is not an access).
S-F6: a report never released (draft, or invalidated while draft) is invisible to the patient portal: list, detail, access log.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from datetime import timedelta

import pytest
from sqlalchemy import text

from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import ClinicalCode
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.service import PrivacyService
from app.v2.shared.clock import FrozenClock
from app.v2.identity.audit import AuditWriter
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.l2_support import documents_for, encounter_of, nurse, role_permissions, upload_to_current_version
from tests_v2.test_c012_final import _started
from tests_v2.test_reports_documents import PDF, change, setup_report


def _patient_of(factory, fixture):
    with factory.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=fixture.principal.user_id, status="ACTIVE",
                                  created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
    return replace(fixture.principal, active_role_code="PATIENT", permissions=role_permissions(factory, "PATIENT"))


def test_clinical_record_nurse_receives_only_current_problems_and_medications(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, _encounters, clinical, _appointment, encounter = _started(identity_database)
    with identity_database.begin() as db:
        cond = ClinicalCode(organization_id=fixture.organization_id, category="PROBLEM", system="urn:salus:demo", code="PB-RF",
                            version_label="1", display="Problema sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        med = ClinicalCode(organization_id=fixture.organization_id, category="MEDICATION", system="urn:salus:demo", code="MD-RF",
                           version_label="1", display="Farmaco sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([cond, med]); db.flush(); cond_id, med_id = cond.public_id, med.public_id
    for kind, code, status in (("problem", cond_id, "ACTIVE"), ("problem", cond_id, "RESOLVED"),
                               ("medication", med_id, "ACTIVE"), ("medication", med_id, "COMPLETED")):
        with identity_database() as db:
            clinical.create_assertion(db, doctor, kind=kind, encounter_public_id=encounter.public_id, clinical_code_public_id=code,
                                      payload={"status": status}, request_id=None)
    assigned = nurse(identity_database, fixture, encounter, "CLINICAL_RECORD", email="nurse.current.rf@example.com", code="N-CUR-RF")
    with identity_database() as db:
        dossier = clinical.dossier(db, assigned, fixture.patient_public_id, request_id=None)
    assert [p["status"] for p in dossier["problems"]] == ["ACTIVE"]
    assert [m["status"] for m in dossier["medications"]] == ["ACTIVE"]
    with identity_database() as db:  # the doctor keeps the full history
        full = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)
    assert sorted(p["status"] for p in full["problems"]) == ["ACTIVE", "RESOLVED"]


def test_attachment_decision_locks_the_report_before_the_visibility_check(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    original = reports.authorized
    observed = {}

    def authorized_while_invalidating(db, principal, public_id, *, write=False):
        with identity_database() as other:
            other.execute(text("SET lock_timeout = '300ms'"))
            try:
                other.execute(text("UPDATE reports SET status = status WHERE id = :id"), {"id": row.id})
                observed["blocked"] = False
            except Exception as exc:
                observed["blocked"] = "lock" in str(exc).lower()
            other.rollback()
        return original(db, principal, public_id, write=write)

    reports.authorized = authorized_while_invalidating
    try:
        with identity_database() as db:
            assert documents.download(db, author, document)[0] == PDF
    finally:
        reports.authorized = original
    assert observed == {"blocked": True}


def test_patient_can_never_use_the_historical_acknowledgement(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    patient = _patient_of(identity_database, fixture)
    with identity_database() as db:
        assert documents.download(db, patient, document, acknowledge_invalidated=True)[0] == PDF  # valid: ordinary bytes
    change(identity_database, reports, author, row, "entered-in-error", reason_code="WRONG_PATIENT")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, patient, document, acknowledge_invalidated=True)


def test_never_released_report_is_invisible_to_the_patient_portal(identity_database, tmp_path) -> None:
    fixture, author, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, author, row, "entered-in-error", reason_code="DRAFT_ERROR")  # invalidated as draft
    with identity_database() as db:
        reports.read(db, author, row.public_id, request_id="author-read")  # author's REPORT_READ on the never-released report
    patient = _patient_of(identity_database, fixture)
    with identity_database() as db:
        items, total = reports.list(db, patient, page=1, page_size=25)
    assert (items, total) == ([], 0)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, patient, row.public_id)
    privacy = PrivacyService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    log_principal = replace(patient, permissions=patient.permissions | {"privacy.read.own"})
    entries, _ = privacy.access_log(identity_database(), log_principal, page=1, page_size=50)
    assert [e for e in entries if e["event_code"] == "REPORT_READ"] == []  # the author's draft read is not disclosed


def test_patient_access_log_lists_only_successful_accesses(identity_database) -> None:
    fixture, author, _reports, _row = setup_report(identity_database)
    patient = _patient_of(identity_database, fixture)
    with identity_database.begin() as db:
        for outcome in ("SUCCESS", "DENIED"):
            db.add(AuditEvent(occurred_at=NOW, event_code="DOCUMENT_DOWNLOAD", outcome=outcome, actor_user_id=author.user_id,
                              active_role_code="DOCTOR", target_type="Patient", target_public_id=fixture.patient_public_id,
                              request_id=None, metadata_json={}, schema_version=1))
    privacy = PrivacyService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    log_principal = replace(patient, permissions=patient.permissions | {"privacy.read.own"})
    entries, total = privacy.access_log(identity_database(), log_principal, page=1, page_size=50)
    downloads = [e for e in entries if e["event_code"] == "DOCUMENT_DOWNLOAD"]
    assert len(downloads) == 1 and total == len(entries)
