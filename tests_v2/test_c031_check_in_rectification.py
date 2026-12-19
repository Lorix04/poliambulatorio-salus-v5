"""C03.1 F10 / ADR-044: Reception rectification of a check-in registered by mistake. Synthetic data, guarded test DB.

Fixture visit: Mon 31 Aug 2026 08:00 Europe/Rome (06:00Z); check-in at 07:30 Rome; no-show threshold 08:15 Rome.
"""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.v2.appointments.models import Appointment, AppointmentHistory, ResourceOccupancy
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Patient, StaffMember
from app.v2.reports.service import ReportService
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book
from tests_v2.test_encounters import phase9_services, staff_principal
from tests_v2.test_f32_projections import ORIGIN, application, login

REJECTED = (InvalidStateError, PreconditionFailedError, ResourceNotFoundError, ForbiddenError)
CHECK_IN_AT = datetime(2026, 8, 31, 5, 30, tzinfo=timezone.utc)      # 07:30 Rome, before the 08:00 visit
BEFORE_THRESHOLD = datetime(2026, 8, 31, 5, 45, tzinfo=timezone.utc)  # 07:45 Rome
AFTER_THRESHOLD = datetime(2026, 8, 31, 6, 30, tzinfo=timezone.utc)   # 08:30 Rome, beyond starts_at + 15 min
NEXT_DAY = datetime(2026, 8, 31, 22, 30, tzinfo=timezone.utc)         # 1 Sep 00:30 Rome
REASON = "WRONG_APPOINTMENT_SELECTED"


class MovableClock:
    def __init__(self, instant: datetime) -> None:
        self.instant = instant

    def now(self) -> datetime:
        return self.instant


class World:
    def __init__(self, factory) -> None:
        self.factory = factory
        self.clock = MovableClock(datetime(2026, 8, 27, 9, 0, tzinfo=timezone.utc))
        self.fixture = build_scheduling_fixture(factory)
        self.appointments, self.relationships, self.encounters = phase9_services(self.clock)
        self.booked = book(factory, self.fixture, service=self.appointments).appointment
        self.doctor = staff_principal(factory, self.fixture, "DOCTOR", "doctor.encounter@example.com")
        self.doctor = replace(self.doctor, permissions=self.doctor.permissions | {"report.manage", "report.read"})
        self.clinical = ClinicalRecordService(self.clock, self.encounters.audit, self.encounters, self.relationships)
        self.reports = ReportService(self.clock, self.encounters.audit, ClinicalReportContext(self.encounters, self.relationships))
        with factory() as db:
            self.patient_public_id = db.scalar(select(Patient.public_id).where(Patient.id == self.fixture.patient_id))

    def check_in(self, appointment=None, at=CHECK_IN_AT):
        self.clock.instant = at
        target = appointment or self.booked
        with self.factory() as db:
            version = db.scalar(select(Appointment.version).where(Appointment.id == target.id))
        with self.factory() as db:
            return self.encounters.check_in(db, self.fixture.principal, appointment_public_id=target.public_id,
                                            expected_version=version, request_id="c031-check-in")

    def rectify(self, appointment, *, at=BEFORE_THRESHOLD, principal=None, version=None, patient_public_id=None, reason=REASON):
        self.clock.instant = at
        with self.factory() as db:
            return self.encounters.rectify_check_in(
                db, principal or self.fixture.principal, appointment_public_id=appointment.public_id,
                expected_version=appointment.version if version is None else version,
                patient_public_id=patient_public_id or self.patient_public_id, reason_code=reason,
                request_id="c031-rectify")


def _state(factory, appointment_id):
    with factory() as db:
        appointment = db.get(Appointment, appointment_id)
        encounters = list(db.execute(select(Encounter.status, Encounter.version).where(Encounter.appointment_id == appointment_id)
                                     .order_by(Encounter.id)))
        relationships = list(db.execute(select(CareRelationship.scope, CareRelationship.status, CareRelationship.reason_code)
                                        .where(CareRelationship.appointment_id == appointment_id).order_by(CareRelationship.id)))
        history = list(db.scalars(select(AppointmentHistory.event_code).where(AppointmentHistory.appointment_id == appointment_id)
                                  .order_by(AppointmentHistory.sequence)))
        occupancy = db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == appointment_id))
    return appointment, [tuple(x) for x in encounters], [tuple(x) for x in relationships], history, occupancy


