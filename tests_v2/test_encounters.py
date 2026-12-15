"""Phase 9 Encounter and deterministic CareRelationship tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.v2.appointments.models import Appointment
from app.v2.appointments.service import AppointmentService
from app.v2.authorization.service import Principal
from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.clinical.service import EncounterService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import Practitioner, PractitionerService, ProfessionalCredential, StaffMember
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book


# C03-F08: check-in is accepted only on the local visit day. The scheduling fixture offers Mon 31 Aug 2026 from 08:00
# Europe/Rome, so the clinical chain runs at 07:30 Rome on that day (booking still precedes the first slot).
VISIT_NOW = datetime(2026, 8, 31, 5, 30, tzinfo=timezone.utc)


def phase9_services(clock=None):
    active_clock = clock or FrozenClock(VISIT_NOW)
    audit = AuditWriter(active_clock, audit_ip_hmac_key=AUDIT_HMAC_KEY)
    relationships = CareRelationshipService(active_clock, audit)
    scheduling = SchedulingService(active_clock, audit)
    appointments = AppointmentService(
        active_clock, audit, scheduling, care_relationships=relationships
    )
    return appointments, relationships, EncounterService(
        active_clock, audit, appointments, relationships
    )


def staff_principal(factory, fixture, role: str, email: str) -> Principal:
    user_id = create_user(factory, email=email, roles=(role,))
    with factory.begin() as db:
        user = db.get(User, user_id)
        user_role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        user_role.organization_id = fixture.organization_id
        user_role.location_id = fixture.location_id
        if role == "DOCTOR":
            practitioner = db.get(Practitioner, fixture.practitioner_id)
            staff = db.get(StaffMember, practitioner.staff_member_id)
        else:
            staff = StaffMember(
                organization_id=fixture.organization_id,
                user_id=user_id,
                employee_code=f"{role}-1",
                first_name="Nora",
                last_name="Bianchi",
                email=email,
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
            db.add(staff)
            db.flush()
        staff.user_id = user_id
        db.flush()
        return Principal(
            user_id=user_id,
            user_public_id=user.public_id,
            session_id=None,
            active_user_role_id=user_role.id,
            active_role_code=role,
            permissions=frozenset({"encounter.manage", "clinical.dossier.read", "observation.create"}),
            organization_id=fixture.organization_id,
            location_id=fixture.location_id,
        )


def checked_in(factory):
    fixture = build_scheduling_fixture(factory)
    appointments, relationships, encounters = phase9_services()
    booked = book(factory, fixture, service=appointments).appointment
    doctor = staff_principal(factory, fixture, "DOCTOR", "doctor.encounter@example.com")
    with factory() as db:
        appointment, encounter = encounters.check_in(
            db,
            fixture.principal,
            appointment_public_id=booked.public_id,
            expected_version=booked.version,
            request_id="check-in",
        )
    return fixture, doctor, appointments, relationships, encounters, appointment, encounter


def test_encounter_happy_path_changes_relationship_scopes_atomically(identity_database) -> None:
    fixture, doctor, _appointments, relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:
        active = db.scalar(select(CareRelationship).where(CareRelationship.scope == "ACTIVE_CARE", CareRelationship.status == "ACTIVE"))
        assert active is not None and active.encounter_id == encounter.id
        assert "encounter.manage" in relationships.effective_capabilities(db, patient_id=fixture.patient_id, practitioner_id=fixture.practitioner_id)
    with identity_database() as db:
        started = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id="start")
    with identity_database() as db:
        completed, fulfilled = encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=started.version, request_id="complete")
    assert completed.status == "COMPLETED"
    assert fulfilled.status == "FULFILLED"
    with identity_database() as db:
        follow_up = db.scalar(select(CareRelationship).where(CareRelationship.scope == "FOLLOW_UP", CareRelationship.status == "ACTIVE"))
        assert follow_up is not None
        assert follow_up.valid_until == VISIT_NOW + timedelta(days=30)
        assert db.scalar(select(func.count()).select_from(Encounter).where(Encounter.appointment_id == appointment.id)) == 1
        codes = set(db.scalars(select(AuditEvent.event_code)))
        assert {"PATIENT_CHECKED_IN", "ENCOUNTER_CREATED", "ENCOUNTER_STARTED", "ENCOUNTER_COMPLETED"} <= codes


@pytest.mark.parametrize(
    ("check_in_offset", "expected_late"),
    [(timedelta(minutes=10), False), (timedelta(minutes=10, seconds=1), True)],
)
def test_late_is_derived_from_check_in_history_boundary(
    identity_database, check_in_offset, expected_late
) -> None:
    fixture = build_scheduling_fixture(identity_database)
    booking_clock = FrozenClock(NOW)
    appointments, relationships, _encounters = phase9_services(booking_clock)
    booked = book(identity_database, fixture, service=appointments).appointment
    check_in_clock = FrozenClock(booked.starts_at + check_in_offset)
    appointments.clock = check_in_clock
    relationships.clock = check_in_clock
    encounters = EncounterService(
        check_in_clock, appointments.audit, appointments, relationships
    )

    with identity_database() as db:
        appointment, _encounter = encounters.check_in(
            db,
            fixture.principal,
            appointment_public_id=booked.public_id,
            expected_version=booked.version,
            request_id="late-boundary",
        )
    with identity_database() as db:
        persisted = db.get(Appointment, appointment.id)
        assert appointments.late_status(db, persisted) is expected_late


def test_duplicate_and_concurrent_check_in_create_one_encounter(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    appointments, _relationships, encounters = phase9_services()
    booked = book(identity_database, fixture, service=appointments).appointment

    def attempt():
        with identity_database() as db:
            try:
                encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=1, request_id=None)
                return "checked-in"
            except (InvalidStateError, PreconditionFailedError, ResourceNotFoundError):
                return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(lambda _value: attempt(), range(2)))
    assert outcomes.count("checked-in") == 1
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Encounter)) == 1


def test_doctor_scope_and_nurse_assignment_bound_access(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, encounters, _appointment, encounter = checked_in(identity_database)
    other_doctor = replace(doctor, user_id=create_user(identity_database, email="other.doctor@example.com", roles=("DOCTOR",)))
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.encounter@example.com")
    with identity_database() as db:
        staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == nurse.user_id))
        db.add(EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff_id, role_code="NURSE", task_scope="VITAL_SIGNS", status="ACTIVE", started_at=NOW, version=1))
        db.commit()
    with identity_database() as db:
        assert encounters.read(db, doctor, encounter.public_id, request_id=None).id == encounter.id
    with identity_database() as db:
        assert encounters.read(db, nurse, encounter.public_id, request_id=None).id == encounter.id
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, other_doctor, encounter.public_id, request_id=None)


@pytest.mark.parametrize("role", ["RECEPTION", "AUDITOR", "SYSADMIN", "PATIENT"])
def test_non_clinical_roles_receive_no_encounter_body(identity_database, role) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, _appointment, encounter = checked_in(identity_database)
    denied = replace(doctor, active_role_code=role, permissions=frozenset())
    with identity_database() as db, pytest.raises(ForbiddenError):
        encounters.read(db, denied, encounter.public_id, request_id=None)


def test_cross_organization_known_uuid_is_masked(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, encounters, _appointment, encounter = checked_in(identity_database)
    outsider = replace(doctor, organization_id=fixture.organization_id + 999, location_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        encounters.read(db, outsider, encounter.public_id, request_id=None)


@pytest.mark.parametrize("invalidated_model", [ProfessionalCredential, PractitionerService])
def test_check_in_revalidates_current_practitioner_eligibility(
    identity_database, invalidated_model
) -> None:
    fixture = build_scheduling_fixture(identity_database)
    appointments, _relationships, encounters = phase9_services()
    booked = book(identity_database, fixture, service=appointments).appointment
    with identity_database.begin() as db:
        row = db.scalar(
            select(invalidated_model).where(
                invalidated_model.practitioner_id == fixture.practitioner_id
            )
        )
        row.status = "REVOKED"
    with identity_database() as db, pytest.raises(InvalidStateError):
        encounters.check_in(
            db,
            fixture.principal,
            appointment_public_id=booked.public_id,
            expected_version=booked.version,
            request_id=None,
        )
    with identity_database() as db:
        assert db.get(Appointment, booked.id).status == "BOOKED"
        assert db.scalar(select(func.count()).select_from(Encounter)) == 0


def test_care_relationship_capabilities_union_and_manual_revocation(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    appointments, relationships, _encounters = phase9_services()
    book(identity_database, fixture, service=appointments)
    manager = replace(
        fixture.principal,
        active_role_code="HEALTH_MANAGER",
        permissions=frozenset({"care_relationship.manage"}),
    )
    # C07 DEC-C07-03 (setup only): the recipient practitioner must hold a current DOCTOR assignment.
    staff_principal(identity_database, fixture, "DOCTOR", "doctor.c07.longitudinal@example.com")
    with identity_database() as db:
        longitudinal = relationships.create_longitudinal(
            db,
            manager,
            patient_public_id=fixture.patient_public_id,
            practitioner_public_id=fixture.practitioner_public_id,
            activation="NOW",  # C07 final closure: the server clock sets the start
            valid_from=None,
            valid_until=NOW + timedelta(days=90),
            reason_code="CONTINUITY_OF_CARE",
        )
    with identity_database() as db:
        capabilities = relationships.effective_capabilities(
            db,
            patient_id=fixture.patient_id,
            practitioner_id=fixture.practitioner_id,
        )
        assert {"appointment.reason.read", "continuity.read"} <= capabilities
    with identity_database() as db:
        revoked = relationships.revoke_longitudinal(
            db,
            manager,
            public_id=longitudinal.public_id,
            expected_version=longitudinal.version,
            reason_code="PATIENT_REQUEST",
        )
        assert (revoked.status, revoked.version) == ("REVOKED", 2)
    with identity_database() as db:
        capabilities = relationships.effective_capabilities(
            db,
            patient_id=fixture.patient_id,
            practitioner_id=fixture.practitioner_id,
        )
        assert "continuity.read" not in capabilities
        assert "appointment.reason.read" in capabilities


def test_check_in_rolls_back_when_audit_fails(identity_database, monkeypatch) -> None:
    fixture = build_scheduling_fixture(identity_database)
    appointments, _relationships, encounters = phase9_services()
    booked = book(identity_database, fixture, service=appointments).appointment
    original = encounters.audit.append

    def fail_on_created(db, **kwargs):
        if kwargs["event_code"] == "ENCOUNTER_CREATED":
            raise RuntimeError("audit unavailable")
        return original(db, **kwargs)

    monkeypatch.setattr(encounters.audit, "append", fail_on_created)
    with identity_database() as db, pytest.raises(RuntimeError):
        encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=1, request_id=None)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Encounter)) == 0
        assert db.scalar(select(Appointment.status).where(Appointment.id == booked.id)) == "BOOKED"
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(CareRelationship.scope == "PRE_VISIT", CareRelationship.status == "ACTIVE")) == 1


def test_completion_rolls_back_fulfillment_and_follow_up_when_audit_fails(identity_database, monkeypatch) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:
        started = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    original = encounters.audit.append
    def fail_on_complete(db, **kwargs):
        if kwargs["event_code"] == "ENCOUNTER_COMPLETED":
            raise RuntimeError("audit unavailable")
        return original(db, **kwargs)
    monkeypatch.setattr(encounters.audit, "append", fail_on_complete)
    with identity_database() as db, pytest.raises(RuntimeError):
        encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=started.version, request_id=None)
    with identity_database() as db:
        assert db.get(Encounter, encounter.id).status == "IN_PROGRESS"
        assert db.get(Appointment, appointment.id).status == "CHECKED_IN"
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(CareRelationship.scope == "FOLLOW_UP", CareRelationship.status == "ACTIVE")) == 0


def test_entered_in_error_is_terminal_and_revokes_active_care(identity_database) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:
        errored, cancelled = encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=1, reason_code="WRONG_CHECK_IN", request_id=None)
    assert errored.status == "ENTERED_IN_ERROR"
    assert cancelled.status == "CANCELLED"
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(CareRelationship.appointment_id == appointment.id, CareRelationship.status == "ACTIVE")) == 0
        with pytest.raises(IntegrityError):
            db.add(Encounter(organization_id=errored.organization_id, location_id=errored.location_id, appointment_id=appointment.id, patient_id=errored.patient_id, responsible_practitioner_id=errored.responsible_practitioner_id, status="PLANNED", version=1, created_at=NOW, updated_at=NOW))
            db.commit()


@pytest.mark.parametrize("other_action", ["cancel", "no_show"])
def test_check_in_races_with_administrative_terminal_action(identity_database, other_action) -> None:
    fixture = build_scheduling_fixture(identity_database)
    appointments, _relationships, encounters = phase9_services()
    booked = book(identity_database, fixture, service=appointments).appointment
    if other_action == "no_show":
        appointments, _relationships, encounters = phase9_services(FrozenClock(booked.starts_at + timedelta(minutes=16)))

    def check_in():
        with identity_database() as db:
            try:
                encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=1, request_id=None)
                return "CHECKED_IN"
            except (InvalidStateError, PreconditionFailedError):
                return "REJECTED"

    def terminal():
        with identity_database() as db:
            try:
                if other_action == "cancel":
                    appointments.cancel(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=1, reason_code="TEST", request_id=None)
                    return "CANCELLED"
                appointments.mark_no_show(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=1, reason_code="TEST", request_id=None)
                return "NO_SHOW"
            except (InvalidStateError, PreconditionFailedError):
                return "REJECTED"

    with ThreadPoolExecutor(max_workers=2) as pool:
        values = [future.result() for future in (pool.submit(check_in), pool.submit(terminal))]
    assert values.count("REJECTED") == 1
    with identity_database() as db:
        appointment = db.get(Appointment, booked.id)
        encounter_count = db.scalar(select(func.count()).select_from(Encounter))
        assert (appointment.status, encounter_count) in {("CHECKED_IN", 1), ("CANCELLED", 0), ("NO_SHOW", 0)}


@pytest.mark.parametrize("race", ["double_start", "start_vs_error", "double_complete", "complete_vs_error"])
def test_encounter_transition_races_have_one_winner(identity_database, race) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, _appointment, encounter = checked_in(identity_database)
    if race in {"double_complete", "complete_vs_error"}:
        with identity_database() as db:
            encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)

    def run(action):
        with identity_database() as db:
            try:
                if action == "start":
                    encounters.start(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, request_id=None)
                elif action == "complete":
                    encounters.complete(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, request_id=None)
                else:
                    encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="RACE", request_id=None)
                return "won"
            except (InvalidStateError, PreconditionFailedError, ResourceNotFoundError):
                return "rejected"

    actions = {"double_start": ("start", "start"), "start_vs_error": ("start", "error"), "double_complete": ("complete", "complete"), "complete_vs_error": ("complete", "error")}[race]
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(run, actions))
    assert outcomes.count("won") == 1
