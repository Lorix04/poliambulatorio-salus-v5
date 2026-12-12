"""C05 SEC-F1 — report and document writes are bound to the encounter's own care relationship.

care-relationship-policy.md: after FOLLOW_UP expires "quella relazione non concede più alcuna capability", and a
LONGITUDINAL relationship "non abilita report o modifiche senza episodio". Before C05 the report context checked the
relationship at patient level, so any other relationship with the patient (e.g. LONGITUDINAL) reopened report
creation, draft editing, finalization and uploads on an old COMPLETED encounter whose FOLLOW_UP had expired.

Amendment and entered-in-error of an already released report follow the same rule (user decision D-C05-02,
2026-12-10: "Block like other writes"): without a valid relationship bound to the encounter there is no report write.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.v2.clinical.models import CareRelationship
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.reports.models import Report, ReportVersion
from app.v2.reports.service import ReportService
from app.v2.shared.clock import FrozenClock
from tests_v2.l2_support import documents_for, encounter_of
from tests_v2.test_encounters import VISIT_NOW, phase9_services
from tests_v2.test_reports_documents import PDF, setup_report

AFTER_WINDOW = VISIT_NOW + timedelta(days=31)


def _completed_with_longitudinal(factory, tmp_path):
    fixture, doctor, reports, draft = setup_report(factory)
    encounter = encounter_of(factory, draft)
    with factory() as db:
        reports.clinical.encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, request_id=None)
    with factory.begin() as db:
        # A LONGITUDINAL relationship of the same doctor at the same site, valid well beyond the FOLLOW_UP window.
        db.add(CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id,
                                practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                                scope_level="LOCATION", source="MANUAL", scope="LONGITUDINAL", status="ACTIVE",
                                valid_from=VISIT_NOW - timedelta(days=1), valid_until=VISIT_NOW + timedelta(days=200),
                                created_by=fixture.principal.user_id, version=1, created_at=VISIT_NOW, updated_at=VISIT_NOW))
    later_appointments, later_relationships, later_encounters = phase9_services(FrozenClock(AFTER_WINDOW))
    later = ReportService(later_encounters.clock, later_encounters.audit, ClinicalReportContext(later_encounters, later_relationships))
    return fixture, doctor, reports, later, draft, encounter


def test_follow_up_window_is_the_only_door_to_report_writes_on_a_completed_encounter(identity_database, tmp_path) -> None:
    _fixture, doctor, reports, later, draft, encounter = _completed_with_longitudinal(identity_database, tmp_path)
    with identity_database() as db:  # control: inside the FOLLOW_UP window the responsible doctor may still write
        inside = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="FOLLOWUP", body="Synthetic follow-up")
    assert inside.status == "DRAFT"
    with identity_database() as db:
        before = db.scalar(select(Report.id).order_by(Report.id.desc()).limit(1))
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Synthetic late report")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="draft", body="Late edit")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="finalize")
    with identity_database() as db:
        assert db.scalar(select(Report.id).order_by(Report.id.desc()).limit(1)) == before
        assert db.get(Report, draft.id).status == "DRAFT" and db.get(ReportVersion, draft.current_version_id).body == "Synthetic clinical result"


def test_follow_up_window_is_the_only_door_to_uploads_on_a_completed_encounter(identity_database, tmp_path) -> None:
    _fixture, doctor, _reports, later, draft, encounter = _completed_with_longitudinal(identity_database, tmp_path)
    documents = documents_for(later, tmp_path)
    with identity_database() as db:
        version_public_id = db.get(ReportVersion, draft.current_version_id).public_id
    for target_type, target in (("Encounter", encounter.public_id), ("ReportVersion", version_public_id)):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            documents.upload(db, doctor, target_type=target_type, target_public_id=target, kind="CLINICAL", category=None,
                             data=PDF, filename="late.pdf", declared_mime="application/pdf")


def test_released_report_is_neither_amended_nor_invalidated_after_the_window(identity_database, tmp_path) -> None:
    _fixture, doctor, reports, later, draft, _encounter = _completed_with_longitudinal(identity_database, tmp_path)
    with identity_database() as db:
        final = reports.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="finalize")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.mutate(db, doctor, public_id=final.public_id, expected_version=final.version, action="amendments",
                     body="Late amendment", reason_code="CLINICAL_CORRECTION", base_version=1)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.mutate(db, doctor, public_id=final.public_id, expected_version=final.version, action="entered-in-error",
                     reason_code="WRONG_PATIENT")
    with identity_database() as db:
        row = db.get(Report, final.id)
        assert (row.status, row.version) == ("FINAL", final.version)
    with identity_database() as db:  # inside the window the author can still amend (control)
        amended = reports.mutate(db, doctor, public_id=final.public_id, expected_version=final.version, action="amendments",
                                 body="Amendment in window", reason_code="CLINICAL_CORRECTION", base_version=1)
    assert amended.status == "AMENDED"


def test_longitudinal_still_reads_the_dossier_and_released_reports_after_the_window(identity_database, tmp_path) -> None:
    """The fix narrows writes only: continuity reads through LONGITUDINAL are unchanged (ADR-038)."""
    _fixture, doctor, reports, later, draft, _encounter = _completed_with_longitudinal(identity_database, tmp_path)
    with identity_database() as db:
        final = reports.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="finalize")
    with identity_database() as db:
        assert later.read(db, doctor, final.public_id)["status"] == "FINAL"