# ------------------------------------------------------------------------------------------------ happy path

def test_rectification_before_the_no_show_threshold_returns_to_booked_and_restores_pre_visit(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    rectified = world.rectify(appointment)
    assert (rectified.status, rectified.version) == ("BOOKED", appointment.version + 1)
    row, encounters, relationships, history, occupancy = _state(identity_database, appointment.id)
    assert encounters == [("CANCELLED", 2)]
    assert relationships == [("PRE_VISIT", "REVOKED", "CHECKED_IN"), ("ACTIVE_CARE", "REVOKED", "CHECK_IN_RECTIFIED"),
                             ("PRE_VISIT", "ACTIVE", None)]
    assert history == ["BOOKED", "CHECKED_IN", "CHECK_IN_RECTIFIED"]
    assert occupancy is True and row.status == "BOOKED"
    with identity_database() as db:
        cancelled = db.get(Encounter, encounter.id)
        assert cancelled.cancelled_at == BEFORE_THRESHOLD and cancelled.cancellation_reason_code == REASON
        assert cancelled.entered_in_error_at is None and cancelled.error_reason_code is None and cancelled.started_at is None
        assert db.scalar(select(func.count()).select_from(EncounterParticipant).where(
            EncounterParticipant.encounter_id == encounter.id, EncounterParticipant.status == "ACTIVE")) == 0
        pre_visit = db.scalar(select(CareRelationship).where(CareRelationship.appointment_id == appointment.id,
                                                             CareRelationship.status == "ACTIVE"))
        assert pre_visit.valid_from == BEFORE_THRESHOLD and pre_visit.valid_until == appointment.starts_at + timedelta(minutes=15)
        last = db.scalar(select(AppointmentHistory).where(AppointmentHistory.appointment_id == appointment.id)
                         .order_by(AppointmentHistory.sequence.desc()).limit(1))
        assert (last.reason_code, last.sequence, last.actor_user_id) == (REASON, rectified.version, world.fixture.principal.user_id)
        assert (last.before_json["status"], last.after_json["status"]) == ("CHECKED_IN", "BOOKED")
        codes = {(e.event_code, e.target_public_id): e.metadata_json for e in db.scalars(
            select(AuditEvent).where(AuditEvent.event_code.in_(("APPOINTMENT_CHECK_IN_RECTIFIED", "ENCOUNTER_CANCELLED"))))}
        assert codes == {("APPOINTMENT_CHECK_IN_RECTIFIED", appointment.public_id): {"reason_code": REASON},
                         ("ENCOUNTER_CANCELLED", encounter.public_id): {"reason_code": REASON}}
        # ADR-044 D3: no Outbox event, no notification for an administrative correction
        assert db.execute(text("select count(*) from outbox_events where aggregate_public_id=:a and aggregate_version=:v"),
                          {"a": appointment.public_id, "v": rectified.version}).scalar() == 0


def test_rectification_after_the_no_show_threshold_creates_no_pre_visit_and_allows_no_show(identity_database) -> None:
    """Clinical review R1 / security R1: on_booking semantics would violate ck_care_relationships_range (500)."""
    world = World(identity_database)
    appointment, _encounter = world.check_in()
    rectified = world.rectify(appointment, at=AFTER_THRESHOLD)
    assert rectified.status == "BOOKED"
    _row, _encounters, relationships, _history, _occupancy = _state(identity_database, appointment.id)
    assert [r for r in relationships if r[1] == "ACTIVE"] == []
    with identity_database() as db:
        no_show = world.appointments.mark_no_show(db, world.fixture.principal, appointment_public_id=appointment.public_id,
                                                  expected_version=rectified.version, reason_code="PATIENT_ABSENT", request_id=None)
    assert no_show.status == "NO_SHOW"


def test_new_check_in_after_rectification_creates_a_distinct_encounter_and_relationship(identity_database) -> None:
    world = World(identity_database)
    appointment, first = world.check_in()
    world.rectify(appointment)
    again, second = world.check_in(at=AFTER_THRESHOLD)
    assert again.status == "CHECKED_IN" and second.id != first.id and second.status == "PLANNED"
    _row, encounters, relationships, history, _occupancy = _state(identity_database, appointment.id)
    assert encounters == [("CANCELLED", 2), ("PLANNED", 1)]
    assert [r for r in relationships if r[1] == "ACTIVE"] == [("ACTIVE_CARE", "ACTIVE", None)]
    assert history == ["BOOKED", "CHECKED_IN", "CHECK_IN_RECTIFIED", "CHECKED_IN"]
    with identity_database() as db:
        active = db.scalar(select(CareRelationship).where(CareRelationship.appointment_id == appointment.id,
                                                          CareRelationship.status == "ACTIVE"))
        assert active.encounter_id == second.id
        # Lateness comes from the latest CHECKED_IN event (08:30 > 08:10), not from the first one (07:30)
        assert world.appointments.late_status(db, again) is True
        # The cancelled encounter is never reactivated
        assert db.get(Encounter, first.id).status == "CANCELLED"


def test_agenda_projection_uses_the_latest_check_in(identity_database, runtime_settings) -> None:
    world = World(identity_database)
    appointment, _ = world.check_in()
    world.rectify(appointment)
    world.check_in(at=AFTER_THRESHOLD)
    with TestClient(application(runtime_settings, world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        rows = client.get("/api/v2/appointments/agenda", params={"local_date": "2026-08-31"}).json()["items"]
        row = next(r for r in rows if r["public_id"] == str(appointment.public_id))
        assert row["status"] == "CHECKED_IN" and row["late"] is True


def test_database_keeps_one_live_encounter_per_appointment(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with pytest.raises(DBAPIError):
        with identity_database.begin() as db:
            db.add(Encounter(organization_id=encounter.organization_id, location_id=encounter.location_id,
                             appointment_id=appointment.id, patient_id=encounter.patient_id,
                             responsible_practitioner_id=encounter.responsible_practitioner_id, status="PLANNED", version=1,
                             created_at=CHECK_IN_AT, updated_at=CHECK_IN_AT))


@pytest.mark.parametrize("change", ["started", "report", "back_from_cancelled", "nurse_participant", "document_link"])
def test_database_trigger_refuses_an_unsafe_cancellation(identity_database, change) -> None:
    """Clinical review R6: a DB backstop for preconditions 3 and 5. CS-F5: nurse_participant and document_link reach the
    EXISTS branches on a PLANNED, never started encounter (the other cases stop at the status/started_at branch)."""
    world = World(identity_database)
    appointment, encounter = world.check_in()
    if change in {"nurse_participant", "document_link"}:
        if change == "nurse_participant":
            nurse = staff_principal(identity_database, world.fixture, "NURSE", "nurse.trigger.c031@example.com")
            with identity_database.begin() as db:
                staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == nurse.user_id))
                db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff_id, role_code="NURSE",
                                            task_scope="VITAL_SIGNS", status="ACTIVE", started_at=CHECK_IN_AT, version=1))
        else:
            _clinical_document(world, CHECK_IN_AT, encounter_id=encounter.id)
        statement = "update encounters set status='CANCELLED', cancelled_at=now(), cancellation_reason_code='X' where id=:e"
    elif change == "back_from_cancelled":
        world.rectify(appointment)
        statement = "update encounters set status='PLANNED', cancelled_at=null, cancellation_reason_code=null where id=:e"
    elif change == "started":
        with identity_database() as db:
            world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
        statement = ("update encounters set status='CANCELLED', started_at=null, cancelled_at=now(), "
                     "cancellation_reason_code='X' where id=:e")
    else:
        with identity_database() as db:
            started = world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
        with identity_database() as db:
            world.reports.create(db, world.doctor, encounter_public_id=encounter.public_id, report_type="VISIT_REPORT", body="Bozza")
        statement = ("update encounters set status='CANCELLED', started_at=null, cancelled_at=now(), "
                     "cancellation_reason_code='X' where id=:e")
        assert started.status == "IN_PROGRESS"
    with pytest.raises(DBAPIError, match="encounter cancellation refused"):
        with identity_database.begin() as db:
            db.execute(text(statement), {"e": encounter.id})


