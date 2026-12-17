"""R01-C / R01-D: deactivation of a practitioner (or of its StaffMember) against the writes that change its impact.

Real PostgreSQL, two independent connections. The first transaction pauses right after its audit row (locks held, nothing
committed); the second is proven to be waiting on it (pg_blocking_pids) before the first is released. No sleep decides
an outcome. For every writer and both orders:
- deactivation first: the waiting write is refused and leaves nothing behind;
- write first: the waiting deactivation recomputes the impact, finds a different count and is 409 LIFECYCLE_IMPACT_CHANGED.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import replace
from datetime import timedelta
from itertools import count
from time import monotonic

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.v2.appointments.models import Appointment
from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import IdentityError, InvalidStateError, ResourceNotFoundError, SlotAlreadyBookedError
from app.v2.identity.models import AuditEvent
from app.v2.lifecycle.service import LifecycleService
from app.v2.organization.models import Patient, Practitioner, StaffMember
from app.v2.organization.service import OrganizationService
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.l2_support import other_organization
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book, first_slot
from tests_v2.test_c031_check_in_rectification import World
from tests_v2.test_c031_reschedule_after_start import NEXT_MONDAY, _slot
from tests_v2.test_c07_care_relationship_rules import ORG_MANAGER, SITE_MANAGER, _headers, rules  # noqa: F401
from tests_v2.test_c07_hm_concurrency import _pause_after, _race
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import phase9_services, staff_principal
from tests_v2.test_identity_api import identity_app

KINDS = ["practitioners", "staff"]


class Governance:
    """An organization-wide manager acting on the fixture practitioner (or its StaffMember) through the real service."""

    def __init__(self, factory, fixture, clock=None):
        self.factory, self.fixture = factory, fixture
        clock = clock or FrozenClock(NOW)
        self.service = LifecycleService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())
        self.manager = replace(fixture.principal, active_role_code="HEALTH_MANAGER", location_id=None,
                               permissions=frozenset({"staff.manage", "patient.update"}))

    def row(self, kind):
        with self.factory() as db:
            practitioner = db.get(Practitioner, self.fixture.practitioner_id)
            return practitioner if kind == "practitioners" else db.get(StaffMember, practitioner.staff_member_id)

    def counts(self, kind, public_id=None):
        with self.factory() as db:
            return self.service.impact(db, self.manager, resource_type=kind, public_id=public_id or self.row(kind).public_id).counts

    def command(self, kind, action="inactivate", counts=None, reason="ADMINISTRATIVE_CORRECTION"):   # in every closed list (C08 Q02)
        row = self.row(kind)

        def run():
            with self.factory() as db:
                return self.service.transition(db, self.manager, resource_type=kind, public_id=row.public_id, action=action,
                                               expected_version=row.version, reason_code=reason, request_id=None, expected_counts=counts)
        return run

    def events(self):
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED"))


def _relationships(factory, fixture):
    with factory() as db:
        return db.scalars(select(CareRelationship.status).where(CareRelationship.practitioner_id == fixture.practitioner_id,
                                                                CareRelationship.scope == "LONGITUDINAL")).all()


def _care(clock=None):
    clock = clock or FrozenClock(NOW)
    return CareRelationshipService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))


def _create(factory, fixture, care, manager, *, start=None, days=30):
    def run():
        with factory() as db:
            return care.create_longitudinal(db, manager, patient_public_id=fixture.patient_public_id,
                                            practitioner_public_id=fixture.practitioner_public_id, location_public_id=fixture.location_public_id,
                                            activation="SCHEDULED" if start else "NOW", valid_from=start,
                                            valid_until=(start or NOW) + timedelta(days=days), reason_code="CONTINUITY_OF_CARE")
    return run


# ---- R01-D: manual relationship ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("start", [None, NOW + timedelta(days=2)], ids=["now", "scheduled"])
@pytest.mark.parametrize("kind", KINDS)
def test_deactivation_first_refuses_the_waiting_relationship(rules, identity_database, monkeypatch, kind, start):  # noqa: F811
    fixture, _ = rules
    g, care = Governance(identity_database, fixture), _care()
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, g.command(kind, counts=g.counts(kind)), _create(identity_database, fixture, care, g.manager, start=start), reached, go, pid)
    assert first.status == "INACTIVE"
    assert isinstance(error, InvalidStateError), error
    assert _relationships(identity_database, fixture) == []
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_CREATED")) == 0


@pytest.mark.parametrize("kind", KINDS)
def test_relationship_first_is_counted_by_the_waiting_deactivation(rules, identity_database, monkeypatch, kind):  # noqa: F811
    fixture, _ = rules
    g, care = Governance(identity_database, fixture), _care()
    stale = g.counts(kind)
    reached, go, pid = _pause_after(care, "_audit", monkeypatch)
    _first, error = _race(identity_database, _create(identity_database, fixture, care, g.manager), g.command(kind, counts=stale), reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert g.row(kind).status == "ACTIVE" and g.events() == 0
    updated = g.counts(kind)
    assert updated["active_care_relationships"] == stale["active_care_relationships"] + 1
    assert g.command(kind, counts=updated)().status == "INACTIVE"       # explicit new confirmation
    assert _relationships(identity_database, fixture) == ["ACTIVE"]      # nothing is revoked automatically


def test_a_doctor_assignment_ended_first_refuses_the_waiting_relationship(rules, identity_database, monkeypatch):  # noqa: F811
    fixture, _ = rules
    g, care = Governance(identity_database, fixture), _care()

    class Admin:
        def end(self, db):
            db.execute(text("UPDATE user_roles SET active=false WHERE user_id=(SELECT s.user_id FROM staff_members s JOIN practitioners p "
                            "ON p.staff_member_id=s.id WHERE p.id=:p) AND is_current"), {"p": fixture.practitioner_id})
    admin = Admin()
    reached, go, pid = _pause_after(admin, "end", monkeypatch)

    def end():
        with identity_database() as db, db.begin():
            admin.end(db)
    _first, error = _race(identity_database, end, _create(identity_database, fixture, care, g.manager), reached, go, pid)
    assert isinstance(error, InvalidStateError), error
    assert _relationships(identity_database, fixture) == []


def test_a_patient_archived_first_refuses_the_waiting_relationship(rules, identity_database, monkeypatch):  # noqa: F811
    fixture, _ = rules
    g, care = Governance(identity_database, fixture), _care()
    with identity_database() as db:
        patient = db.get(Patient, fixture.patient_id); ref = patient.public_id, patient.version

    def archive():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="patients", public_id=ref[0], action="archive",
                                        expected_version=ref[1], reason_code="QA", request_id=None)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    _first, error = _race(identity_database, archive, _create(identity_database, fixture, care, g.manager), reached, go, pid)
    assert isinstance(error, ResourceNotFoundError), error
    assert _relationships(identity_database, fixture) == []


@pytest.mark.parametrize("kind", KINDS)
def test_archived_restored_and_reactivated_practitioner(rules, identity_database, kind):  # noqa: F811
    """A new relationship is possible only after the explicit reactivation; the existing one is never touched (pre-existing
    behaviour, unchanged by R01: it is effective again once the practitioner is ACTIVE)."""
    fixture, _ = rules
    g, care = Governance(identity_database, fixture), _care()
    _create(identity_database, fixture, care, g.manager)()
    with identity_database() as db:
        before = db.scalar(select(CareRelationship).where(CareRelationship.scope == "LONGITUDINAL"))
    later = _create(identity_database, fixture, care, g.manager, start=NOW + timedelta(days=60))
    g.command(kind, counts=g.counts(kind))()
    for action in ("archive", "restore"):
        with pytest.raises(InvalidStateError):
            later()
        g.command(kind, action)()
    with pytest.raises(InvalidStateError):
        later()
    g.command(kind, "activate")()
    later()
    with identity_database() as db:
        row = db.get(CareRelationship, before.id)
        assert (row.status, row.version, row.valid_until) == ("ACTIVE", before.version, before.valid_until)
    assert _relationships(identity_database, fixture) == ["ACTIVE", "ACTIVE"]


def test_future_relationships_are_counted_and_expired_ones_are_not(rules, identity_database):  # noqa: F811
    fixture, _ = rules
    g = Governance(identity_database, fixture)
    base = g.counts("practitioners")["active_care_relationships"]
    _create(identity_database, fixture, _care(), g.manager, start=NOW + timedelta(days=5))()
    assert g.counts("practitioners")["active_care_relationships"] == base + 1
    with identity_database.begin() as db:
        row = db.scalar(select(CareRelationship).where(CareRelationship.scope == "LONGITUDINAL"))
        row.valid_from, row.valid_until = NOW - timedelta(days=10), NOW         # end exclusive: ended exactly now
    assert g.counts("practitioners")["active_care_relationships"] == base


# ---- R01-C: the other counted writers --------------------------------------------------------------------------------------
def _writer(factory, name):
    """(fixture, clock, paused object, method, command, rows): a booking or the Reception check-in of a booked visit."""
    fixture = build_scheduling_fixture(factory)
    appointments, _relationships_service, encounters = phase9_services()
    if name == "booking":
        rows = lambda db: db.scalar(select(func.count()).select_from(Appointment))
        return fixture, encounters.clock, appointments, lambda: book(factory, fixture, service=appointments), rows
    booked = book(factory, fixture, service=appointments).appointment

    def check_in():
        with factory() as db:
            return encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id, expected_version=booked.version, request_id=None)
    return fixture, encounters.clock, encounters, check_in, lambda db: db.scalar(select(func.count()).select_from(Encounter))


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name, refusal", [("booking", SlotAlreadyBookedError), ("check-in", InvalidStateError)])
def test_deactivation_first_refuses_the_waiting_visit(identity_database, monkeypatch, name, refusal, kind):
    fixture, clock, _target, write, rows = _writer(identity_database, name)
    g = Governance(identity_database, fixture, clock)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, g.command(kind, counts=g.counts(kind)), write, reached, go, pid)
    assert first.status == "INACTIVE" and type(error) is refusal, error
    with identity_database() as db:
        assert rows(db) == 0


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("name, key", [("booking", "future_appointments"), ("check-in", "open_encounters")])
def test_visit_first_is_counted_by_the_waiting_deactivation(identity_database, monkeypatch, name, key, kind):
    fixture, clock, target, write, rows = _writer(identity_database, name)
    g = Governance(identity_database, fixture, clock)
    stale = g.counts(kind)
    reached, go, pid = _pause_after(target, "_audit", monkeypatch)
    _first, error = _race(identity_database, write, g.command(kind, counts=stale), reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert g.counts(kind)[key] == stale[key] + 1 and g.row(kind).status == "ACTIVE" and g.events() == 0
    with identity_database() as db:
        assert rows(db) == 1


def _nurse_context(factory):
    fixture, doctor, encounters, clinical, encounter, *_ = start_context(factory)
    nurse = staff_principal(factory, fixture, "NURSE", "nurse.r01.race@example.com")
    with factory() as db:
        nurse_staff = db.scalar(select(StaffMember).where(StaffMember.user_id == nurse.user_id))

    def assign():
        with factory() as db:
            return clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=nurse_staff.public_id,
                                         task_scope="VITAL_SIGNS", request_id=None)
    assign.doctor = doctor
    return Governance(factory, fixture, encounters.clock), clinical, encounter, nurse_staff, assign


def _nurses(factory, encounter):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(EncounterParticipant).where(
            EncounterParticipant.encounter_id == encounter.id, EncounterParticipant.role_code == "NURSE"))


@pytest.mark.parametrize("kind", KINDS)
def test_deactivation_first_refuses_the_waiting_nurse_assignment(identity_database, monkeypatch, kind):
    g, _clinical, encounter, _nurse, assign = _nurse_context(identity_database)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, g.command(kind, counts=g.counts(kind)), assign, reached, go, pid)
    assert first.status == "INACTIVE"
    assert isinstance(error, ResourceNotFoundError), error
    assert _nurses(identity_database, encounter) == 0


@pytest.mark.parametrize("kind", KINDS)
def test_nurse_assignment_first_is_counted_by_the_waiting_deactivation(identity_database, monkeypatch, kind):
    g, clinical, encounter, _nurse, assign = _nurse_context(identity_database)
    stale = g.counts(kind)
    reached, go, pid = _pause_after(clinical, "_audit", monkeypatch)
    _first, error = _race(identity_database, assign, g.command(kind, counts=stale), reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert g.row(kind).status == "ACTIVE" and _nurses(identity_database, encounter) == 1
    assert g.counts(kind)["nurse_assignments"] == stale["nurse_assignments"] + 1


def test_a_nurse_deactivated_first_is_not_assigned(identity_database, monkeypatch):
    """The Nurse's own StaffMember (no practitioner): since C08 Q08 with a listed reason and the confirmed counts; the assignment
    re-checks it under its lock."""
    g, _clinical, encounter, nurse, assign = _nurse_context(identity_database)
    counts = g.counts("staff", nurse.public_id)

    def deactivate():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version, reason_code="LEFT_ORGANIZATION", request_id=None, expected_counts=counts)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    _first, error = _race(identity_database, deactivate, assign, reached, go, pid)
    assert isinstance(error, ResourceNotFoundError), error
    assert _nurses(identity_database, encounter) == 0


def test_a_nurse_whose_role_expires_during_the_wait_is_not_assigned(identity_database, monkeypatch):
    """RV-R01-04 F6: the second check reads the clock after the wait, not the instant captured before it."""
    g, clinical, encounter, nurse, assign = _nurse_context(identity_database)

    class MovingClock:
        instant = g.service.clock.now()

        def now(self):
            return self.instant
    clock = MovingClock()
    monkeypatch.setattr(clinical, "clock", clock)
    end = clock.instant + timedelta(minutes=5)
    with identity_database.begin() as db:
        db.execute(text("UPDATE user_roles SET valid_until=:end WHERE user_id=:u AND is_current"), {"end": end, "u": nurse.user_id})

    class Holder:
        def hold(self, db):
            db.execute(text("SELECT id FROM staff_members WHERE id=:s FOR UPDATE"), {"s": nurse.id})
    holder = Holder()
    reached, go, pid = _pause_after(holder, "hold", monkeypatch)

    def late():
        with identity_database() as db, db.begin():
            holder.hold(db)                       # returns once the assignment is proven to wait here
            clock.instant = end                   # valid_until is exclusive: the role has just ended
    _first, error = _race(identity_database, late, assign, reached, go, pid)
    assert isinstance(error, ResourceNotFoundError), error
    assert _nurses(identity_database, encounter) == 0


def test_a_nurse_whose_role_is_ended_first_is_not_assigned(identity_database, monkeypatch):
    """RV-R01-03 F6: the assignment waits for a change of the Nurse's role in progress and then sees it."""
    _g, _clinical, encounter, nurse, assign = _nurse_context(identity_database)

    class Admin:
        def end(self, db):
            db.execute(text("UPDATE user_roles SET active=false, is_current=false WHERE user_id=:u AND is_current"), {"u": nurse.user_id})
    admin = Admin()
    reached, go, pid = _pause_after(admin, "end", monkeypatch)

    def end():
        with identity_database() as db, db.begin():
            admin.end(db)
    _first, error = _race(identity_database, end, assign, reached, go, pid)
    assert isinstance(error, ResourceNotFoundError), error
    assert _nurses(identity_database, encounter) == 0


