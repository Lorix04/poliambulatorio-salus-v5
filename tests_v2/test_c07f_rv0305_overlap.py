"""C07 final closure, RV03-05 (semantics approved 2026-12-14, scheduling/service.py create_template): verification only,
no rewrite of the check. A new ACTIVE template is refused (409 AVAILABILITY_RULE_OVERLAP) when an ACTIVE template of the
same practitioner, site and weekday overlaps it both in time of day (half-open local times) and in validity (inclusive
civil dates), for the same service or when either of them is valid for every service. Everything else stays legitimate:
two different specific services, adjacent times or periods, another site, exceptions ADD/REMOVE, closures and blocks.
Legitimate overlapping availability never means compatible bookings: the practitioner occupancy (GiST exclusion) still
prevents a double booking. Legacy overlapping rows are not modified; slots stay unique.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from threading import Barrier
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select

from app.v2.identity.errors import AvailabilityRuleOverlapError, IdentityError
from app.v2.organization.models import (HealthcareService, Location, PractitionerRole, PractitionerService, Room)
from app.v2.scheduling.models import AvailabilityTemplate
from tests_v2.identity_support import NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c07_availability_rule_deactivation import _create_template, _deactivate, _manager, _services, _template

ZONE = "Europe/Rome"


def _second_service(factory, fixture, code="VISIT2"):
    with factory.begin() as db:
        first = db.scalar(select(HealthcareService).where(HealthcareService.public_id == fixture.service_public_id))
        second = HealthcareService(organization_id=fixture.organization_id, specialty_id=first.specialty_id, code=code,
                                   name="Second visit", duration_minutes=30, buffer_before_minutes=0, buffer_after_minutes=0,
                                   required_room_type="GENERAL", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(second); db.flush()
        db.add(PractitionerService(practitioner_id=fixture.practitioner_id, healthcare_service_id=second.id,
                                   location_id=fixture.location_id, status="ACTIVE", created_at=NOW, updated_at=NOW))
        return second.public_id


def _other_site(factory, fixture):
    with factory.begin() as db:
        site = Location(organization_id=fixture.organization_id, code="RV0305-B", name="Sede B", status="ACTIVE",
                        created_at=NOW, updated_at=NOW)
        db.add(site); db.flush()
        service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == fixture.service_public_id))
        db.add_all([Room(location_id=site.id, code="B-1", name="Ambulatorio B", room_type="GENERAL", capacity=1, status="ACTIVE",
                         created_at=NOW, updated_at=NOW),
                    PractitionerRole(practitioner_id=fixture.practitioner_id, code="SPECIALIST", specialty_id=service.specialty_id,
                                     location_id=site.id, status="ACTIVE", created_at=NOW, updated_at=NOW),
                    PractitionerService(practitioner_id=fixture.practitioner_id, healthcare_service_id=service.id, location_id=site.id,
                                        status="ACTIVE", created_at=NOW, updated_at=NOW)])
        return site.id, site.public_id


def _slots(scheduling, factory, fixture, service_public_id=None, location_public_id=None):
    principal = fixture.principal if location_public_id is None else replace(fixture.principal, location_id=None)  # org-wide reader
    with factory() as db:
        return scheduling.compute_slots(db, principal, service_public_id=service_public_id or fixture.service_public_id,
                                        location_public_id=location_public_id or fixture.location_public_id,
                                        date_from=fixture.local_day, date_to=fixture.local_day,
                                        practitioner_public_id=fixture.practitioner_public_id, timezone_name=ZONE, limit=100)


def _book(appointments, factory, fixture, slot, key, service_public_id=None, location_public_id=None):
    with factory() as db:
        return appointments.create(db, fixture.principal, patient_public_id=fixture.patient_public_id,
                                   service_public_id=service_public_id or fixture.service_public_id,
                                   location_public_id=location_public_id or fixture.location_public_id, starts_at=slot.starts_at,
                                   practitioner_public_id=fixture.practitioner_public_id, slot_id=slot.slot_id, idempotency_key=key,
                                   request_fingerprint=sha256(key.encode()).digest(), timezone_name=ZONE, request_id=None)


def _local(slot):
    return slot.starts_at.astimezone(ZoneInfo(ZONE)).time()


def test_two_different_specific_services_may_overlap_but_the_practitioner_is_never_double_booked(identity_database):
    fixture = build_scheduling_fixture(identity_database)          # ACTIVE 08:00-12:00 for service VISIT
    scheduling, appointments = _services()
    second = _second_service(identity_database, fixture)
    with identity_database() as db:
        row = scheduling.create_template(db, _manager(fixture), practitioner_public_id=fixture.practitioner_public_id,
                                         location_public_id=fixture.location_public_id, service_public_id=second,
                                         weekday=fixture.local_day.weekday(), local_start=time(9, 0), local_end=time(11, 0),
                                         valid_from=fixture.local_day, valid_until=date(2027, 12, 31), request_id="rv0305-two")
    assert row.status == "ACTIVE"                                   # different specific services: legitimate overlap
    first_slots, second_slots = _slots(scheduling, identity_database, fixture), _slots(scheduling, identity_database, fixture, second)
    shared = next(s for s in second_slots if any(f.starts_at == s.starts_at for f in first_slots))
    booked = _book(appointments, identity_database, fixture, next(f for f in first_slots if f.starts_at == shared.starts_at), "rv0305-a")
    assert booked.appointment.status == "BOOKED"
    after = _slots(scheduling, identity_database, fixture, second)
    assert all(not (s.starts_at < booked.appointment.ends_at and booked.appointment.starts_at < s.ends_at) for s in after)
    with pytest.raises(IdentityError):                              # a direct attempt on the stale slot is refused too
        _book(appointments, identity_database, fixture, shared, "rv0305-b", service_public_id=second)


def test_a_specific_template_overlapping_a_general_one_is_refused(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    _deactivate(scheduling, identity_database, _manager(fixture), "template", _template(identity_database, fixture).public_id, 1, 0)
    assert _create_template(scheduling, identity_database, fixture, time(8, 0), time(12, 0), service=False).status == "ACTIVE"
    with pytest.raises(AvailabilityRuleOverlapError):
        _create_template(scheduling, identity_database, fixture, time(10, 0), time(11, 0), service=True)


def test_adjacent_validity_periods_are_accepted_a_shared_day_is_an_overlap(identity_database):
    fixture = build_scheduling_fixture(identity_database)          # existing validity: local_day .. 2027-12-31
    scheduling, _ = _services()
    with pytest.raises(AvailabilityRuleOverlapError):
        _create_template(scheduling, identity_database, fixture, time(9, 0), time(10, 0), valid_from=date(2027, 12, 31),
                         valid_until=date(2028, 3, 1))
    assert _create_template(scheduling, identity_database, fixture, time(9, 0), time(10, 0), valid_from=date(2028, 1, 1),
                            valid_until=date(2028, 3, 1)).status == "ACTIVE"
    assert _create_template(scheduling, identity_database, fixture, time(12, 0), time(13, 0)).status == "ACTIVE"   # adjacent time


def test_the_same_practitioner_at_another_site_is_allowed_and_cannot_be_booked_twice_at_once(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, appointments = _services()
    _site_id, site_public_id = _other_site(identity_database, fixture)
    with identity_database() as db:
        other = scheduling.create_template(db, _manager(fixture, site=False), practitioner_public_id=fixture.practitioner_public_id,
                                           location_public_id=site_public_id, service_public_id=fixture.service_public_id,
                                           weekday=fixture.local_day.weekday(), local_start=time(8, 0), local_end=time(12, 0),
                                           valid_from=fixture.local_day, valid_until=date(2027, 12, 31), request_id="rv0305-site")
    assert other.status == "ACTIVE"
    here = _slots(scheduling, identity_database, fixture)
    there = _slots(scheduling, identity_database, fixture, location_public_id=site_public_id)
    assert here and there
    booked = _book(appointments, identity_database, fixture, here[0], "rv0305-site-a").appointment
    there_after = _slots(scheduling, identity_database, fixture, location_public_id=site_public_id)
    assert all(not (s.starts_at < booked.ends_at and booked.starts_at < s.ends_at) for s in there_after)


def test_legacy_overlapping_templates_are_untouched_and_slots_stay_unique(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, appointments = _services()
    with identity_database.begin() as db:                          # a legacy duplicate written before RV03-05
        db.add(AvailabilityTemplate(practitioner_id=fixture.practitioner_id, location_id=fixture.location_id,
                                    healthcare_service_id=None, weekday=fixture.local_day.weekday(), local_start=time(9, 0),
                                    local_end=time(11, 0), valid_from=fixture.local_day, valid_until=date(2027, 12, 31),
                                    status="ACTIVE", created_at=NOW, updated_at=NOW))
    with identity_database() as db:
        before = db.execute(select(AvailabilityTemplate.id, AvailabilityTemplate.status, AvailabilityTemplate.version)
                            .order_by(AvailabilityTemplate.id)).all()
    slots = _slots(scheduling, identity_database, fixture)
    starts = [(s.starts_at, s.room_public_id if hasattr(s, "room_public_id") else None) for s in slots]
    assert len({s.slot_id for s in slots}) == len(slots)            # no duplicated slot from the two rules
    assert len(set(starts)) == len(starts)
    booked = _book(appointments, identity_database, fixture, slots[0], "rv0305-legacy").appointment
    with pytest.raises(IdentityError):
        _book(appointments, identity_database, fixture, slots[0], "rv0305-legacy-2")
    with pytest.raises(AvailabilityRuleOverlapError):              # a NEW overlapping rule is still refused
        _create_template(scheduling, identity_database, fixture, time(10, 0), time(10, 30))
    with identity_database() as db:
        after = db.execute(select(AvailabilityTemplate.id, AvailabilityTemplate.status, AvailabilityTemplate.version)
                           .order_by(AvailabilityTemplate.id)).all()
    assert after == before and booked.status == "BOOKED"


def test_exceptions_closures_and_blocks_are_not_subject_to_the_template_overlap_rule(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    manager = _manager(fixture)
    with identity_database() as db:
        add = scheduling.create_exception(db, manager, practitioner_public_id=fixture.practitioner_public_id,
                                          location_public_id=fixture.location_public_id, service_public_id=fixture.service_public_id,
                                          local_date=fixture.local_day, local_start=time(9, 0), local_end=time(13, 0), kind="ADD",
                                          reason="QA_RV0305", request_id=None)
    with identity_database() as db:
        remove = scheduling.create_exception(db, manager, practitioner_public_id=fixture.practitioner_public_id,
                                             location_public_id=fixture.location_public_id, service_public_id=None,
                                             local_date=fixture.local_day, local_start=time(10, 0), local_end=time(11, 0), kind="REMOVE",
                                             reason="QA_RV0305", request_id=None)
    assert add.status == remove.status == "ACTIVE"
    slots = _slots(scheduling, identity_database, fixture)
    assert slots and all(not (time(10, 0) <= _local(s) < time(11, 0)) for s in slots)   # REMOVE takes precedence
    assert len({s.slot_id for s in slots}) == len(slots)
    start = datetime.combine(fixture.local_day, time(11, 0), ZoneInfo(ZONE))
    with identity_database() as db:
        # a practitioner block is organization-level (C07 DEC-C07-01): the organization-wide manager creates it
        block = scheduling.create_block(db, _manager(fixture, site=False), practitioner_public_id=fixture.practitioner_public_id, room_public_id=None,
                                        starts_at=start, ends_at=start + timedelta(minutes=30), reason="QA_RV0305",
                                        timezone_name=ZONE, request_id=None)
    with identity_database() as db:
        closure = scheduling.create_closure(db, manager, location_public_id=fixture.location_public_id, room_public_id=None,
                                            closed_date=fixture.local_day + timedelta(days=7), reason="QA_RV0305", request_id=None)
    assert block.status == "ACTIVE" and closure.status == "ACTIVE"


def test_two_concurrent_overlapping_creations_have_exactly_one_winner(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    scheduling, _ = _services()
    _deactivate(scheduling, identity_database, _manager(fixture), "template", _template(identity_database, fixture).public_id, 1, 0)
    barrier = Barrier(2)

    def create():
        barrier.wait()
        return _create_template(scheduling, identity_database, fixture, time(9, 0), time(11, 0))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create) for _ in range(2)]
        outcomes = [f.exception(timeout=20) or f.result() for f in futures]
    errors = [o for o in outcomes if isinstance(o, Exception)]
    assert len(errors) == 1 and isinstance(errors[0], AvailabilityRuleOverlapError), outcomes
    with identity_database() as db:
        active = db.scalars(select(AvailabilityTemplate).where(AvailabilityTemplate.practitioner_id == fixture.practitioner_id,
                                                                AvailabilityTemplate.status == "ACTIVE")).all()
    assert len(active) == 1