# ------------------------------------------------------------------------------------------------ preconditions

def _assert_unchanged(factory, appointment, encounter_id):
    row, encounters, _relationships, history, _occupancy = _state(factory, appointment.id)
    assert (row.status, row.version) == ("CHECKED_IN", appointment.version)
    assert all(status != "CANCELLED" for status, _ in encounters)
    assert "CHECK_IN_RECTIFIED" not in history
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code.in_(("APPOINTMENT_CHECK_IN_RECTIFIED", "ENCOUNTER_CANCELLED")))) == 0
        assert db.get(Encounter, encounter_id).status in {"PLANNED", "IN_PROGRESS", "ENTERED_IN_ERROR"}


def test_rectification_with_a_stale_version_is_412(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with pytest.raises(PreconditionFailedError):
        world.rectify(appointment, version=appointment.version - 1)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_rectification_of_another_patient_is_409_without_effects(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with pytest.raises(InvalidStateError):
        world.rectify(appointment, patient_public_id=world.fixture.service_public_id)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_rectification_on_a_later_day_is_refused(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with pytest.raises(InvalidStateError):
        world.rectify(appointment, at=NEXT_DAY)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_rectification_after_the_visit_started_is_refused(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with identity_database() as db:
        world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    with pytest.raises(InvalidStateError):
        world.rectify(appointment)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_rectification_after_any_nurse_assignment_is_refused_even_if_ended(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    nurse = staff_principal(identity_database, world.fixture, "NURSE", "nurse.c031@example.com")
    with identity_database.begin() as db:
        staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == nurse.user_id))
        db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff_id, role_code="NURSE",
                                    task_scope="VITAL_SIGNS", status="ENDED", started_at=CHECK_IN_AT,
                                    ended_at=CHECK_IN_AT + timedelta(minutes=1), version=2))
    with pytest.raises(InvalidStateError):
        world.rectify(appointment)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_rectification_is_refused_after_a_report_written_for_the_patient_since_the_check_in(identity_database) -> None:
    """Clinical review R2: ACTIVE_CARE grants patient-level dossier.read; a report on another encounter written in
    the window is clinical activity enabled by the check-in."""
    world = World(identity_database)
    other = book(identity_database, world.fixture, key="booking-c031-2", service=world.appointments).appointment
    _, previous = world.check_in(other, at=datetime(2026, 8, 31, 5, 0, tzinfo=timezone.utc))
    with identity_database() as db:
        started = world.encounters.start(db, world.doctor, public_id=previous.public_id, expected_version=1, request_id=None)
    with identity_database() as db:
        world.encounters.complete(db, world.doctor, public_id=previous.public_id, expected_version=started.version, request_id=None)
    appointment, encounter = world.check_in()
    world.clock.instant = CHECK_IN_AT + timedelta(minutes=5)
    with identity_database() as db:
        world.reports.create(db, world.doctor, encounter_public_id=previous.public_id, report_type="VISIT_REPORT", body="Referto")
    with pytest.raises(InvalidStateError):
        world.rectify(appointment)
    _assert_unchanged(identity_database, appointment, encounter.id)


def _previous_completed_encounter(world):
    other = book(world.factory, world.fixture, key="booking-c031-doc", service=world.appointments).appointment
    _, previous = world.check_in(other, at=datetime(2026, 8, 31, 5, 0, tzinfo=timezone.utc))
    with world.factory() as db:
        started = world.encounters.start(db, world.doctor, public_id=previous.public_id, expected_version=1, request_id=None)
    with world.factory() as db:
        world.encounters.complete(db, world.doctor, public_id=previous.public_id, expected_version=started.version, request_id=None)
    return previous


def _clinical_document(world, created_at, **target):
    from uuid import uuid4
    from app.v2.documents.models import Document, DocumentLink
    with world.factory.begin() as db:
        document = Document(organization_id=world.fixture.organization_id, uploader_user_id=world.doctor.user_id,
                            kind="CLINICAL", display_filename="document.pdf", declared_mime="application/pdf",
                            detected_mime="application/pdf", extension="pdf", byte_size=10, sha256="0" * 64,
                            storage_key=f"c031/{uuid4()}", status="AVAILABLE", created_at=created_at)
        db.add(document)
        db.flush()
        db.add(DocumentLink(document_id=document.id, **target))


@pytest.mark.parametrize("target", ["Encounter", "ReportVersion"])
def test_rectification_is_refused_after_a_clinical_document_attached_for_the_patient_since_the_check_in(
        identity_database, target) -> None:
    """Clinical review CS-F1 (R2): an upload to another Encounter or ReportVersion of the patient, enabled by the
    patient-level dossier.read of ACTIVE_CARE, never touches Report.updated_at; it must block the rectification too."""
    from app.v2.reports.models import ReportVersion
    world = World(identity_database)
    previous = _previous_completed_encounter(world)
    world.clock.instant = datetime(2026, 8, 31, 5, 10, tzinfo=timezone.utc)  # report written BEFORE the check-in
    with identity_database() as db:
        report = world.reports.create(db, world.doctor, encounter_public_id=previous.public_id, report_type="VISIT_REPORT", body="Referto")
    with identity_database() as db:
        version_id = db.scalar(select(ReportVersion.id).where(ReportVersion.report_id == report.id))
    appointment, encounter = world.check_in()
    link = {"encounter_id": previous.id} if target == "Encounter" else {"report_version_id": version_id}
    _clinical_document(world, CHECK_IN_AT + timedelta(minutes=5), **link)
    with pytest.raises(InvalidStateError):
        world.rectify(appointment)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_a_clinical_document_attached_before_the_check_in_does_not_block_the_rectification(identity_database) -> None:
    world = World(identity_database)
    previous = _previous_completed_encounter(world)
    _clinical_document(world, datetime(2026, 8, 31, 5, 10, tzinfo=timezone.utc), encounter_id=previous.id)
    appointment, _encounter = world.check_in()
    assert world.rectify(appointment).status == "BOOKED"


@pytest.mark.parametrize("state", ["booked", "fulfilled", "cancelled_by_doctor"])
def test_rectification_requires_a_checked_in_appointment(identity_database, state) -> None:
    world = World(identity_database)
    if state == "booked":
        with pytest.raises(InvalidStateError):
            world.rectify(world.booked)
        return
    appointment, encounter = world.check_in()
    with identity_database() as db:
        if state == "fulfilled":
            started = world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
        else:
            _e, appointment = world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=1,
                                                                reason_code="WRONG_PATIENT", request_id=None)
    if state == "fulfilled":
        with identity_database() as db:
            _e, appointment = world.encounters.complete(db, world.doctor, public_id=encounter.public_id,
                                                        expected_version=started.version, request_id=None)
    with pytest.raises(InvalidStateError):
        world.rectify(appointment)