def test_a_nurse_assigned_first_is_counted_among_the_own_activities(identity_database, monkeypatch):
    """RV-R01-03 F4b: the StaffMember being deactivated is the Nurse: the fifth count is the one that changes."""
    g, clinical, encounter, nurse, assign = _nurse_context(identity_database)
    stale = g.counts("staff", nurse.public_id)

    def deactivate():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version, reason_code="LEFT_ORGANIZATION", request_id=None, expected_counts=stale)
    reached, go, pid = _pause_after(clinical, "_audit", monkeypatch)
    _first, error = _race(identity_database, assign, deactivate, reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert g.counts("staff", nurse.public_id)["own_participations"] == stale["own_participations"] + 1


def _without_waiting(factory, practitioner_id, command):
    """Outcome of ``command`` while another transaction holds the practitioner's scheduling lock (a booking in progress) and
    the rows of the practitioner and of the StaffMember: neither an advisory nor a row lock may be waited for."""
    with ThreadPoolExecutor(max_workers=1) as pool, factory() as db:
        with db.begin():
            SchedulingLockManager().acquire_shared(db, {("practitioner", practitioner_id, "global")})
            staff_id = db.scalar(select(Practitioner.staff_member_id).where(Practitioner.id == practitioner_id).with_for_update())
            db.scalar(select(StaffMember.id).where(StaffMember.id == staff_id).with_for_update())
            waiting = pool.submit(command)
            try:
                return waiting.exception(timeout=5)
            except FutureTimeout:
                return "waited"


@pytest.mark.parametrize("kind", KINDS)
def test_a_refused_reason_never_waits_for_the_bookings_in_progress(rules, identity_database, kind):  # noqa: F811
    """RV-R01-03 F2: the link of the StaffMember is known before the locks, so a 422 takes none."""
    fixture, _ = rules
    g = Governance(identity_database, fixture)
    error = _without_waiting(identity_database, fixture.practitioner_id, g.command(kind, counts=g.counts(kind), reason="QA"))
    assert getattr(error, "code", None) == "REASON_NOT_ALLOWED", error


@pytest.mark.parametrize("kind", KINDS)
def test_a_resource_of_another_organization_is_refused_without_locks(rules, identity_database, kind):  # noqa: F811
    """RV-R01-03 F3 / RV-R01-04 F12: no lock and no waiting time tells that the identifier exists elsewhere."""
    fixture, _ = rules
    g = Governance(identity_database, fixture)
    command, (other, _site) = g.command(kind, counts=g.counts(kind)), other_organization(identity_database, "R01C-B")
    g.manager = replace(g.manager, organization_id=other)
    error = _without_waiting(identity_database, fixture.practitioner_id, command)
    assert isinstance(error, ResourceNotFoundError), error


@pytest.mark.parametrize("stale", [False, True], ids=["current", "stale"])
def test_the_practitioner_created_first_makes_the_waiting_deactivation_a_conflict(identity_database, monkeypatch, stale):
    """RV-R01-02 F2 (the other order): the deactivation waits for the new practitioner, then applies nothing by itself. Delta
    D2: with a stale If-Match the documented order holds, 412 before 409."""
    g, _clinical, _encounter, nurse, _assign = _nurse_context(identity_database)
    clock = FrozenClock(NOW)
    organization = OrganizationService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())
    counts = g.counts("staff", nurse.public_id)      # a Nurse: C08 Q08

    def provision():
        with identity_database() as db:
            return organization.create_practitioner(db, g.manager, staff_public_id=nurse.public_id, registration_scheme="OPI",
                                                    registration_number="R01-2", request_id=None)

    def deactivate():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version + int(stale), reason_code="LEFT_ORGANIZATION", request_id=None, expected_counts=counts)
    reached, go, pid = _pause_after(organization, "_audit", monkeypatch)
    _first, error = _race(identity_database, provision, deactivate, reached, go, pid)
    assert getattr(error, "code", None) == ("PRECONDITION_FAILED" if stale else "LIFECYCLE_IMPACT_CHANGED"), error
    with identity_database() as db:
        assert db.get(StaffMember, nurse.id).status == "ACTIVE" and g.events() == 0


