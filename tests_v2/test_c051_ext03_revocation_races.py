"""C05.1 EXT-C05-03: deterministic two-transaction races on real PostgreSQL between the revocation of the Doctor's
clinical access (encounter ENTERED_IN_ERROR: the encounter is locked FOR UPDATE and every care relationship of the
appointment is revoked in the same transaction) and the Doctor's writes (observation save, correction, report draft
save, finalization, document upload, idempotent replay).

Determinism: the revoking transaction is paused on an Event right after it holds the encounter lock and has revoked the
relationships (uncommitted); the write is started in a second thread and the test waits until PostgreSQL reports that
backend as blocked BY THE REVOKING BACKEND (pg_blocking_pids of the writer contains the revoker's pid; review DB L-5),
then lets the revocation commit.

Expected (both orders):
- revocation first: the waiting write is refused (masked 404 or 409 InvalidState, never a 500) and writes nothing;
- write first: the write commits; the revocation then follows its own rules (observation flagged as coming from an
  invalidated encounter; a finalized report makes the encounter invalidation refused).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from decimal import Decimal
from threading import Event

import pytest
from sqlalchemy import func, select, text

from app.v2.clinical.models import CareRelationship, Encounter, Observation
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.documents.models import Document
from app.v2.identity.errors import InvalidStateError, ResourceNotFoundError
from app.v2.reports.models import Report, ReportVersion
from app.v2.reports.service import ReportService
from app.v2.shared.idempotency import idempotency_request
from tests_v2.l2_support import documents_for
from tests_v2.test_clinical_record import start_context
from tests_v2.test_reports_documents import PDF



def _context(factory, tmp_path):
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(factory)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read", "document.upload", "document.read"})
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, clinical.relationships))
    documents = documents_for(reports, tmp_path)
    with factory() as db:
        observation = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                                  value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", status="FINAL", request_id=None)
    with factory() as db:
        draft = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Synthetic draft", request_id=None)
    with factory() as db:
        encounter = db.get(Encounter, db.scalar(select(Encounter.id).where(Encounter.public_id == encounter.public_id)))
        version_public_id = db.get(ReportVersion, db.get(Report, draft.id).current_version_id).public_id
    return dict(fixture=fixture, doctor=doctor, encounters=encounters, clinical=clinical, reports=reports, documents=documents,
                encounter=encounter, code_id=code_id, observation=observation, draft=draft, version_public_id=version_public_id)


def _writes(c):
    doctor, clinical, reports, documents = c["doctor"], c["clinical"], c["reports"], c["documents"]
    return {
        "observation_save": lambda db: clinical.create_observation(
            db, doctor, encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"], value_type="QUANTITY",
            value_numeric=Decimal("80"), unit_code="/min", status="FINAL", request_id=None),
        "observation_correction": lambda db: clinical.correct_observation(
            db, doctor, public_id=c["observation"].public_id, expected_version=1, reason_code="TRANSCRIPTION",
            value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", request_id=None),
        "report_draft_save": lambda db: reports.mutate(db, doctor, public_id=c["draft"].public_id, expected_version=c["draft"].version,
                                                       action="draft", body="Synthetic draft, changed"),
        "report_finalize": lambda db: reports.mutate(db, doctor, public_id=c["draft"].public_id, expected_version=c["draft"].version,
                                                     action="finalize"),
        "document_upload": lambda db: documents.upload(db, doctor, target_type="ReportVersion", target_public_id=c["version_public_id"],
                                                       kind="CLINICAL", category=None, data=PDF, filename="race.pdf", declared_mime="application/pdf"),
    }


def _state(factory, c):
    with factory() as db:
        return {
            "observations": db.scalar(select(func.count()).select_from(Observation).where(Observation.encounter_id == c["encounter"].id)),
            "report": db.execute(select(Report.status, Report.version).where(Report.id == c["draft"].id)).one(),
            "body": db.scalar(select(ReportVersion.body).join(Report, Report.current_version_id == ReportVersion.id).where(Report.id == c["draft"].id)),
            "documents": db.scalar(select(func.count()).select_from(Document)),
        }


def _wait_for_lock_wait(factory, blocker_pid, timeout=10.0):
    """True once some other backend of this database is blocked by ``blocker_pid`` (review DB L-5: the wait must be on the
    revoking transaction, not on any lock)."""
    deadline = time.monotonic() + timeout
    with factory() as probe:
        while time.monotonic() < deadline:
            waiting = probe.scalar(text("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                                        "AND pid <> pg_backend_pid() AND :blocker = ANY(pg_blocking_pids(pid))"),
                                   {"blocker": blocker_pid})
            probe.rollback()
            if waiting:
                return True
            time.sleep(0.02)
    return False


def _paused_invalidation(c, monkeypatch):
    """Run the encounter invalidation in a thread, paused after it holds the encounter lock and revoked the relationships."""
    locked, go = Event(), Event()
    relationships = c["clinical"].relationships
    original = relationships.revoke_for_appointment
    pid: dict[str, int] = {}

    def revoke_then_pause(db, *args, **kwargs):
        original(db, *args, **kwargs)
        pid["revoker"] = db.scalar(text("SELECT pg_backend_pid()"))
        locked.set()
        assert go.wait(15), "the test never released the revocation"

    monkeypatch.setattr(relationships, "revoke_for_appointment", revoke_then_pause)
    return locked, go, pid


# Review DB L-5: the refusal class is pinned per write (observed in E01): the observation create re-reads the encounter
# under its lock and finds it ENTERED_IN_ERROR (409); the other writes re-check the revoked relationship (masked 404).
@pytest.mark.parametrize("write,refusal", [("observation_save", InvalidStateError), ("observation_correction", ResourceNotFoundError),
                                           ("report_draft_save", ResourceNotFoundError), ("report_finalize", ResourceNotFoundError),
                                           ("document_upload", ResourceNotFoundError)])
def test_revocation_in_flight_wins_and_the_waiting_write_is_refused(identity_database, tmp_path, monkeypatch, write, refusal):
    c = _context(identity_database, tmp_path)
    before = _state(identity_database, c)
    locked, go, pid = _paused_invalidation(c, monkeypatch)
    encounters, doctor = c["encounters"], c["doctor"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        def invalidate():
            with identity_database() as db:
                return encounters.entered_in_error(db, doctor, public_id=c["encounter"].public_id, expected_version=c["encounter"].version,
                                                   reason_code="WRONG_PATIENT", request_id="race-eie")
        revocation = pool.submit(invalidate)
        assert locked.wait(10), "the revocation never reached its paused point"

        def attempt():
            with identity_database() as db:
                return _writes(c)[write](db)
        writing = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["revoker"]), f"{write} was not blocked by the revoking transaction"
        finally:
            go.set()
        revocation.result(timeout=15)
        with pytest.raises(refusal) as refused:
            writing.result(timeout=15)
    after = _state(identity_database, c)
    assert after == before, f"{write} changed data after losing the race to the revocation"
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.encounter_id == c["encounter"].id, CareRelationship.status == "ACTIVE")) == 0
    print(f"EXT03 {write}: refused with {type(refused.value).__name__}")


def test_write_first_then_revocation_follows_its_own_rules(identity_database, tmp_path, monkeypatch):
    """Observation saved while holding the encounter lock; the invalidation waits, then commits; the saved value is
    reported as coming from an invalidated encounter (never current)."""
    c = _context(identity_database, tmp_path)
    clinical, encounters, doctor = c["clinical"], c["encounters"], c["doctor"]
    locked, go = Event(), Event()
    original = clinical.idempotency.complete

    pid: dict[str, int] = {}

    def complete_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        pid["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
        locked.set()
        assert go.wait(15)
        return result

    monkeypatch.setattr(clinical.idempotency, "complete", complete_then_pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def save():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        saving = pool.submit(save)
        assert locked.wait(10)

        def invalidate():
            with identity_database() as db:
                return encounters.entered_in_error(db, doctor, public_id=c["encounter"].public_id, expected_version=c["encounter"].version,
                                                   reason_code="WRONG_PATIENT", request_id="race-eie")
        revocation = pool.submit(invalidate)
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"]), "the invalidation was not blocked by the write"
        finally:
            go.set()
        saved = saving.result(timeout=15)
        revocation.result(timeout=15)
    with identity_database() as db:
        row = db.scalar(select(Observation).where(Observation.public_id == saved.public_id))
        assert row is not None
        assert db.get(Encounter, row.encounter_id).status == "ENTERED_IN_ERROR"
        payload = clinical.observation_dict(row, db)
    assert payload["is_current"] is False and payload["encounter_invalidated"] is True


def test_finalize_first_then_the_invalidation_is_refused(identity_database, tmp_path, monkeypatch):
    c = _context(identity_database, tmp_path)
    reports, encounters, doctor = c["reports"], c["encounters"], c["doctor"]
    locked, go = Event(), Event()
    original = reports._audit

    pid: dict[str, int] = {}

    def audit_then_pause(db, *args, **kwargs):
        original(db, *args, **kwargs)
        pid["writer"] = db.scalar(text("SELECT pg_backend_pid()"))
        locked.set()
        assert go.wait(15)

    monkeypatch.setattr(reports, "_audit", audit_then_pause)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def finalize():
            with identity_database() as db:
                return _writes(c)["report_finalize"](db)
        finalizing = pool.submit(finalize)
        assert locked.wait(10)

        def invalidate():
            with identity_database() as db:
                return encounters.entered_in_error(db, doctor, public_id=c["encounter"].public_id, expected_version=c["encounter"].version,
                                                   reason_code="WRONG_PATIENT", request_id="race-eie")
        revocation = pool.submit(invalidate)
        try:
            assert _wait_for_lock_wait(identity_database, pid["writer"]), "the invalidation was not blocked by the finalization"
        finally:
            go.set()
        assert finalizing.result(timeout=15).status == "FINAL"
        with pytest.raises(InvalidStateError):
            revocation.result(timeout=15)
    with identity_database() as db:
        assert db.scalar(select(Encounter.status).where(Encounter.id == c["encounter"].id)) == "IN_PROGRESS"


def test_replay_after_a_committed_revocation_is_masked(identity_database, tmp_path):
    c = _context(identity_database, tmp_path)
    clinical, encounters, doctor = c["clinical"], c["encounters"], c["doctor"]
    payload = {"clinical_code_public_id": str(c["code_id"]), "value_type": "QUANTITY", "value_numeric": "81", "unit_code": "/min", "status": "FINAL"}

    def save(db):
        request = idempotency_request("clinical.observation.create", doctor, "ext03-replay-key-000001",
                                      scope=(c["encounter"].public_id,), payload=payload)
        return clinical.create_observation(db, doctor, encounter_public_id=c["encounter"].public_id, clinical_code_public_id=c["code_id"],
                                           value_type="QUANTITY", value_numeric=Decimal("81"), unit_code="/min", status="FINAL",
                                           request_id=None, idempotency=request)
    with identity_database() as db:
        first = save(db)
    with identity_database() as db:
        encounters.entered_in_error(db, doctor, public_id=c["encounter"].public_id, expected_version=c["encounter"].version,
                                    reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        save(db)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Observation).where(Observation.public_id == first.public_id)) == 1


def test_f12_correction_after_follow_up_expiry_is_masked_even_with_another_live_relationship(identity_database):
    """C05.1 D04/F12: an observation of a COMPLETED encounter whose FOLLOW_UP has expired cannot be corrected, even when
    the doctor still has another live relationship with the patient (LONGITUDINAL): writes are episode-bound (ADR-047)."""
    from datetime import timedelta
    from app.v2.clinical.service import ClinicalRecordService
    from app.v2.shared.clock import FrozenClock
    from tests_v2.test_encounters import VISIT_NOW, phase9_services
    fixture, doctor, encounters, clinical, encounter, code_id, _allergy = start_context(identity_database)
    with identity_database() as db:
        observation = clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                                  value_type="QUANTITY", value_numeric=Decimal("72"), unit_code="/min", status="FINAL", request_id=None)
    with identity_database() as db:
        encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, request_id=None)
    with identity_database.begin() as db:
        db.add(CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id,
                                practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                                scope_level="LOCATION", source="MANUAL", scope="LONGITUDINAL", status="ACTIVE",
                                valid_from=VISIT_NOW - timedelta(days=1), valid_until=VISIT_NOW + timedelta(days=200),
                                created_by=fixture.principal.user_id, version=1, created_at=VISIT_NOW, updated_at=VISIT_NOW))
    correction = dict(public_id=observation.public_id, expected_version=1, reason_code="TRANSCRIPTION", value_type="QUANTITY",
                      value_numeric=Decimal("70"), unit_code="/min", request_id=None)
    with identity_database() as db:
        follow_up_until = db.scalar(select(CareRelationship.valid_until).where(
            CareRelationship.encounter_id == encounter.id, CareRelationship.scope == "FOLLOW_UP", CareRelationship.status == "ACTIVE"))
    assert follow_up_until is not None
    _a, later_relationships, later_encounters = phase9_services(FrozenClock(follow_up_until + timedelta(minutes=1)))
    later = ClinicalRecordService(later_encounters.clock, later_encounters.audit, later_encounters, later_relationships)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        later.correct_observation(db, doctor, **correction)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Observation).where(Observation.replaces_observation_id.is_not(None))) == 0
    with identity_database() as db:  # control: inside the FOLLOW_UP window the same correction is accepted
        assert clinical.correct_observation(db, doctor, **correction).status == "CORRECTED"