@pytest.mark.parametrize("role", ["DOCTOR", "NURSE", "HEALTH_MANAGER", "PATIENT", "SYSADMIN", "AUDITOR"])
def test_rectification_is_reserved_to_reception(identity_database, role) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with pytest.raises(ForbiddenError):
        world.rectify(appointment, principal=replace(world.fixture.principal, active_role_code=role))
    _assert_unchanged(identity_database, appointment, encounter.id)


@pytest.mark.parametrize("scope", ["other_site", "other_organization"])
def test_rectification_outside_the_reception_scope_is_404_even_with_a_wrong_patient(identity_database, scope) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    principal = (replace(world.fixture.principal, location_id=world.fixture.location_id + 9999) if scope == "other_site"
                 else replace(world.fixture.principal, organization_id=world.fixture.organization_id + 9999, location_id=None))
    with pytest.raises(ResourceNotFoundError):
        world.rectify(appointment, principal=principal, patient_public_id=world.fixture.service_public_id)
    _assert_unchanged(identity_database, appointment, encounter.id)


def test_second_rectification_is_refused(identity_database) -> None:
    world = World(identity_database)
    appointment, _ = world.check_in()
    rectified = world.rectify(appointment)
    with pytest.raises(InvalidStateError):
        world.rectify(rectified)