def test_a_staff_member_deactivated_first_does_not_become_a_practitioner(identity_database, monkeypatch):
    """Provisioning path: a practitioner created while its StaffMember is being deactivated would skip the linked rules."""
    g, _clinical, _encounter, nurse, _assign = _nurse_context(identity_database)
    clock = FrozenClock(NOW)
    organization = OrganizationService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())
    counts = g.counts("staff", nurse.public_id)      # a Nurse: C08 Q08

    def deactivate():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version, reason_code="LEFT_ORGANIZATION", request_id=None, expected_counts=counts)

    def provision():
        with identity_database() as db:
            return organization.create_practitioner(db, g.manager, staff_public_id=nurse.public_id, registration_scheme="OPI",
                                                    registration_number="R01-1", request_id=None)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    _first, error = _race(identity_database, deactivate, provision, reached, go, pid)
    assert isinstance(error, ResourceNotFoundError), error


@pytest.mark.parametrize("kind", KINDS)
def test_two_deactivations_at_once_one_wins(rules, identity_database, monkeypatch, kind):  # noqa: F811
    fixture, _ = rules
    g = Governance(identity_database, fixture)
    counts = g.counts(kind)
    one, two = g.command(kind, counts=counts), g.command(kind, counts=counts)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, one, two, reached, go, pid)
    assert first.status == "INACTIVE" and getattr(error, "code", None) == "PRECONDITION_FAILED" and g.events() == 1


