"""C07 DEC-C07-05 (option C): deactivation of an availability rule with a conflict preview, and RV03-05.

Contract under test (no migration, no new permission, permission organization.manage):
- GET /governance/availability-rules/{kind}/{id}/impact → {kind, public_id, status, version, conflicts} + ETag. ``conflicts``
  counts the future appointments holding occupancy (BOOKED, CHECKED_IN) that the rule covers today and that no other rule
  would cover once it is deactivated. The definition reuses the booking path's own slot computation (compute_slots), with
  the rule left out; closures, blocks and REMOVE exceptions only reopen time, so their count is always 0. Counts only.
- POST /governance/availability-rules/{kind}/{id}/deactivate, If-Match, {reason_code (closed list), expected_conflicts}:
  under the same exclusive scheduling locks the booking path takes in shared mode, the count is recomputed; a different
  count is 409 AVAILABILITY_RULE_CONFLICTS_CHANGED (the operator must look again). Template and exception → INACTIVE,
  closure → REVOKED, block → CANCELLED. Nothing is cancelled or moved automatically; history is the audit event.
- Site perimeter (DEC-C07-01): a site-bound principal deactivating an organization-wide closure or a practitioner block
  gets 403 with ACCESS_DENIED; a rule of another site is 404.
- RV03-05: a new template overlapping an ACTIVE template of the same practitioner, site and weekday (same service, or one
  of them for every service) is 409 AVAILABILITY_RULE_OVERLAP; existing rows are not touched.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from threading import Event

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.v2.appointments.models import Appointment
from app.v2.appointments.service import AppointmentService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    AvailabilityRuleConflictsChangedError,
    AvailabilityRuleOverlapError,
    InvalidStateError,
    PreconditionFailedError,
    ReasonNotAllowedError,
    ResourceNotFoundError,
    SlotAlreadyBookedError,
)
from app.v2.shared.scope_denial import SiteScopeDenied
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Location
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from app.v2.scheduling.service import SchedulingService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book, first_slot
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ZONE = "Europe/Rome"


def _services():
    clock = FrozenClock(NOW)
    audit = AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY)
    scheduling = SchedulingService(clock, audit)
    return scheduling, AppointmentService(clock, audit, scheduling)


def _manager(fixture, *, site=True):
    return replace(fixture.principal, active_role_code="HEALTH_MANAGER", permissions=frozenset({"organization.manage"}),
                   location_id=fixture.location_id if site else None)


def _template(factory, fixture):
    with factory() as db:
        return db.scalar(select(AvailabilityTemplate).where(AvailabilityTemplate.practitioner_id == fixture.practitioner_id))


def _impact(scheduling, factory, principal, kind, public_id):
    with factory() as db:
        return scheduling.rule_impact(db, principal, kind=kind, public_id=public_id, timezone_name=ZONE)


def _deactivate(scheduling, factory, principal, kind, row_public_id, version, expected, reason="SCHEDULE_CHANGED"):
    with factory() as db:
        return scheduling.deactivate_rule(db, principal, kind=kind, public_id=row_public_id, expected_version=version,
                                          expected_conflicts=expected, reason_code=reason, timezone_name=ZONE, request_id="c07-dec05")


def _add(factory, row):
    with factory.begin() as db:
        db.add(row)
        db.flush()
        return row.public_id


def _offered(scheduling, factory, fixture):
    with factory() as db:
        return scheduling.compute_slots(db, fixture.principal, service_public_id=fixture.service_public_id,
                                        location_public_id=fixture.location_public_id, date_from=fixture.local_day,
                                        date_to=fixture.local_day, practitioner_public_id=fixture.practitioner_public_id,
                                        timezone_name=ZONE, limit=10000)


# ------------------------------------------------------------------------------------------------- conflict preview


def test_template_covering_a_booking_alone_has_one_conflict_and_deactivation_cancels_nothing(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    booked = book(identity_database, fixture).appointment
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    impact = _impact(scheduling, identity_database, _manager(fixture), "template", template.public_id)
    assert (impact.status, impact.version, impact.conflicts) == ("ACTIVE", 1, 1)

    result = _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 1)
    assert (result.status, result.version, result.conflicts) == ("INACTIVE", 2, 1)
    with identity_database() as db:
        assert db.get(Appointment, booked.id).status == "BOOKED"                     # no automatic cancellation
        event = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "AVAILABILITY_TEMPLATE_DEACTIVATED"))
        assert event.target_public_id == template.public_id and event.outcome == "SUCCESS"
        assert event.metadata_json == {"reason_code": "SCHEDULE_CHANGED"}   # no free text, no count (DB allowlist, no migration)
    assert _offered(scheduling, identity_database, fixture) == []                    # the rule no longer generates slots


def test_a_booking_also_covered_by_another_rule_is_not_a_conflict(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    book(identity_database, fixture)
    template = _template(identity_database, fixture)
    _add(identity_database, AvailabilityTemplate(practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                                                 healthcare_service_id=None, weekday=fixture.local_day.weekday(),
                                                 local_start=time(7, 0), local_end=time(13, 0), valid_from=fixture.local_day,
                                                 valid_until=date(2027, 12, 31), status="ACTIVE", created_at=NOW, updated_at=NOW))
    scheduling, _ = _services()
    assert _impact(scheduling, identity_database, _manager(fixture), "template", template.public_id).conflicts == 0


def test_a_rule_without_bookings_or_with_cancelled_ones_has_no_conflict(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    booked = book(identity_database, fixture).appointment
    with identity_database.begin() as db:
        db.get(Appointment, booked.id).status = "CANCELLED"
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    assert _impact(scheduling, identity_database, _manager(fixture), "template", template.public_id).conflicts == 0


def test_an_add_exception_covering_a_booking_counts_and_a_remove_exception_never_does(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    with identity_database.begin() as db:
        db.execute(text("UPDATE availability_templates SET status='INACTIVE' WHERE practitioner_id=:p"), {"p": fixture.practitioner_id})
    added = _add(identity_database, AvailabilityException(practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                 healthcare_service_id=None, local_date=fixture.local_day, local_start=time(14, 0), local_end=time(16, 0),
                 kind="ADD", reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    book(identity_database, fixture)
    removed = _add(identity_database, AvailabilityException(practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                   healthcare_service_id=None, local_date=fixture.local_day, local_start=time(17, 0), local_end=time(18, 0),
                   kind="REMOVE", reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    scheduling, _ = _services()
    assert _impact(scheduling, identity_database, _manager(fixture), "exception", added).conflicts == 1
    assert _impact(scheduling, identity_database, _manager(fixture), "exception", removed).conflicts == 0
    result = _deactivate(scheduling, identity_database, _manager(fixture), "exception", removed, 1, 0)
    assert result.status == "INACTIVE"


def test_closures_and_blocks_only_reopen_time_and_a_cancelled_block_frees_its_occupancy(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    before = len(_offered(scheduling, identity_database, fixture))
    starts = datetime.combine(fixture.local_day, time(8, 0), tzinfo=UTC) - timedelta(hours=2)   # 08:00 Europe/Rome (CEST)
    block = _add(identity_database, ScheduleBlock(organization_id=fixture.organization_id, practitioner_id=None, room_id=fixture.room_id,
                 starts_at=starts, ends_at=starts + timedelta(hours=4), reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    block2 = _add(identity_database, ScheduleBlock(organization_id=fixture.organization_id, practitioner_id=None, room_id=fixture.second_room_id,
                  starts_at=starts, ends_at=starts + timedelta(hours=4), reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    closure = _add(identity_database, ClosureDay(organization_id=fixture.organization_id, location_id=fixture.location_id, room_id=None,
                   closed_date=fixture.local_day + timedelta(days=7), reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    assert _offered(scheduling, identity_database, fixture) == []                    # both rooms blocked
    manager = _manager(fixture)
    assert _impact(scheduling, identity_database, manager, "block", block).conflicts == 0
    assert _impact(scheduling, identity_database, manager, "closure", closure).conflicts == 0
    assert _deactivate(scheduling, identity_database, manager, "block", block, 1, 0).status == "CANCELLED"
    assert _deactivate(scheduling, identity_database, manager, "block", block2, 1, 0).status == "CANCELLED"
    assert _deactivate(scheduling, identity_database, manager, "closure", closure, 1, 0).status == "REVOKED"
    assert len(_offered(scheduling, identity_database, fixture)) == before          # occupancy released by the trigger
    with identity_database() as db:
        codes = set(db.scalars(select(AuditEvent.event_code).where(AuditEvent.target_public_id.in_([block, closure]))))
        assert codes == {"SCHEDULE_BLOCK_CANCELLED", "CLOSURE_DAY_REVOKED"}


# ------------------------------------------------------------------------------------------- confirmation re-check


def test_a_count_that_changed_since_the_preview_is_refused_and_nothing_changes(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    assert _impact(scheduling, identity_database, _manager(fixture), "template", template.public_id).conflicts == 0
    book(identity_database, fixture)                                                  # a booking arrives after the preview
    with pytest.raises(AvailabilityRuleConflictsChangedError):
        _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0)
    with identity_database() as db:
        assert db.get(AvailabilityTemplate, template.id).status == "ACTIVE"
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "AVAILABILITY_TEMPLATE_DEACTIVATED")) == 0


def test_stale_version_inactive_rule_and_reason_outside_the_closed_list_are_refused(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    with pytest.raises(PreconditionFailedError):
        _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 7, 0)
    with pytest.raises(ReasonNotAllowedError):
        _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0, reason="free text")
    _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0)
    with pytest.raises(InvalidStateError):
        _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 2, 0)


# ----------------------------------------------------------------------------------------------------- perimeter


def test_site_bound_manager_cannot_deactivate_organization_wide_rules_and_does_not_see_other_sites(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    with identity_database.begin() as db:
        other = Location(organization_id=fixture.organization_id, code="OTHER", name="Altra", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        other_id = other.id
    org_closure = _add(identity_database, ClosureDay(organization_id=fixture.organization_id, location_id=None, room_id=None,
                       closed_date=date(2026, 12, 25), reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    practitioner_block = _add(identity_database, ScheduleBlock(organization_id=fixture.organization_id, practitioner_id=fixture.practitioner_id,
                              room_id=None, starts_at=NOW + timedelta(days=10), ends_at=NOW + timedelta(days=10, hours=1),
                              reason="QA", status="ACTIVE", created_at=NOW, updated_at=NOW))
    other_template = _add(identity_database, AvailabilityTemplate(practitioner_id=fixture.practitioner_id, location_id=other_id,
                          healthcare_service_id=None, weekday=2, local_start=time(9, 0), local_end=time(10, 0),
                          valid_from=fixture.local_day, valid_until=date(2027, 1, 31), status="ACTIVE", created_at=NOW, updated_at=NOW))
    site = _manager(fixture)
    for kind, public_id in (("closure", org_closure), ("block", practitioner_block)):
        with pytest.raises(SiteScopeDenied):
            _deactivate(scheduling, identity_database, site, kind, public_id, 1, 0)
    with pytest.raises(ResourceNotFoundError):
        _impact(scheduling, identity_database, site, "template", other_template)
    with identity_database() as db:
        denied = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED",
                                                     AuditEvent.target_public_id.in_([org_closure, practitioner_block]))).all()
        assert len(denied) == 2 and all(e.metadata_json == {"permission_code": "organization.manage", "reason_code": "OUT_OF_SCOPE"} for e in denied)
        assert db.scalar(select(ClosureDay.status).where(ClosureDay.public_id == org_closure)) == "ACTIVE"
    organization_wide = _manager(fixture, site=False)
    assert _deactivate(scheduling, identity_database, organization_wide, "closure", org_closure, 1, 0).status == "REVOKED"
    assert _deactivate(scheduling, identity_database, organization_wide, "template", other_template, 1, 0).status == "INACTIVE"


# ---------------------------------------------------------------------------------------------- booking coordination


def _pause_after_audit(scheduling_or_appointments, monkeypatch, event_code):
    reached, go, pid = Event(), Event(), {}
    original = scheduling_or_appointments.audit.append

    def append_then_pause(db, **kwargs):
        result = original(db, **kwargs)
        if kwargs.get("event_code") == event_code and not reached.is_set():
            pid["holder"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15)
        return result

    monkeypatch.setattr(scheduling_or_appointments.audit, "append", append_then_pause)
    return reached, go, pid


def test_a_booking_racing_a_deactivation_waits_and_then_finds_no_slot(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    slot = first_slot(identity_database, fixture)
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    reached, go, pid = _pause_after_audit(scheduling, monkeypatch, "AVAILABILITY_TEMPLATE_DEACTIVATED")

    def deactivate():
        return _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0)

    def booking():
        _, other = _services()
        with identity_database() as db:
            return other.create(db, fixture.principal, patient_public_id=fixture.patient_public_id,
                                service_public_id=fixture.service_public_id, location_public_id=fixture.location_public_id,
                                starts_at=slot.starts_at, practitioner_public_id=fixture.practitioner_public_id, slot_id=slot.slot_id,
                                idempotency_key="c07-dec05-race", request_fingerprint=sha256(b"c07-dec05-race").digest(),
                                timezone_name=ZONE, request_id="c07-dec05-race")

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(deactivate)
        assert reached.wait(10)
        waiting = pool.submit(booking)
        try:
            assert _wait_for_lock_wait(identity_database, pid["holder"]), "the booking did not wait for the deactivation"
        finally:
            go.set()
        assert holder.result(timeout=15).status == "INACTIVE"
        assert isinstance(waiting.exception(timeout=15), SlotAlreadyBookedError)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 0


def test_two_deactivations_of_the_same_rule_leave_one_effect(identity_database, monkeypatch):
    """C08 RV3-6: the second one re-reads the rule after its wait instead of trusting the copy loaded before it."""
    fixture = build_scheduling_fixture(identity_database)
    first, _ = _services()
    second, _ = _services()
    template = _template(identity_database, fixture)
    reached, go, pid = _pause_after_audit(first, monkeypatch, "AVAILABILITY_TEMPLATE_DEACTIVATED")
    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(lambda: _deactivate(first, identity_database, _manager(fixture), "template", template.public_id, 1, 0))
        assert reached.wait(10)
        waiting = pool.submit(lambda: _deactivate(second, identity_database, _manager(fixture), "template", template.public_id, 1, 0))
        try:
            assert _wait_for_lock_wait(identity_database, pid["holder"])
        finally:
            go.set()
        assert holder.result(timeout=15).version == 2
        assert isinstance(waiting.exception(timeout=15), PreconditionFailedError)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "AVAILABILITY_TEMPLATE_DEACTIVATED")) == 1


def test_a_deactivation_racing_a_booking_waits_and_then_sees_the_new_conflict(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, appointments = _services()
    template = _template(identity_database, fixture)
    reached, go, pid = _pause_after_audit(appointments, monkeypatch, "APPOINTMENT_CREATED")

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(lambda: book(identity_database, fixture, service=appointments))
        assert reached.wait(10)
        waiting = pool.submit(lambda: _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0))
        try:
            assert _wait_for_lock_wait(identity_database, pid["holder"]), "the deactivation did not wait for the booking"
        finally:
            go.set()
        assert holder.result(timeout=15).appointment.status == "BOOKED"
        assert isinstance(waiting.exception(timeout=15), AvailabilityRuleConflictsChangedError)   # re-checked at confirmation
    with identity_database() as db:
        assert db.get(AvailabilityTemplate, template.id).status == "ACTIVE"


# ------------------------------------------------------------------------------------------------------- RV03-05


def _create_template(scheduling, factory, fixture, start, end, *, weekday=None, service=True, valid_from=None, valid_until=None):
    with factory() as db:
        return scheduling.create_template(db, _manager(fixture), practitioner_public_id=fixture.practitioner_public_id,
                                          location_public_id=fixture.location_public_id,
                                          service_public_id=fixture.service_public_id if service else None,
                                          weekday=fixture.local_day.weekday() if weekday is None else weekday,
                                          local_start=start, local_end=end, valid_from=valid_from or fixture.local_day,
                                          valid_until=valid_until or date(2027, 12, 31), request_id="c07-rv0305")


def test_a_new_template_overlapping_an_active_one_is_refused_adjacent_and_disjoint_ones_are_accepted(identity_database):
    fixture = build_scheduling_fixture(identity_database)           # existing ACTIVE template: 08:00-12:00, same service
    scheduling, _ = _services()
    for start, end, service in ((time(10, 0), time(13, 0), True), (time(7, 0), time(9, 0), False), (time(9, 0), time(10, 0), True)):
        with pytest.raises(AvailabilityRuleOverlapError):
            _create_template(scheduling, identity_database, fixture, start, end, service=service)
    assert _create_template(scheduling, identity_database, fixture, time(12, 0), time(14, 0)).status == "ACTIVE"   # adjacent
    assert _create_template(scheduling, identity_database, fixture, time(9, 0), time(11, 0),
                            weekday=(fixture.local_day.weekday() + 1) % 7).status == "ACTIVE"                       # other weekday
    assert _create_template(scheduling, identity_database, fixture, time(9, 0), time(11, 0), valid_from=date(2028, 1, 1),
                            valid_until=date(2028, 6, 30)).status == "ACTIVE"                                       # disjoint period


def test_an_inactive_template_does_not_block_a_new_one(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    template = _template(identity_database, fixture)
    _deactivate(scheduling, identity_database, _manager(fixture), "template", template.public_id, 1, 0)
    assert _create_template(scheduling, identity_database, fixture, time(9, 0), time(11, 0)).status == "ACTIVE"


# ------------------------------------------------------------------------------------------------------------ HTTP


SITE_HM = "c07-dec05-site@example.com"
RECEPTION = "c07-dec05-reception@example.com"


@pytest.fixture
def http_fixture(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    for email, role in ((SITE_HM, "HEALTH_MANAGER"), (RECEPTION, "RECEPTION")):
        user_id = create_user(identity_database, email=email, roles=(role,))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id, assignment.location_id = fixture.organization_id, fixture.location_id
    return fixture


def test_http_preview_then_confirm_with_if_match_counts_only(http_fixture, identity_database, runtime_settings):
    book(identity_database, http_fixture)
    template = _template(identity_database, http_fixture)
    base = f"/api/v2/governance/availability-rules/template/{template.public_id}"
    with TestClient(identity_app(runtime_settings)) as client:
        signed = login(client, RECEPTION)
        assert client.get(base + "/impact", headers=ORIGIN).status_code == 403
        signed = login(client, SITE_HM)
        headers = {**ORIGIN, "X-CSRF-Token": signed.json()["data"]["csrf_token"]}
        preview = client.get(base + "/impact", headers=ORIGIN)
        assert preview.status_code == 200, preview.text
        body = preview.json()["data"]
        assert body == {"kind": "template", "public_id": str(template.public_id), "status": "ACTIVE", "version": 1, "conflicts": 1}
        etag = preview.headers["ETag"]
        assert client.post(base + "/deactivate", headers=headers, json={"reason_code": "SCHEDULE_CHANGED", "expected_conflicts": 1}).status_code == 428
        bad = client.post(base + "/deactivate", headers={**headers, "If-Match": etag}, json={"reason_code": "note libere", "expected_conflicts": 1})
        assert bad.status_code == 422 and bad.json()["code"] == "VALIDATION_ERROR"
        changed = client.post(base + "/deactivate", headers={**headers, "If-Match": etag}, json={"reason_code": "SCHEDULE_CHANGED", "expected_conflicts": 0})
        assert changed.status_code == 409 and changed.json()["code"] == "AVAILABILITY_RULE_CONFLICTS_CHANGED"
        done = client.post(base + "/deactivate", headers={**headers, "If-Match": etag}, json={"reason_code": "SCHEDULE_CHANGED", "expected_conflicts": 1})
        assert done.status_code == 200, done.text
        assert done.json()["data"] == {"kind": "template", "public_id": str(template.public_id), "status": "INACTIVE", "version": 2, "conflicts": 1}
        assert done.headers["ETag"] != etag