# ------------------------------------------------------------------------------------------------ containment

def test_cancelled_encounter_is_invisible_to_a_doctor_with_a_longitudinal_relationship(identity_database) -> None:
    """Clinical review R3: CANCELLED must be excluded explicitly, not only through the revoked relationship."""
    world = World(identity_database)
    appointment, encounter = world.check_in()
    world.rectify(appointment)
    now = BEFORE_THRESHOLD
    with identity_database.begin() as db:
        db.add(CareRelationship(organization_id=world.fixture.organization_id, location_id=world.fixture.location_id,
                                scope_level="LOCATION", patient_id=world.fixture.patient_id,
                                practitioner_id=world.fixture.practitioner_id, encounter_id=encounter.id,
                                source="MANUAL", scope="LONGITUDINAL", status="ACTIVE", valid_from=now - timedelta(days=1),
                                valid_until=now + timedelta(days=30), reason_code="QA", created_by=world.fixture.principal.user_id,
                                version=1, created_at=now, updated_at=now))
    context = ClinicalReportContext(world.encounters, world.relationships)
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            world.encounters.read(db, world.doctor, encounter.public_id, request_id=None)
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            context.resolve(db, world.doctor, public_id=encounter.public_id)
    with identity_database() as db:
        rows, _total = world.encounters.list(db, world.doctor, page=1, page_size=50)
        assert encounter.id not in {row.id for row in rows}