# ---- other writers and the real request sequence (RV-R01-03 F4c, F5) -------------------------------------------------------
def _late_visit(factory):
    """A BOOKED visit already past (not counted any more) and the command that moves it to the next week (counted again)."""
    world = World(factory)
    world.clock.instant = world.booked.ends_at + timedelta(minutes=30)
    slot = _slot(world, NEXT_MONDAY)

    def move():
        with factory() as db:
            return world.appointments.reschedule(db, world.fixture.principal, appointment_public_id=world.booked.public_id, expected_version=1,
                                                 starts_at=slot.starts_at, practitioner_public_id=world.fixture.practitioner_public_id,
                                                 slot_id=slot.slot_id, reason_code="LATE_ARRIVAL", timezone_name="Europe/Rome", request_id=None)
    return world, Governance(factory, world.fixture, world.clock), move


@pytest.mark.parametrize("kind", KINDS)
def test_deactivation_first_refuses_the_waiting_reschedule(identity_database, monkeypatch, kind):
    world, g, move = _late_visit(identity_database)
    reached, go, pid = _pause_after(g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, g.command(kind, counts=g.counts(kind)), move, reached, go, pid)
    assert first.status == "INACTIVE" and type(error) is SlotAlreadyBookedError, error
    with identity_database() as db:
        row = db.get(Appointment, world.booked.id)
        assert (row.version, row.starts_at) == (1, world.booked.starts_at)


