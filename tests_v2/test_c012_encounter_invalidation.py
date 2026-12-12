"""C01.2 Lot 1A: encounter entered-in-error authorization (SEC-01), participant closure (SEC-05),
finalized-report precondition at service level (DB-29) and appointment/draft coherence (ADR-037)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import func, select, text

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ForbiddenError, InvalidStateError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import StaffMember
from app.v2.reports.models import Report
from app.v2.reports.service import ReportService
from tests_v2.identity_support import NOW
from tests_v2.test_encounters import checked_in, staff_principal


def _assigned_nurse(factory, fixture, encounter, task_scope, email="nurse.c012@example.com"):
    nurse = staff_principal(factory, fixture, "NURSE", email)
    with factory() as db:
        staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == nurse.user_id))
        db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff_id, role_code="NURSE",
                                    task_scope=task_scope, status="ACTIVE", started_at=NOW, version=1))
        db.commit()
    return nurse


def _snapshot(factory, encounter, appointment):
    with factory() as db:
        row = db.get(Encounter, encounter.id)
        return {
            "encounter": (row.status, row.version),
            "appointment": db.get(Appointment, appointment.id).status,
            "active_care": db.scalar(select(func.count()).select_from(CareRelationship).where(
                CareRelationship.appointment_id == appointment.id, CareRelationship.status == "ACTIVE")),
            "eie_audit": db.scalar(select(func.count()).select_from(AuditEvent).where(
                AuditEvent.event_code == "ENCOUNTER_ENTERED_IN_ERROR")),
        }


@pytest.mark.parametrize("task_scope", ["VITAL_SIGNS", "CLINICAL_RECORD"])
@pytest.mark.parametrize("started", [False, True])
def test_assigned_nurse_cannot_enter_encounter_in_error(identity_database, task_scope, started) -> None:
    fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    if started:
        with identity_database() as db:
            encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    nurse = _assigned_nurse(identity_database, fixture, encounter, task_scope)
    before = _snapshot(identity_database, encounter, appointment)
    with identity_database() as db, pytest.raises(ForbiddenError):
        encounters.entered_in_error(db, nurse, public_id=encounter.public_id, expected_version=encounter.version,
                                    reason_code="NURSE_ATTEMPT", request_id=None)
    assert _snapshot(identity_database, encounter, appointment) == before


@pytest.mark.parametrize("started", [False, True])
def test_health_manager_cannot_enter_encounter_in_error(identity_database, started) -> None:
    fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    if started:
        with identity_database() as db:
            encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    manager = replace(fixture.principal, active_role_code="HEALTH_MANAGER",
                      permissions=frozenset({"care_relationship.manage"}))
    before = _snapshot(identity_database, encounter, appointment)
    with identity_database() as db, pytest.raises(ForbiddenError):
        encounters.entered_in_error(db, manager, public_id=encounter.public_id, expected_version=encounter.version,
                                    reason_code="GOVERNANCE_ATTEMPT", request_id=None)
    assert _snapshot(identity_database, encounter, appointment) == before


def test_doctor_entered_in_error_ends_participants_and_nurse_access(identity_database) -> None:
    fixture, doctor, _appointments, relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:
        encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    nurse = _assigned_nurse(identity_database, fixture, encounter, "VITAL_SIGNS")
    clinical = ClinicalRecordService(encounters.clock, encounters.audit, encounters, relationships)
    with identity_database() as db:
        assert encounters.read(db, nurse, encounter.public_id, request_id=None).id == encounter.id
    with identity_database() as db:
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version,
                                    reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        participants = list(db.scalars(select(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id)))
        assert participants and all(p.status == "ENDED" and p.ended_at is not None for p in participants)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, nurse, encounter.public_id, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, nurse, fixture.patient_public_id, request_id=None)


# Superseded by the user decision of C01.2 final (started visits keep CHECKED_IN): see
# tests_v2/test_c012_final.py::test_invalidating_a_started_encounter_keeps_the_appointment_slot_and_history


def _started_with_report(factory, finalize):
    fixture, doctor, appointments, relationships, encounters, appointment, encounter = checked_in(factory)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read"})
    with factory() as db:
        encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    with factory() as db:
        report = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL",
                                body="Synthetic C01.2 report", request_id=None)
    if finalize:
        with factory() as db:
            report = reports.mutate(db, doctor, public_id=report.public_id, expected_version=report.version, action="finalize")
    return doctor, encounters, reports, appointment, encounter, report


@pytest.mark.parametrize("finalized_action", ["finalize", "amendments"])
def test_entered_in_error_with_finalized_report_is_rejected_by_the_service(identity_database, finalized_action) -> None:
    doctor, encounters, reports, appointment, encounter, report = _started_with_report(identity_database, finalize=True)
    if finalized_action == "amendments":
        with identity_database() as db:
            report = reports.mutate(db, doctor, public_id=report.public_id, expected_version=report.version, action="amendments",
                                    body="Synthetic amendment", reason_code="C012", base_version=1)
    before = _snapshot(identity_database, encounter, appointment)
    with identity_database() as db, pytest.raises(InvalidStateError):
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version,
                                    reason_code="WRONG_PATIENT", request_id=None)
    assert _snapshot(identity_database, encounter, appointment) == before


def test_draft_report_is_preserved_and_locked_after_entered_in_error(identity_database) -> None:
    doctor, encounters, reports, _appointment, encounter, draft = _started_with_report(identity_database, finalize=False)
    with identity_database() as db:
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version,
                                    reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        row = db.get(Report, draft.id)
        assert row is not None and row.status == "DRAFT"
    for action, kwargs in (("draft", {"body": "edited after invalidation"}), ("finalize", {})):
        with identity_database() as db, pytest.raises((InvalidStateError, ResourceNotFoundError)):
            reports.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action=action, **kwargs)
    with identity_database() as db:
        row = db.get(Report, draft.id)
        assert row.status == "DRAFT" and row.version == draft.version


def test_encounter_report_guard_trigger_is_installed(identity_database) -> None:
    with identity_database() as db:
        rows = db.execute(text("select c.relname, t.tgenabled from pg_trigger t join pg_class c on c.oid=t.tgrelid "
                               "where t.tgname='encounter_report_guard' and not t.tgisinternal")).all()
    assert [tuple(r) for r in rows] == [("encounters", "O")]


def test_migration_0017_restores_guard_and_ends_stale_participations(identity_database, alembic_config) -> None:
    from alembic import command

    fixture, doctor, _appointments, _relationships, encounters, _appointment, encounter = checked_in(identity_database)
    nurse = _assigned_nurse(identity_database, fixture, encounter, "VITAL_SIGNS")
    with identity_database() as db:
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=1, reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:  # simulate a row left ACTIVE by the pre-fix code, and a volume without the guard
        db.execute(text("UPDATE encounter_participants SET status='ACTIVE', ended_at=NULL WHERE encounter_id=:e"), {"e": encounter.id})
        db.execute(text("DROP TRIGGER encounter_report_guard ON encounters"))
        db.commit()
    try:
        command.downgrade(alembic_config, "20261029_0016")
        command.upgrade(alembic_config, "head")
    finally:
        with identity_database() as db:  # never leave the shared test DB without the guard
            db.execute(text("CREATE OR REPLACE TRIGGER encounter_report_guard BEFORE UPDATE ON encounters FOR EACH ROW EXECUTE FUNCTION protect_encounter_report()"))
            db.commit()
    with identity_database() as db:
        rows = db.execute(text("select c.relname, t.tgenabled from pg_trigger t join pg_class c on c.oid=t.tgrelid "
                               "where t.tgname='encounter_report_guard' and not t.tgisinternal")).all()
        revision = db.scalar(text("select version_num from alembic_version"))
        statuses = set(db.scalars(select(EncounterParticipant.status).where(EncounterParticipant.encounter_id == encounter.id)))
    assert [tuple(r) for r in rows] == [("encounters", "O")]
    assert revision == "20261212_0027"  # C05.2-final: 0027 operation tokens; head moved by Lotto 3 closure (0018), Lotto 4 (0019 links, 0020 privileges, 0021 trigger search_path), C02 (0022 MFA), C03 (0023 administrative closure), C03.1 (0024 rectification, Reception notifications) C05.1 (0025 clinical idempotency) and C05.2 (0026 assertion lifecycle, catalogs)
    assert statuses == {"ENDED"}
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, nurse, encounter.public_id, request_id=None)


def test_nurse_cannot_read_reports_through_a_stale_participation_on_an_invalidated_encounter(identity_database) -> None:
    doctor, encounters, reports, _appointment, encounter, report = _started_with_report(identity_database, finalize=False)
    with identity_database() as db:
        org_id, loc_id = db.get(Encounter, encounter.id).organization_id, db.get(Encounter, encounter.id).location_id
    nurse_fixture = type("F", (), {"organization_id": org_id, "location_id": loc_id})
    nurse = _assigned_nurse(identity_database, nurse_fixture, encounter, "CLINICAL_RECORD", email="nurse.record.c012@example.com")
    nurse = replace(nurse, permissions=nurse.permissions | {"report.read"})
    with identity_database() as db:
        # positive control while IN_PROGRESS at the encounter gate (Lotto 2 / SEC-02: a draft body itself is author-only)
        assert reports.clinical.resolve(db, nurse, encounter_id=report.encounter_id).encounter_id == report.encounter_id
    with identity_database() as db:
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:  # stale ACTIVE row as left by the pre-fix code
        db.execute(text("UPDATE encounter_participants SET status='ACTIVE', ended_at=NULL WHERE encounter_id=:e AND role_code='NURSE'"), {"e": encounter.id})
        db.commit()
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.clinical.resolve(db, nurse, encounter_id=report.encounter_id)  # the stale participation opens nothing


def test_non_responsible_doctor_cannot_enter_encounter_in_error(identity_database) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    from tests_v2.identity_support import create_user
    other = replace(doctor, user_id=create_user(identity_database, email="other.c012@example.com", roles=("DOCTOR",)))
    before = _snapshot(identity_database, encounter, appointment)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.entered_in_error(db, other, public_id=encounter.public_id, expected_version=1, reason_code="X", request_id=None)
    assert _snapshot(identity_database, encounter, appointment) == before


def test_doctor_scoped_to_another_site_cannot_enter_encounter_in_error(identity_database) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    elsewhere = replace(doctor, location_id=doctor.location_id + 9999)
    before = _snapshot(identity_database, encounter, appointment)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.entered_in_error(db, elsewhere, public_id=encounter.public_id, expected_version=1, reason_code="X", request_id=None)
    assert _snapshot(identity_database, encounter, appointment) == before