def test_reads_during_the_mistaken_check_in_stay_in_the_traces(identity_database) -> None:
    """Security review R2: the DOSSIER_READ made in the window stays attributable after the rectification."""
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with identity_database() as db:
        world.encounters.read(db, world.doctor, encounter.public_id, request_id=None)
    world.rectify(appointment)
    with identity_database() as db:
        reads = db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "DOSSIER_READ", AuditEvent.target_public_id == encounter.public_id))
        assert reads == 1
        from app.v2.audit.scope import auditor_scope  # noqa: PLC0415 - scope helper of the audit module
        auditor = replace(world.fixture.principal, active_role_code="AUDITOR")
        visible = db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "DOSSIER_READ", auditor_scope(auditor)))
        assert visible == 1


def test_stale_doctor_screen_gets_404_and_an_audited_denial(identity_database) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    world.rectify(appointment)
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    with identity_database() as db:
        with pytest.raises(ResourceNotFoundError):
            world.encounters.read(db, world.doctor, encounter.public_id, request_id=None)
        # C09: the refused start is recorded like the refused read (before: the read only); one event for each request.
        assert db.scalars(select(AuditEvent.metadata_json["permission_code"].astext).where(
            AuditEvent.event_code == "ACCESS_DENIED", AuditEvent.target_public_id == encounter.public_id).order_by(AuditEvent.id)).all() == [
                "encounter.manage", "clinical.dossier.read"]