@pytest.mark.parametrize("kind", KINDS)
def test_reschedule_first_is_counted_by_the_waiting_deactivation(identity_database, monkeypatch, kind):
    world, g, move = _late_visit(identity_database)
    stale = g.counts(kind)
    reached, go, pid = _pause_after(world.appointments, "_audit", monkeypatch)
    _first, error = _race(identity_database, move, g.command(kind, counts=stale), reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert (stale["future_appointments"], g.counts(kind)["future_appointments"]) == (0, 1) and g.row(kind).status == "ACTIVE"


@pytest.mark.parametrize("first_is", ["deactivation", "relationship"])
def test_two_real_sessions_over_http_in_both_orders(rules, identity_database, runtime_settings, monkeypatch, first_is):  # noqa: F811
    """The same race through the API: session, permission and CSRF checks included, two signed-in accounts."""
    fixture, _ = rules
    app = identity_app(runtime_settings)
    with TestClient(app) as one, TestClient(app) as two:
        manager, site = _headers(one, ORG_MANAGER), _headers(two, SITE_MANAGER)
        path = f"/api/v2/admin/lifecycle/practitioners/{fixture.practitioner_public_id}"
        preview = one.get(f"{path}/impact", headers=manager)
        outcomes = {}

        def deactivate():
            outcomes["deactivation"] = one.post(f"{path}/inactivate", headers={**manager, "If-Match": preview.headers["ETag"]},
                                                json={"reason_code": "LEFT_ORGANIZATION", "expected_counts": preview.json()["data"]["counts"]})

        def relate():
            outcomes["relationship"] = two.post("/api/v2/care-relationships/longitudinal", headers=site, json={
                "activation": "NOW", "patient_public_id": str(fixture.patient_public_id), "practitioner_public_id": str(fixture.practitioner_public_id),
                "location_public_id": str(fixture.location_public_id), "valid_until": (NOW + timedelta(days=30)).isoformat(),
                "reason_code": "CONTINUITY_OF_CARE"})
        if first_is == "deactivation":
            target, name, order = app.state.lifecycle_service.audit, "append", (deactivate, relate)
        else:
            target, name, order = app.state.care_relationship_service, "_audit", (relate, deactivate)
        reached, go, pid = _pause_after(target, name, monkeypatch)
        _first, error = _race(identity_database, *order, reached, go, pid)
    assert error is None, error
    seen = {key: (response.status_code, response.json().get("code")) for key, response in outcomes.items()}
    if first_is == "deactivation":
        assert seen == {"deactivation": (200, None), "relationship": (409, "INVALID_STATE_TRANSITION")}, seen
        assert _relationships(identity_database, fixture) == []
    else:
        assert seen == {"relationship": (201, None), "deactivation": (409, "LIFECYCLE_IMPACT_CHANGED")}, seen
        assert _relationships(identity_database, fixture) == ["ACTIVE"]


def test_mixed_writers_never_deadlock(identity_database, monkeypatch):
    """Deactivations and reactivations of both kinds against bookings, relationships and Nurse assignments, repeated: every
    refusal is a domain error, never a database one (a deadlock would surface as OperationalError)."""
    g, clinical, encounter, _nurse, assign = _nurse_context(identity_database)
    care, done = _care(g.service.clock), Counter()
    ticks, base = count(1), g.service.clock.now()

    class Ticking:                                     # each participation needs its own start instant
        def now(self):
            return base + timedelta(microseconds=next(ticks))
    monkeypatch.setattr(clinical, "clock", Ticking())
    appointments = phase9_services()[0]
    slot = first_slot(identity_database, g.fixture)

    def toggle(kind):
        def run():
            g.command(kind, counts=g.counts(kind))(); g.command(kind, action="activate")()
        return run

    def participate():
        with identity_database() as db:                # a previous end may have been refused while the Doctor was inactive
            row = db.scalar(select(EncounterParticipant).where(EncounterParticipant.encounter_id == encounter.id,
                                                               EncounterParticipant.role_code == "NURSE", EncounterParticipant.status == "ACTIVE"))
        row = row or assign()
        with identity_database() as db:
            clinical.end_participation(db, assign.doctor, participant_public_id=row.public_id, expected_version=row.version, request_id=None)

    def relate():
        row = _create(identity_database, g.fixture, care, g.manager)()
        with identity_database() as db:
            care.revoke_longitudinal(db, g.manager, public_id=row.public_id, expected_version=row.version, reason_code="END_OF_CARE")

    def appoint():
        with identity_database() as db:
            row = appointments.create(db, g.fixture.principal, patient_public_id=g.fixture.patient_public_id, service_public_id=g.fixture.service_public_id,
                                      location_public_id=g.fixture.location_public_id, starts_at=slot.starts_at,
                                      practitioner_public_id=g.fixture.practitioner_public_id, slot_id=slot.slot_id, idempotency_key=f"stress-{next(ticks)}",
                                      request_fingerprint=b"0" * 32, timezone_name="Europe/Rome", request_id=None).appointment
        with identity_database() as db:
            appointments.cancel(db, g.fixture.principal, appointment_public_id=row.public_id, expected_version=row.version,
                                reason_code="PATIENT_REQUEST", request_id=None)

    expected = {"LIFECYCLE_IMPACT_CHANGED", "PRECONDITION_FAILED", "INVALID_STATE_TRANSITION", "RESOURCE_NOT_FOUND", "SLOT_ALREADY_BOOKED",
                "RESOURCE_CONFLICT"}                   # RESOURCE_CONFLICT: the 409 of an IntegrityError (Nurse still assigned)
    deadline = monotonic() + 60

    def everyone():
        return done["practitioners"] + done["staff"] > 0 and all(done[name] for name in ("relate", "participate", "appoint"))

    def loop(name, command):
        rounds = 0                                     # at least 12 each, then on until every kind of write has succeeded once
        while rounds < 12 or (not everyone() and monotonic() < deadline):
            rounds += 1
            try:
                command(); done[name] += 1
            except (IdentityError, IntegrityError) as error:
                code = getattr(error, "code", None) if isinstance(error, IdentityError) else "RESOURCE_CONFLICT"
                assert code in expected, (name, error)
                if isinstance(error, IntegrityError):  # only the Nurse still assigned; any other constraint is a defect
                    assert error.orig.diag.constraint_name == "uq_encounter_participants_active_staff", (name, error)
                done[f"{name} refused"] += 1
    commands = {"practitioners": toggle("practitioners"), "staff": toggle("staff"), "participate": participate, "relate": relate, "appoint": appoint}
    with ThreadPoolExecutor(max_workers=len(commands)) as pool:
        for future in [pool.submit(loop, *item) for item in commands.items()]:
            future.result(timeout=120)
    assert sum(done.values()) >= 12 * len(commands) and everyone(), done
    print(dict(done))
