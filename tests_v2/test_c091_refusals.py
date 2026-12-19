"""C09.1 decisions C09-Q07, C09-Q08 and C09-Q09 (mandate C09.1 §2.5).

* Q07: a Nurse who completes a visible encounter in a valid state is refused by role: 403 and exactly one ACCESS_DENIED. The
  perimeter keeps its precedence: an encounter the Nurse cannot see stays the audited 404.
* Q08: an authorized Doctor who assigns a nurse to a concluded encounter meets a state: 409 INVALID_STATE_TRANSITION, no denial.
* Q09: the creation of a staff member answers the same 404 for an unknown account and for an account of another organization,
  and records the same refusal; appointments and check-in outside the caller's perimeter follow the single refusal rule.

Every case compares the public answer, the uniqueness of the event, its territorial visibility and the absence of domain writes."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select, update

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.audit.service import AuditQueryService
from app.v2.clinical.models import CareRelationship, Encounter
from app.v2.clinical.service import RECTIFICATION_REASONS, EncounterService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ForbiddenError, InvalidStateError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import Location, StaffMember
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.l2_support import other_organization
from tests_v2.test_audit_outbox_notifications import principal as reader
from tests_v2.test_c03_reception_backend import _booked
from tests_v2.test_c09_refusal_audit import (  # noqa: F401  (pytest fixtures)
    REQUEST, SCOPE, _assign, _encounter, _signed, _snapshot, as_runtime, clinic, denials, meta, office, ORG,
)

ROLE = None


def _answer(error):
    return error.status_code, error.code


# ---------------------------------------------------------------------------------------------------------------- Q07
def test_q07_a_nurse_who_completes_a_visible_encounter_is_refused_by_role_once(clinic, identity_database, as_runtime):
    before = _snapshot(identity_database)
    with as_runtime() as db, pytest.raises(ForbiddenError) as refused:
        _encounter(clinic, "nurse", "complete")(db)
    assert _answer(refused.value) == (403, "FORBIDDEN")
    assert [(r.target_type, r.target_public_id, r.metadata_json, r.outcome, r.active_role_code, r.request_id) for r in denials(identity_database)] == [
        ("Encounter", clinic["encounter"].public_id, meta("encounter.manage", ROLE), "DENIED", "NURSE", REQUEST)]
    assert _snapshot(identity_database) == before


def test_q07_the_role_is_answered_before_the_version(clinic, identity_database):
    with identity_database() as db, pytest.raises(ForbiddenError):
        _encounter(clinic, "nurse", "complete", version=99)(db)
    assert len(denials(identity_database)) == 1


def test_q07_the_perimeter_keeps_its_precedence(clinic, identity_database):
    missing = uuid4()
    with identity_database() as db, pytest.raises(ResourceNotFoundError) as refused:
        _encounter(clinic, "nurse", "complete", encounter=missing)(db)
    assert _answer(refused.value) == (404, "RESOURCE_NOT_FOUND")
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in denials(identity_database)] == [
        ("Encounter", missing, meta("encounter.manage", SCOPE))]


def test_q07_the_responsible_doctor_still_completes(clinic, identity_database):
    with identity_database() as db:
        row, appointment = _encounter(clinic, "doctor", "complete")(db)
    assert (row.status, appointment.status) == ("COMPLETED", "FULFILLED")
    assert denials(identity_database) == []


# ---------------------------------------------------------------------------------------------------------------- Q08
def test_q08_an_assignment_to_a_concluded_encounter_is_a_state_without_a_denial(clinic, identity_database):
    with identity_database() as db:
        _encounter(clinic, "doctor", "complete")(db)
    with identity_database.begin() as db:      # the relationship outlives the visit, so that only the state refuses
        db.execute(update(CareRelationship).where(CareRelationship.encounter_id == clinic["encounter"].id)
                   .values(status="ACTIVE", valid_until=NOW + timedelta(days=5)))
    before = _snapshot(identity_database)
    with identity_database() as db, pytest.raises(InvalidStateError) as refused:
        _assign(clinic, "doctor")(db)
    assert _answer(refused.value) == (409, "INVALID_STATE_TRANSITION")
    assert denials(identity_database) == []
    assert _snapshot(identity_database) == before


def test_q08_a_nurse_assigning_on_a_concluded_encounter_meets_the_perimeter_first(clinic, identity_database):
    """The completion ends the Nurse's assignment: the encounter is no longer visible to her, and the perimeter answers before
    the role and the state (precedence kept, mandate §2.5). Written as a role refusal before RED05 showed the precedence.
    Characterisation test (review F15): it passes on C09 and on C09.1 alike; it pins the precedence, it is not RED/GREEN evidence."""
    with identity_database() as db:
        _encounter(clinic, "doctor", "complete")(db)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _assign(clinic, "nurse")(db)
    assert [r.metadata_json for r in denials(identity_database)] == [meta("encounter.manage", SCOPE)]


# ------------------------------------------------------------------------------------------------------- Q09, accounts
def _staff_with_account(client, session, refs, user_public_id):
    return client.post("/api/v2/admin/staff", headers=session, json={
        "organization_public_id": str(refs["own_org"]), "user_public_id": str(user_public_id), "role_code": "NURSE",
        "employee_code": f"C091-{uuid4().hex[:6]}", "first_name": "Eva", "last_name": "Prova", "email": "eva.c091@example.com"})


def _public(answer):
    body = answer.json()
    return answer.status_code, {key: value for key, value in body.items() if key not in {"request_id", "trace_id"}}


def test_q09_an_unknown_account_and_a_foreign_one_give_the_same_404_and_the_same_record(office, identity_database):
    refs, client = office
    foreign_org, _site = other_organization(identity_database, "C091A")
    foreign_user = create_user(identity_database, email="nurse.foreign.c091@example.com", roles=("NURSE",))
    with identity_database.begin() as db:
        db.execute(update(UserRole).where(UserRole.user_id == foreign_user).values(organization_id=foreign_org, location_id=None))
        foreign_public = db.scalar(select(User.public_id).where(User.id == foreign_user))
    session = _signed(client, ORG)
    with identity_database() as db:
        staff_before = db.scalar(select(func.count()).select_from(StaffMember))
    events = len(denials(identity_database))
    missing = uuid4()
    answers = [_public(_staff_with_account(client, session, refs, who)) for who in (missing, foreign_public)]
    assert answers[0] == answers[1]
    assert answers[0][0] == 404 and answers[0][1]["code"] == "RESOURCE_NOT_FOUND"
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in denials(identity_database)[events:]] == [
        ("User", missing, meta("staff.manage", SCOPE)), ("User", foreign_public, meta("staff.manage", SCOPE))]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(StaffMember)) == staff_before


def test_q09_an_account_of_the_own_organization_with_another_role_is_still_a_state(office, identity_database):
    refs, client = office
    own_user = create_user(identity_database, email="doctor.own.c091@example.com", roles=("DOCTOR",))
    with identity_database.begin() as db:      # create_user leaves the role without organization, as the office fixture shows
        organization_id = db.scalar(select(Location.organization_id).where(Location.public_id == refs["own_site"]))
        db.execute(update(UserRole).where(UserRole.user_id == own_user).values(organization_id=organization_id, location_id=None))
        own_public = db.scalar(select(User.public_id).where(User.id == own_user))
    session = _signed(client, ORG)
    events = len(denials(identity_database))
    answer = _staff_with_account(client, session, refs, own_public)
    assert answer.status_code == 409 and answer.json()["code"] == "INVALID_STATE_TRANSITION", answer.text
    assert denials(identity_database)[events:] == []
    assert organization_id is not None


# --------------------------------------------------------------------------------------------- Q09, appointments, check-in
@pytest.fixture
def desk(identity_database):
    fixture, appointments, relationships, booked = _booked(identity_database)
    foreign_org, _foreign_site = other_organization(identity_database, "C091B")
    with identity_database.begin() as db:
        sister = Location(organization_id=fixture.organization_id, code="C091-S2", name="Seconda sede", status="ACTIVE",
                          created_at=NOW, updated_at=NOW)
        db.add(sister); db.flush(); sister_id = sister.id
    encounters = EncounterService(FrozenClock(NOW), appointments.audit, appointments, relationships)
    callers = {
        "other_site": replace(fixture.principal, location_id=sister_id),
        "other_organization": replace(fixture.principal, organization_id=foreign_org, location_id=None),
        "patient_of_another": replace(fixture.principal, active_role_code="PATIENT", location_id=None),
    }
    auditors = {"site": replace(reader(identity_database, organization_id=fixture.organization_id), location_id=fixture.location_id),
                "sister": replace(reader(identity_database, organization_id=fixture.organization_id), location_id=sister_id),
                "org": reader(identity_database, organization_id=fixture.organization_id),
                "foreign": reader(identity_database, organization_id=foreign_org)}
    return dict(fixture=fixture, appointments=appointments, encounters=encounters, booked=booked, callers=callers, auditors=auditors)


def _commands(d):
    a, e, booked = d["appointments"], d["encounters"], d["booked"]
    common = dict(expected_version=booked.version, request_id=REQUEST)
    return {
        "read": (lambda db, who, target: a.read(db, who, target, request_id=REQUEST), "appointment.manage"),
        "cancel": (lambda db, who, target: a.cancel(db, who, appointment_public_id=target, reason_code="PATIENT_REQUEST", **common), "appointment.manage"),
        "reschedule": (lambda db, who, target: a.reschedule(db, who, appointment_public_id=target, starts_at=booked.starts_at + timedelta(days=1),
                                                          practitioner_public_id=None, slot_id=None, reason_code="PATIENT_REQUEST",
                                                          timezone_name="Europe/Rome", **common), "appointment.manage"),
        "no_show": (lambda db, who, target: a.mark_no_show(db, who, appointment_public_id=target, reason_code="ABSENT", **common), "appointment.check_in"),
        "administrative_closure": (lambda db, who, target: a.close_administratively(db, who, appointment_public_id=target, reason_code="CHIUSA", **common), "appointment.manage"),
        "check_in": (lambda db, who, target: e.check_in(db, who, appointment_public_id=target, **common), "appointment.check_in"),
        "check_in_rectification": (lambda db, who, target: e.rectify_check_in(db, who, appointment_public_id=target, patient_public_id=d["fixture"].patient_public_id,
                                                                           reason_code=sorted(RECTIFICATION_REASONS)[0], **common), "appointment.check_in"),
    }


STAFF_ONLY = {"no_show", "administrative_closure", "check_in", "check_in_rectification"}
CASES = [(command, caller) for command in ("read", "cancel", "reschedule", "no_show", "administrative_closure", "check_in", "check_in_rectification")
         for caller in ("other_site", "other_organization", "patient_of_another") if not (caller == "patient_of_another" and command in STAFF_ONLY)]


def _domain(factory, booked):
    with factory() as db:
        row = db.get(Appointment, booked.id)
        return (row.status, row.version, db.scalar(select(func.count()).select_from(AppointmentHistory)),
                db.scalar(select(func.count()).select_from(Encounter)),
                db.execute(select(AuditEvent.event_code, func.count()).where(AuditEvent.event_code != "ACCESS_DENIED")
                           .group_by(AuditEvent.event_code).order_by(AuditEvent.event_code)).all())


@pytest.mark.parametrize("command,caller", CASES)
def test_q09_an_appointment_outside_the_perimeter_is_the_audited_404(desk, identity_database, command, caller):
    run, staff_grant = _commands(desk)[command]
    who = desk["callers"][caller]
    grant = "appointment.create" if who.active_role_code == "PATIENT" else staff_grant
    before = _domain(identity_database, desk["booked"])
    answers = []
    for target in (desk["booked"].public_id, uuid4()):
        with identity_database() as db, pytest.raises(ResourceNotFoundError) as refused:
            run(db, who, target)
        answers.append(_answer(refused.value))
    assert answers == [(404, "RESOURCE_NOT_FOUND")] * 2
    rows = denials(identity_database)
    assert [(r.target_type, r.metadata_json, r.outcome, r.request_id) for r in rows] == [("Appointment", meta(grant, SCOPE), "DENIED", REQUEST)] * 2
    assert rows[0].target_public_id == desk["booked"].public_id
    assert _domain(identity_database, desk["booked"]) == before


def test_q09_the_refusal_is_read_by_the_auditors_of_the_appointment_not_of_the_caller(desk, identity_database):
    run, _grant = _commands(desk)["check_in"]
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        run(db, desk["callers"]["other_site"], desk["booked"].public_id)
    service = AuditQueryService(FrozenClock(NOW + timedelta(minutes=1)), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    seen = {}
    for name, who in desk["auditors"].items():
        with identity_database() as db:
            rows, total = service.search(db, who, event_code="ACCESS_DENIED", page_size=100)
        seen[name] = (total, [str(r["target_public_id"]) for r in rows])
    target = str(desk["booked"].public_id)
    assert seen["site"] == (1, [target]) and seen["org"] == (1, [target])
    assert seen["sister"] == (0, []) and seen["foreign"] == (0, [])


def test_q09_the_own_appointment_keeps_its_state_answers_without_a_denial(desk, identity_database):
    run, _grant = _commands(desk)["no_show"]
    with identity_database() as db, pytest.raises(InvalidStateError):      # before the start + 15 minutes: a state
        run(db, desk["fixture"].principal, desk["booked"].public_id)
    assert denials(identity_database) == []


def test_q09_review_f14_the_http_detail_outside_the_perimeter_is_the_audited_404_with_the_sent_request_id(identity_database, runtime_settings):
    """Review F14: the API level of the Q09 read (app/v2/appointments/api.py passes X-Request-ID to the service). A Reception of
    another site of the same organization reads a booked appointment and an unknown identifier: the same 404 body, and exactly one
    ACCESS_DENIED per request, each carrying the request id the client sent. The test runs through the real application and its
    runtime database role (TestClient on create_app), not through the service with the owner session."""
    from fastapi.testclient import TestClient
    from tests_v2.test_c031_check_in_rectification import World
    from tests_v2.test_f32_projections import application, login
    world = World(identity_database)
    with identity_database.begin() as db:
        sister = Location(organization_id=world.fixture.organization_id, code="C091-F14", name="Sede F14", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(sister); db.flush()
        reception = db.scalar(select(User.id).where(User.email == "reception.scheduling@example.com"))
        db.execute(update(UserRole).where(UserRole.user_id == reception, UserRole.is_current.is_(True)).values(location_id=sister.id))
    target, unknown = world.booked.public_id, uuid4()
    with TestClient(application(runtime_settings, world.clock)) as client:
        login(client, "reception.scheduling@example.com")
        answers = [client.get(f"/api/v2/appointments/{ident}", headers={"X-Request-ID": f"c091-f14-{n}"}) for n, ident in enumerate((target, unknown))]
    assert [a.status_code for a in answers] == [404, 404]
    assert answers[0].json()["code"] == answers[1].json()["code"] == "RESOURCE_NOT_FOUND"
    rows = [r for r in denials(identity_database) if (r.request_id or "").startswith("c091-f14-")]
    assert [(r.request_id, r.target_type, str(r.target_public_id), r.metadata_json) for r in rows] == [
        ("c091-f14-0", "Appointment", str(target), meta("appointment.manage", SCOPE)),
        ("c091-f14-1", "Appointment", str(unknown), meta("appointment.manage", SCOPE))]
