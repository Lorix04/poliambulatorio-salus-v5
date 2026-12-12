"""C05.2 C052-AUD-01 — the Auditor sees the metadata of the clinical-assertion events within the existing scope contract.

Contract (unchanged; no RBAC change):
- docs/v2/permission-matrix.md: Auditor «A metadata» on clinical operations, `audit.read`/`audit.export` without clinical bodies.
- app/v2/audit/scope.py: ownership resolves through the immutable target, as for Observation (origin encounter's site).

A patient-level assertion with no origin encounter cannot prove a site, so only an organization-wide Auditor sees it
(fail-closed). Another organization never sees it. Audit rows are only read, never changed; no duplicates appear.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import func, select

from app.v2.audit.scope import auditor_scope
from app.v2.audit.service import AuditQueryService
from app.v2.clinical.models import Allergy, Encounter
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import ClinicalCode
from tests_v2.identity_support import NOW
from tests_v2.l2_support import other_location, other_organization
from tests_v2.test_c052_assertion_lifecycle_service import _allergy, _assess, _problem, _world

CLINICAL_EVENTS = ("CLINICAL_ASSERTION_CREATED", "ASSERTION_VERIFIED", "ASSERTION_REFUTED", "ASSERTION_CORRECTED",
                   "ASSERTION_ENTERED_IN_ERROR", "ASSERTION_RESOLVED")


def _auditor(doctor, *, organization_id, location_id):
    return replace(doctor, active_role_code="AUDITOR", permissions=frozenset({"audit.read"}),
                   organization_id=organization_id, location_id=location_id)


def _visible(factory, principal, public_ids):
    with factory() as db:
        rows = db.execute(select(AuditEvent.event_code, AuditEvent.target_type, AuditEvent.target_public_id)
                          .where(AuditEvent.target_public_id.in_(public_ids), auditor_scope(principal))).all()
    return sorted((code, kind) for code, kind, _ in rows)


def _scenario(factory):
    fixture, doctor, _appointments, encounters, clinical, encounter, pen = _world(factory)
    allergy = _allergy(factory, clinical, doctor, encounter, pen)
    _assess(factory, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1,
            method_code="CLINICAL_HISTORY_REVIEW", outcome="CONFIRMED")
    problem = _problem(factory, clinical, doctor, encounter, fixture)
    _assess(factory, clinical, doctor, encounter, "problems", problem.public_id, "ENTER_IN_ERROR", 1, reason_code="DATA_ENTRY_ERROR")
    with factory.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category="MEDICATION", system="urn:salus:demo", code="MED-AUD01",
                            version_label="1", display="Farmaco sintetico AUD01", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(code); db.flush(); med_code = code.public_id
        site = db.scalar(select(Encounter.location_id).where(Encounter.public_id == encounter.public_id))
    with factory() as db:
        medication = clinical.create_assertion(db, doctor, kind="medication", encounter_public_id=encounter.public_id,
                                               clinical_code_public_id=med_code, payload={"status": "ACTIVE", "dosage_text": "1 cp sintetica"},
                                               request_id=None)
    _assess(factory, clinical, doctor, encounter, "medications", medication.public_id, "RESOLVE", 1, effective_at=NOW - timedelta(hours=1))
    ids = (allergy.public_id, problem.public_id, medication.public_id)
    return fixture, doctor, clinical, encounters, site, ids


EXPECTED = sorted([("CLINICAL_ASSERTION_CREATED", "Allergy"), ("ASSERTION_VERIFIED", "Allergy"),
                   ("CLINICAL_ASSERTION_CREATED", "Problem"), ("ASSERTION_ENTERED_IN_ERROR", "Problem"),
                   ("CLINICAL_ASSERTION_CREATED", "MedicationStatement"), ("ASSERTION_RESOLVED", "MedicationStatement")])


def test_organization_and_origin_site_auditors_see_assertion_events_other_sites_and_organizations_do_not(identity_database) -> None:
    fixture, doctor, _clinical, _encounters, site, ids = _scenario(identity_database)
    other_site, _ = other_location(identity_database, fixture.organization_id, "AUD01-B")
    foreign_org, foreign_site = other_organization(identity_database, "AUD01-X")
    with identity_database() as db:
        stored_before = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.target_public_id.in_(ids)))
    assert stored_before == 6
    assert _visible(identity_database, _auditor(doctor, organization_id=fixture.organization_id, location_id=None), ids) == EXPECTED
    assert _visible(identity_database, _auditor(doctor, organization_id=fixture.organization_id, location_id=site), ids) == EXPECTED
    assert _visible(identity_database, _auditor(doctor, organization_id=fixture.organization_id, location_id=other_site), ids) == []
    assert _visible(identity_database, _auditor(doctor, organization_id=foreign_org, location_id=None), ids) == []
    assert _visible(identity_database, _auditor(doctor, organization_id=foreign_org, location_id=foreign_site), ids) == []
    with identity_database() as db:  # the audit rows themselves are unchanged and not duplicated by reading them
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.target_public_id.in_(ids))) == stored_before


def test_the_auditor_query_returns_metadata_only_without_clinical_content(identity_database) -> None:
    fixture, doctor, clinical, encounters, _site, ids = _scenario(identity_database)
    service = AuditQueryService(clinical.clock, encounters.audit)
    auditor = _auditor(doctor, organization_id=fixture.organization_id, location_id=None)
    found = []
    for code in CLINICAL_EVENTS:
        with identity_database() as db:
            rows, total = service.search(db, auditor, page=1, page_size=100, event_code=code)
        found += [row for row in rows if row["target_public_id"] in {str(i) for i in ids}]
    assert sorted((row["event_code"], row["target_type"]) for row in found) == EXPECTED
    for row in found:
        assert set(row["metadata"]) <= {"reason_code"}
        serialized = json.dumps(row, ensure_ascii=False)
        for clinical_text in ("Penicillina", "Problema sintetico", "Farmaco sintetico", "1 cp sintetica", "MED-AUD01", "CLINICAL_HISTORY_REVIEW"):
            assert clinical_text not in serialized
    reasons = {row["event_code"]: row["metadata"].get("reason_code") for row in found}
    assert reasons["ASSERTION_ENTERED_IN_ERROR"] == "DATA_ENTRY_ERROR"  # administrative ADR-047 reason, not clinical content


def test_a_patient_level_assertion_without_origin_encounter_is_visible_organization_wide_only(identity_database) -> None:
    fixture, doctor, clinical, encounters, site, ids = _scenario(identity_database)
    with identity_database.begin() as db:
        source = db.scalar(select(Allergy).where(Allergy.public_id == ids[0]))
        legacy = Allergy(encounter_id=None, patient_id=source.patient_id, recorder_staff_member_id=source.recorder_staff_member_id,
                         clinical_code_id=None, assertion="UNKNOWN", clinical_status="ACTIVE", recorded_at=NOW, version=1)
        db.add(legacy); db.flush()
        encounters.audit.append(db, event_code="CLINICAL_ASSERTION_CREATED", outcome="SUCCESS", actor_user_id=doctor.user_id,
                                actor_session_id=doctor.session_id, active_role_code="DOCTOR", target_type="Allergy",
                                target_public_id=legacy.public_id, request_id=None)
        legacy_id = legacy.public_id
    assert _visible(identity_database, _auditor(doctor, organization_id=fixture.organization_id, location_id=None), [legacy_id]) == \
        [("CLINICAL_ASSERTION_CREATED", "Allergy")]
    assert _visible(identity_database, _auditor(doctor, organization_id=fixture.organization_id, location_id=site), [legacy_id]) == []
    foreign_org, _ = other_organization(identity_database, "AUD01-Y")
    assert _visible(identity_database, _auditor(doctor, organization_id=foreign_org, location_id=None), [legacy_id]) == []


def test_a_correction_audits_the_replacement_creation_so_every_assertion_has_a_creation_event(identity_database) -> None:
    """C05.2 RV10 AUD01-R1: a CORRECT creates a new assertion row in the acting encounter. The Auditor must see that row come
    into existence (CLINICAL_ASSERTION_CREATED on the replacement, empty metadata) besides ASSERTION_CORRECTED on the original."""
    fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    target, replacement = _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "CORRECT", 1,
                                  reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=pen,
                                  content={"assertion": "PRESENT", "note": "nota sintetica"})
    with identity_database() as db:
        rows = db.execute(select(AuditEvent.event_code, AuditEvent.target_public_id, AuditEvent.metadata_json)
                          .where(AuditEvent.target_public_id.in_((target.public_id, replacement.public_id)))).all()
    events = sorted((code, "original" if pid == target.public_id else "replacement") for code, pid, _ in rows)
    assert events == [("ASSERTION_CORRECTED", "original"), ("CLINICAL_ASSERTION_CREATED", "original"),
                      ("CLINICAL_ASSERTION_CREATED", "replacement")]
    created = [meta for code, pid, meta in rows if pid == replacement.public_id]
    assert created == [created[0]] and not created[0]
    org_auditor = _auditor(doctor, organization_id=fixture.organization_id, location_id=None)
    assert _visible(identity_database, org_auditor, [replacement.public_id]) == [("CLINICAL_ASSERTION_CREATED", "Allergy")]
