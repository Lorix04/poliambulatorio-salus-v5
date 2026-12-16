"""R01 closure, R01-BL-07 and R01-BL-16: the concurrent orders left unproven by the R01 delivery. Real PostgreSQL, two connections.

- BL-07: the role or the site of a Doctor or Nurse is changed through the real command (``POST /admin/users/{id}/roles``, two
  signed-in accounts) while a relationship or an assignment is being created, in both orders.
- BL-16: a SCHEDULED start reached during the wait; archive, restore and activate against a booking, in both orders.
A later change is a later operation: it never cancels or reassigns what was recorded before it (C08 decisions Q03, Q06, Q07).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import replace
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import CareRelationship, EncounterParticipant
from app.v2.identity.errors import CareRelationshipStartError, InvalidStateError, ResourceNotFoundError, SlotAlreadyBookedError
from app.v2.identity.models import AuditEvent, Role, User, UserRole
from app.v2.organization.models import HealthcareService, Location, Organization, Patient, Practitioner, Room, StaffMember
from tests_v2.identity_support import NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import first_slot
from tests_v2.test_c07_care_relationship_rules import ORG_MANAGER, _headers, rules  # noqa: F401
from tests_v2.test_c07_hm_concurrency import _pause_after, _race
from tests_v2.test_encounters import phase9_services
from tests_v2.test_identity_api import identity_app
from tests_v2.test_r01_lifecycle_concurrency import KINDS, Governance, _care, _create, _relationships
from tests_v2.test_r01_lock_wait import Assignment, _nurses

ADMIN = "sysadmin.r01closure@example.com"


# ---- R01-BL-07: the real role change ------------------------------------------------------------------------------------------
class RoleChange:
    """The SYSADMIN command that closes the current assignment of ``user_id`` and opens another one."""

    def __init__(self, factory, app, client, user_id):
        create_user(factory, email=ADMIN, roles=("SYSADMIN",))
        self.factory, self.app, self.client, self.user_id = factory, app, client, user_id
        self.headers = _headers(client, ADMIN)
        with factory() as db:
            self.user = db.get(User, user_id).public_id
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id, UserRole.is_current.is_(True)))
            self.organization = db.get(Organization, assignment.organization_id).public_id
            self.location = db.get(Location, assignment.location_id).public_id

    def command(self, role, location=None):
        etag = self.client.get(f"/api/v2/admin/users/{self.user}").headers["etag"]
        return lambda: self.client.post(f"/api/v2/admin/users/{self.user}/roles", headers={**self.headers, "If-Match": etag}, json={
            "role_code": role, "organization_public_id": str(self.organization), "location_public_id": str(location or self.location), "reason_code": "JOB_CHANGE"})

    def pause(self, monkeypatch):
        return _pause_after(self.app.state.identity_service.audit, "append", monkeypatch, when=lambda *a, **k: k.get("event_code") == "USER_ROLE_REASSIGNED")

    def current(self):
        with self.factory() as db:
            return db.execute(select(Role.code, UserRole.location_id).join(Role, Role.id == UserRole.role_id)
                              .where(UserRole.user_id == self.user_id, UserRole.is_current.is_(True))).all()


def _both(factory, first, second, paused):
    """Run the race over HTTP; both commands answer (an exception would be a server error)."""
    answers = {}

    def keep(name, command):
        def run():
            answers[name] = command()
        return run
    _first, error = _race(factory, keep("first", first), keep("second", second), *paused)
    assert error is None, error
    return [(answers[name].status_code, answers[name].json().get("code")) for name in ("first", "second")]


def _doctor_case(factory, fixture, runtime_settings, one, two, app):
    headers = _headers(one, ORG_MANAGER)
    with factory() as db:
        user_id = db.scalar(select(StaffMember.user_id).join(Practitioner, Practitioner.staff_member_id == StaffMember.id).where(Practitioner.id == fixture.practitioner_id))

    def relate():
        return one.post("/api/v2/care-relationships/longitudinal", headers=headers, json={
            "activation": "NOW", "patient_public_id": str(fixture.patient_public_id), "practitioner_public_id": str(fixture.practitioner_public_id),
            "location_public_id": str(fixture.location_public_id), "valid_until": (NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE"})
    return RoleChange(factory, app, two, user_id), relate


@pytest.mark.parametrize("change", ["other role", "other site", "same role and site"])
def test_a_doctor_reassigned_first_refuses_the_waiting_relationship(rules, identity_database, runtime_settings, monkeypatch, change):  # noqa: F811
    """The assignment read before the wait is closed: nothing is created on it. When the Doctor is still a Doctor of that site a
    new explicit attempt succeeds on the new assignment."""
    fixture, other = rules
    app = identity_app(runtime_settings)
    with TestClient(app) as one, TestClient(app) as two:
        roles, relate = _doctor_case(identity_database, fixture, runtime_settings, one, two, app)
        command = roles.command("RECEPTION" if change == "other role" else "DOCTOR", other.public_id if change == "other site" else None)
        assert _both(identity_database, command, relate, roles.pause(monkeypatch)) == [(201, None), (409, "INVALID_STATE_TRANSITION")]
        assert _relationships(identity_database, fixture) == []
        again = relate()
    expected = {"other role": (409, "INVALID_STATE_TRANSITION"), "other site": (404, "RESOURCE_NOT_FOUND"), "same role and site": (201, None)}[change]
    assert (again.status_code, again.json().get("code")) == expected
    with identity_database() as db:
        events = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_CREATED"))
    assert events == len(_relationships(identity_database, fixture)) == (1 if change == "same role and site" else 0)


def test_a_relationship_created_first_stays_as_recorded_when_the_role_changes_after_it(rules, identity_database, runtime_settings, monkeypatch):  # noqa: F811
    fixture, _ = rules
    app = identity_app(runtime_settings)
    with TestClient(app) as one, TestClient(app) as two:
        roles, relate = _doctor_case(identity_database, fixture, runtime_settings, one, two, app)
        paused = _pause_after(app.state.care_relationship_service, "_audit", monkeypatch)
        assert _both(identity_database, relate, roles.command("RECEPTION"), paused) == [(201, None), (201, None)]
    assert roles.current() == [("RECEPTION", fixture.location_id)] and _relationships(identity_database, fixture) == ["ACTIVE"]


@pytest.mark.parametrize("change", ["other role", "other site", "same role and site"])
def test_a_nurse_reassigned_first_is_assigned_only_if_still_eligible(identity_database, runtime_settings, monkeypatch, change):
    case = Assignment(identity_database, runtime_settings)
    with identity_database.begin() as db:
        other = Location(organization_id=case.fixture.organization_id, code="R01-CL", name="Sede R01", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other); db.flush(); other_site = other.public_id
    with case.client, TestClient(case.app) as admin:
        roles = RoleChange(identity_database, case.app, admin, case.nurse.user_id)
        assign = case.prepare()
        command = roles.command("RECEPTION" if change == "other role" else "NURSE", other_site if change == "other site" else None)
        eligible = change == "same role and site"
        outcome = _both(identity_database, command, assign, roles.pause(monkeypatch))
    assert outcome == [(201, None), (201, None) if eligible else (404, "RESOURCE_NOT_FOUND")]
    assert _nurses(identity_database) == int(eligible)


def test_a_nurse_assigned_first_stays_as_recorded_when_the_role_changes_after_it(identity_database, runtime_settings, monkeypatch):
    case = Assignment(identity_database, runtime_settings)
    with case.client, TestClient(case.app) as admin:
        roles = RoleChange(identity_database, case.app, admin, case.nurse.user_id)
        assign = case.prepare()
        paused = _pause_after(case.app.state.clinical_record_service, "_audit", monkeypatch)
        assert _both(identity_database, assign, roles.command("RECEPTION"), paused) == [(201, None), (201, None)]
    assert roles.current() == [("RECEPTION", case.fixture.location_id)]
    with identity_database() as db:
        assert db.scalars(select(EncounterParticipant.status).where(EncounterParticipant.role_code == "NURSE")).all() == ["ACTIVE"]


# ---- R01-BL-16: a SCHEDULED start reached during the wait ----------------------------------------------------------------------
@pytest.mark.parametrize("margin, accepted", [(timedelta(microseconds=1), True), (timedelta(0), False), (-timedelta(minutes=1), False)],
                         ids=["one microsecond before", "exactly at the start", "after the start"])
def test_a_scheduled_start_reached_during_the_wait(rules, identity_database, monkeypatch, margin, accepted):  # noqa: F811
    """The instant read after the wait decides; the start is never turned into an immediate activation."""
    fixture, _ = rules

    class MovingClock:
        instant = NOW

        def now(self):
            return self.instant
    clock = MovingClock()
    g, care, start = Governance(identity_database, fixture), _care(clock), NOW + timedelta(minutes=5)
    paused = _pause_after(care, "_audit", monkeypatch)
    held = care._audit

    def late(*args, **kwargs):                      # returns once the second creation is proven to wait on the pair
        held(*args, **kwargs)
        clock.instant = start - margin
    monkeypatch.setattr(care, "_audit", late)
    first = _create(identity_database, fixture, care, g.manager, start=NOW + timedelta(days=90))
    _row, error = _race(identity_database, first, _create(identity_database, fixture, care, g.manager, start=start), *paused)
    with identity_database() as db:
        starts = sorted(db.scalars(select(CareRelationship.valid_from).where(CareRelationship.scope == "LONGITUDINAL")).all())
    if accepted:
        assert error is None and starts == [start, NOW + timedelta(days=90)]
    else:
        assert type(error) is CareRelationshipStartError, error
        assert starts == [NOW + timedelta(days=90)]


# ---- R01-BL-16: archive, restore and activate against a booking ----------------------------------------------------------------
class Desk:
    """A booking of a free slot chosen before the race, and the lifecycle of the resources it uses."""
    MODELS = {"practitioners": Practitioner, "staff": StaffMember, "patients": Patient, "locations": Location, "rooms": Room, "services": HealthcareService}

    def __init__(self, factory):
        self.factory, self.fixture = factory, build_scheduling_fixture(factory)
        self.appointments, _relationships_service, encounters = phase9_services()
        self.slot = first_slot(factory, self.fixture)
        self.g = Governance(factory, self.fixture, encounters.clock)
        self.g.manager = replace(self.g.manager, permissions=self.g.manager.permissions | {"organization.manage", "catalog.manage"})
        fixture = self.fixture
        self.ids = {"practitioners": fixture.practitioner_id, "patients": fixture.patient_id, "locations": fixture.location_id, "rooms": fixture.room_id,
                    "services": fixture.service_id, "staff": self.g.row("staff").id}

    def book(self):
        fixture, slot = self.fixture, self.slot
        with self.factory() as db:
            return self.appointments.create(db, fixture.principal, patient_public_id=fixture.patient_public_id, service_public_id=fixture.service_public_id,
                                            location_public_id=fixture.location_public_id, starts_at=slot.starts_at, practitioner_public_id=fixture.practitioner_public_id,
                                            slot_id=slot.slot_id, idempotency_key="closure-booking", request_fingerprint=b"1" * 32, timezone_name="Europe/Rome", request_id=None)

    def row(self, kind):
        with self.factory() as db:
            return db.get(self.MODELS[kind], self.ids[kind])

    def change(self, kind, action):
        row = self.row(kind)

        def run():
            with self.factory() as db:
                return self.g.service.transition(db, self.g.manager, resource_type=kind, public_id=row.public_id, action=action, expected_version=row.version,
                                                 reason_code="ADMINISTRATIVE_CORRECTION", request_id=None)
        return run

    def prepare(self, kind, status):
        """The ordinary sequence ACTIVE -> INACTIVE -> ARCHIVED of a professional."""
        if status != "ACTIVE":
            self.g.command(kind, counts=self.g.counts(kind))()
        if status == "ARCHIVED":
            self.change(kind, "archive")()

    def booked(self):
        with self.factory() as db:
            return db.scalars(select(Appointment.status)).all()


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action, before, after", [("archive", "INACTIVE", "ARCHIVED"), ("restore", "ARCHIVED", "INACTIVE"), ("activate", "INACTIVE", "ACTIVE")])
def test_a_professional_transition_first_never_lets_a_booking_in(identity_database, monkeypatch, action, before, after, kind):
    """Until the transition is committed the professional is not bookable: the booking is refused at once, with no wait. Only
    after a committed reactivation does a new explicit booking succeed."""
    desk = Desk(identity_database)
    desk.prepare(kind, before)
    reached, go, _pid = _pause_after(desk.g.service.audit, "append", monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        transition = pool.submit(desk.change(kind, action))
        assert reached.wait(10)
        try:
            error = pool.submit(desk.book).exception(timeout=5)
        except FutureTimeout:
            error = "waited"
        finally:
            go.set()
        assert transition.result(timeout=10).status == after
    assert type(error) is SlotAlreadyBookedError, error
    assert desk.booked() == []
    if action == "activate":
        desk.book()
        assert desk.booked() == ["BOOKED"]
    else:
        with pytest.raises(SlotAlreadyBookedError):
            desk.book()


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["archive", "restore", "activate"])
def test_a_booking_first_makes_the_waiting_professional_transition_a_refusal(identity_database, monkeypatch, action, kind):
    """A booking in progress implies an ACTIVE professional: archive never skips the deactivation and its confirmed impact, the
    other two do not apply."""
    desk = Desk(identity_database)
    version = desk.row(kind).version
    paused = _pause_after(desk.appointments, "_audit", monkeypatch)
    _booking, error = _race(identity_database, desk.book, desk.change(kind, action), *paused)
    assert type(error) is InvalidStateError, error
    assert (desk.row(kind).status, desk.row(kind).version) == ("ACTIVE", version) and desk.g.events() == 0
    assert desk.booked() == ["BOOKED"]


# An inactive patient, service or site is not found (as for a booking sent later); a room that is gone leaves no free slot.
ARCHIVED_FIRST = {"patients": ResourceNotFoundError, "services": ResourceNotFoundError, "locations": ResourceNotFoundError, "rooms": SlotAlreadyBookedError}


@pytest.mark.parametrize("kind", list(ARCHIVED_FIRST))
def test_a_resource_archived_first_refuses_the_waiting_booking(identity_database, monkeypatch, kind):
    desk = Desk(identity_database)
    paused = _pause_after(desk.g.service.audit, "append", monkeypatch)
    first, error = _race(identity_database, desk.change(kind, "archive"), desk.book, *paused)
    assert first.status == "ARCHIVED" and type(error) is ARCHIVED_FIRST[kind], error
    assert desk.booked() == []


@pytest.mark.parametrize("kind", list(ARCHIVED_FIRST))
def test_a_booking_first_is_kept_by_the_waiting_archive_of_a_resource(identity_database, monkeypatch, kind):
    """Existing contract (data-lifecycle.md): the archive waits for the booking, then applies as a later operation; it cancels
    nothing. Only practitioners and staff have an impact to confirm (R01-C)."""
    desk = Desk(identity_database)
    paused = _pause_after(desk.appointments, "_audit", monkeypatch)
    _booking, error = _race(identity_database, desk.book, desk.change(kind, "archive"), *paused)
    assert error is None, error
    assert desk.row(kind).status == "ARCHIVED" and desk.booked() == ["BOOKED"]


# The way back of the other resources: the patient returns from ARCHIVED straight to ACTIVE, the others from INACTIVE.
RETURNS = [("patients", "archive", "restore"), ("services", "inactivate", "activate"), ("locations", "inactivate", "activate"), ("rooms", "inactivate", "activate")]


@pytest.mark.parametrize("kind, leave, back", RETURNS, ids=[row[0] for row in RETURNS])
def test_a_resource_coming_back_is_bookable_only_after_its_commit(identity_database, monkeypatch, kind, leave, back):
    desk = Desk(identity_database)
    desk.change(kind, leave)()
    reached, go, _pid = _pause_after(desk.g.service.audit, "append", monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        transition = pool.submit(desk.change(kind, back))
        assert reached.wait(10)
        try:
            error = pool.submit(desk.book).exception(timeout=5)
        except FutureTimeout:
            error = "waited"
        finally:
            go.set()
        assert transition.result(timeout=10).status == "ACTIVE"
    assert type(error) is ARCHIVED_FIRST[kind], error
    assert desk.booked() == []
    desk.book()                                       # a new explicit booking, after the commit
    assert desk.booked() == ["BOOKED"]


@pytest.mark.parametrize("kind, leave, back", RETURNS, ids=[row[0] for row in RETURNS])
def test_a_booking_first_makes_the_waiting_return_of_a_resource_a_refusal(identity_database, monkeypatch, kind, leave, back):
    """A booking in progress implies an ACTIVE resource: there is nothing to bring back, nothing changes."""
    desk = Desk(identity_database)
    version = desk.row(kind).version
    paused = _pause_after(desk.appointments, "_audit", monkeypatch)
    _booking, error = _race(identity_database, desk.book, desk.change(kind, back), *paused)
    assert type(error) is InvalidStateError, error
    assert (desk.row(kind).status, desk.row(kind).version) == ("ACTIVE", version) and desk.g.events() == 0
    assert desk.booked() == ["BOOKED"]