def test_rectified_appointment_is_neither_invalidated_nor_to_close(identity_database, runtime_settings) -> None:
    world = World(identity_database)
    appointment, _ = world.check_in()
    world.rectify(appointment)
    with TestClient(application(runtime_settings, world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        data = client.get(f"/api/v2/appointments/{appointment.public_id}").json()["data"]
        assert data["status"] == "BOOKED" and data["clinical_access_invalidated"] is False


# ------------------------------------------------------------------------------------------------ HTTP contract

def test_rectification_http_contract(identity_database, runtime_settings) -> None:
    world = World(identity_database)
    appointment, _encounter = world.check_in()
    world.clock.instant = BEFORE_THRESHOLD
    path = f"/api/v2/appointments/{appointment.public_id}"
    body = {"reason_code": REASON, "patient_public_id": str(world.patient_public_id)}
    with TestClient(application(runtime_settings, world.clock)) as client:
        context = login(client, "reception.scheduling@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        etag = client.get(path).headers["ETag"]
        url = path + "/check-in-rectification"
        assert client.post(url, headers=headers, json=body).status_code == 428
        stale = f'"appointment:{appointment.public_id}:{appointment.version - 1}"'
        assert client.post(url, headers={**headers, "If-Match": stale}, json=body).status_code == 412
        for bad in ({**body, "reason_code": "Il paziente era un altro"}, {**body, "reason_code": "OTHER"},
                    {"reason_code": REASON}, {**body, "patient_public_id": "not-a-uuid"}):
            assert client.post(url, headers={**headers, "If-Match": etag}, json=bad).status_code == 422
        done = client.post(url, headers={**headers, "If-Match": etag}, json=body)
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert data["status"] == "BOOKED" and data["public_id"] == str(appointment.public_id)
        assert "encounter" not in data
        assert done.headers["ETag"] == f'"appointment:{appointment.public_id}:{appointment.version + 1}"'
        again = client.post(url, headers={**headers, "If-Match": done.headers["ETag"]}, json=body)
        assert again.status_code == 409 and again.json()["code"] == "INVALID_STATE_TRANSITION"
    with TestClient(application(runtime_settings, world.clock)) as doctor_client:
        doctor_context = login(doctor_client, "doctor.encounter@example.com")
        denied = doctor_client.post(path + "/check-in-rectification", json=body,
                                    headers={**ORIGIN, "X-CSRF-Token": doctor_context["csrf_token"], "If-Match": etag})
        assert denied.status_code in {403, 404}


# ------------------------------------------------------------------------------------------------ races

def _pause_after_locks(monkeypatch, encounters):
    locked, release = threading.Event(), threading.Event()
    original = encounters._rectification_blockers

    def paused(db, encounter, appointment):
        locked.set()
        release.wait(10)
        return original(db, encounter, appointment)

    monkeypatch.setattr(encounters, "_rectification_blockers", paused)
    return locked, release


def _run(results, key, factory, action):
    try:
        with factory() as db:
            action(db)
        results[key] = "ok"
    except REJECTED as exc:
        results[key] = type(exc).__name__
    except Exception as exc:  # noqa: BLE001 - deadlocks and integrity errors must surface in the assertion
        results[key] = f"ERROR:{type(exc).__name__}:{exc}"[:200]


def _race(first, second, locked, release, settle=1.5):
    t1 = threading.Thread(target=first); t1.start()
    assert locked.wait(10)
    t2 = threading.Thread(target=second); t2.start()
    time.sleep(settle)
    release.set()
    t1.join(20); t2.join(20)


def _second_operation(world, name, appointment, encounter):
    principal = world.fixture.principal
    if name == "start":
        return lambda db: world.encounters.start(db, world.doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    if name == "entered_in_error":
        return lambda db: world.encounters.entered_in_error(db, world.doctor, public_id=encounter.public_id, expected_version=1,
                                                            reason_code="WRONG_PATIENT", request_id=None)
    if name == "assign_nurse":
        return lambda db: world.clinical.assign_nurse(db, world.doctor, encounter_public_id=encounter.public_id,
                                                      staff_public_id=world.nurse_staff_public_id, task_scope="VITAL_SIGNS", request_id=None)
    if name == "second_rectification":
        return lambda db: world.encounters.rectify_check_in(db, principal, appointment_public_id=appointment.public_id,
                                                            expected_version=appointment.version, patient_public_id=world.patient_public_id,
                                                            reason_code=REASON, request_id=None)
    if name == "cancel":
        return lambda db: world.appointments.cancel(db, principal, appointment_public_id=appointment.public_id,
                                                    expected_version=appointment.version, reason_code="PATIENT_REQUEST", request_id=None)
    raise ValueError(name)


@pytest.mark.parametrize("other", ["start", "entered_in_error", "assign_nurse", "second_rectification", "cancel"])
def test_rectification_racing_with_another_command_has_one_consistent_winner(identity_database, monkeypatch, other) -> None:
    world = World(identity_database)
    appointment, encounter = world.check_in()
    world.clock.instant = BEFORE_THRESHOLD
    if other == "assign_nurse":
        nurse = staff_principal(identity_database, world.fixture, "NURSE", "nurse.race.c031@example.com")
        with identity_database() as db:
            world.nurse_staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    locked, release = _pause_after_locks(monkeypatch, world.encounters)
    results = {}
    rectify = lambda db: world.encounters.rectify_check_in(  # noqa: E731
        db, world.fixture.principal, appointment_public_id=appointment.public_id, expected_version=appointment.version,
        patient_public_id=world.patient_public_id, reason_code=REASON, request_id=None)
    _race(lambda: _run(results, "rectify", identity_database, rectify),
          lambda: _run(results, "other", identity_database, _second_operation(world, other, appointment, encounter)),
          locked, release)
    assert results["rectify"] == "ok", results
    # C09: OutOfScope is the ResourceNotFoundError (same 404, same code) of an authorization refusal.
    assert results["other"] in {"InvalidStateError", "PreconditionFailedError", "ResourceNotFoundError", "OutOfScope", "ForbiddenError", "RoleRefused"}, results
    row, encounters, relationships, history, occupancy = _state(identity_database, appointment.id)
    assert row.status == "BOOKED" and encounters == [("CANCELLED", 2)] and occupancy is True
    assert history == ["BOOKED", "CHECKED_IN", "CHECK_IN_RECTIFIED"]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(EncounterParticipant).where(
            EncounterParticipant.encounter_id == encounter.id, EncounterParticipant.role_code == "NURSE")) == 0


def _pause_first_lock_of_armed_thread(engine):
    """CS-F6: the command run in the armed thread pauses right after its first row lock, holding it."""
    from sqlalchemy import event
    armed, locked, release = threading.local(), threading.Event(), threading.Event()

    def hold(conn, cursor, statement, parameters, context, executemany):
        if getattr(armed, "on", False) and "FOR UPDATE" in statement:
            armed.on = False
            locked.set()
            release.wait(10)

    event.listen(engine, "after_cursor_execute", hold)
    return armed, locked, release, lambda: event.remove(engine, "after_cursor_execute", hold)


# Not "cancel": a CHECKED_IN appointment is never cancellable, so that command fails before taking any lock.
@pytest.mark.parametrize("other", ["start", "entered_in_error", "assign_nurse"])
def test_a_command_holding_the_lock_first_wins_and_the_rectification_has_no_effect(identity_database, other) -> None:
    """Clinical review CS-F6: the reverse order of the race above. The rectification waits on the lock and then refuses
    (409/412), never cancelling an encounter that started, got a nurse or was invalidated meanwhile."""
    world = World(identity_database)
    appointment, encounter = world.check_in()
    world.clock.instant = BEFORE_THRESHOLD
    if other == "assign_nurse":
        nurse = staff_principal(identity_database, world.fixture, "NURSE", "nurse.reverse.c031@example.com")
        with identity_database() as db:
            world.nurse_staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    armed, locked, release, remove = _pause_first_lock_of_armed_thread(identity_database.kw["bind"])
    results = {}
    operation = _second_operation(world, other, appointment, encounter)
    rectify = lambda db: world.encounters.rectify_check_in(  # noqa: E731
        db, world.fixture.principal, appointment_public_id=appointment.public_id, expected_version=appointment.version,
        patient_public_id=world.patient_public_id, reason_code=REASON, request_id=None)

    def first():
        armed.on = True
        _run(results, "other", identity_database, operation)

    try:
        _race(first, lambda: _run(results, "rectify", identity_database, rectify), locked, release)
    finally:
        remove()
    assert results["other"] == "ok", results
    assert results["rectify"] in {"InvalidStateError", "PreconditionFailedError"}, results
    _row, encounters, _relationships, history, _occupancy = _state(identity_database, appointment.id)
    assert "CHECK_IN_RECTIFIED" not in history and all(status != "CANCELLED" for status, _version in encounters)


def test_check_in_racing_with_rectification_waits_and_then_creates_a_new_encounter(identity_database, monkeypatch) -> None:
    world = World(identity_database)
    appointment, first = world.check_in()
    world.clock.instant = BEFORE_THRESHOLD
    locked, release = _pause_after_locks(monkeypatch, world.encounters)
    results = {}
    rectify = lambda db: world.encounters.rectify_check_in(  # noqa: E731
        db, world.fixture.principal, appointment_public_id=appointment.public_id, expected_version=appointment.version,
        patient_public_id=world.patient_public_id, reason_code=REASON, request_id=None)
    check_in = lambda db: world.encounters.check_in(  # noqa: E731
        db, world.fixture.principal, appointment_public_id=appointment.public_id, expected_version=appointment.version + 1,
        request_id=None)
    _race(lambda: _run(results, "rectify", identity_database, rectify),
          lambda: _run(results, "check_in", identity_database, check_in), locked, release)
    assert results == {"rectify": "ok", "check_in": "ok"}, results
    _row, encounters, relationships, history, _occupancy = _state(identity_database, appointment.id)
    assert encounters == [("CANCELLED", 2), ("PLANNED", 1)]
    assert [r for r in relationships if r[1] == "ACTIVE"] == [("ACTIVE_CARE", "ACTIVE", None)]
    assert history == ["BOOKED", "CHECKED_IN", "CHECK_IN_RECTIFIED", "CHECKED_IN"]


# ------------------------------------------------------------------------------------------------ migration

def test_migration_0024_downgrade_refuses_while_rectifications_exist(identity_database) -> None:
    world = World(identity_database)
    appointment, _ = world.check_in()
    world.rectify(appointment)
    import importlib.util  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415
    path = Path(__file__).resolve().parents[1] / "migrations/versions/20261206_0024_c031_reception_completeness.py"
    spec = importlib.util.spec_from_file_location("migration_0024", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    with pytest.raises(DBAPIError, match="downgrade"):
        with identity_database.begin() as db:
            db.execute(text(module.DOWNGRADE_GUARD))
