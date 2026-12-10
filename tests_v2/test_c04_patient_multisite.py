"""C04 D3 (C031-BL-E6-N2): a PATIENT is a person of the organization, never a site worker.

A Patient whose UserRole row carries a site (as the demo generator used to create it) must still list, read, book,
reschedule and cancel own visits on every ACTIVE site of the same organization. Staff site scope stays unchanged, rooms
are never widened, other patients and other organizations stay invisible. Synthetic data, guarded test database.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, time, timedelta
from hashlib import sha256
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.authorization.service import AuthorizationService, Principal
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import User, UserRole
from app.v2.organization.models import (
    Location,
    Organization,
    Patient,
    PractitionerRole,
    PractitionerService,
    Room,
)
from app.v2.organization.service import OrganizationService
from app.v2.patients.models import PatientAccountLink
from app.v2.scheduling.models import AvailabilityTemplate
from app.v2.shared.clock import FrozenClock
from app.v2.identity.errors import BookingWindowClosedError, ForbiddenError, ResourceNotFoundError
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import SchedulingFixture, build_scheduling_fixture
from tests_v2.test_appointments import services

PATIENT_EMAIL = "c04.patient.sitebound@example.com"


@dataclass
class World:
    factory: object
    fixture: SchedulingFixture
    site_b_id: int
    site_b_public_id: object
    room_b_id: int
    patient_user_id: int
    patient: Principal


def _patient_principal(factory, user_id: int) -> Principal:
    """Resolve the Principal exactly as the runtime does, from the stored UserRole row."""
    with factory() as db:
        role = db.scalar(select(UserRole).where(UserRole.user_id == user_id, UserRole.is_current.is_(True)))
        user = db.get(User, user_id)
        authenticated = SimpleNamespace(
            user=SimpleNamespace(id=user.id, public_id=user.public_id),
            session=SimpleNamespace(id=None, active_user_role_id=role.id),
            role=SimpleNamespace(code="PATIENT"),
        )
        audit = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
        return AuthorizationService(audit, FrozenClock(NOW)).principal(db, authenticated)


def _patient(factory, fixture, *, email, patient_id, location_id):
    user_id = create_user(factory, email=email, roles=("PATIENT",))
    with factory.begin() as db:
        role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        role.organization_id = fixture.organization_id
        role.location_id = location_id
        db.add(PatientAccountLink(patient_id=patient_id, user_id=user_id, status="ACTIVE", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW))
    return user_id, _patient_principal(factory, user_id)


@pytest.fixture
def world(identity_database) -> World:
    factory = identity_database
    fixture = build_scheduling_fixture(factory)
    with factory.begin() as db:
        site_b = Location(organization_id=fixture.organization_id, code="MI", name="Milano", status="ACTIVE",
                          created_at=NOW, updated_at=NOW)
        db.add(site_b)
        db.flush()
        room_b = Room(location_id=site_b.id, code="B1", name="Room B1", room_type="GENERAL", capacity=1, status="ACTIVE",
                      created_at=NOW, updated_at=NOW)
        db.add(room_b)
        db.add_all([
            PractitionerRole(practitioner_id=fixture.practitioner_id, code="SPECIALIST", location_id=site_b.id,
                             status="ACTIVE", created_at=NOW, updated_at=NOW),
            PractitionerService(practitioner_id=fixture.practitioner_id, healthcare_service_id=fixture.service_id,
                                location_id=site_b.id, status="ACTIVE", created_at=NOW, updated_at=NOW),
            AvailabilityTemplate(practitioner_id=fixture.practitioner_id, location_id=site_b.id,
                                 healthcare_service_id=fixture.service_id, weekday=fixture.local_day.weekday(),
                                 local_start=time(14, 0), local_end=time(17, 0), valid_from=fixture.local_day, valid_until=date(2027, 12, 31),
                                 status="ACTIVE", created_at=NOW, updated_at=NOW),
        ])
        db.flush()
        site_b_id, site_b_public_id, room_b_id = site_b.id, site_b.public_id, room_b.id
    # the QA defect: the PATIENT UserRole row is bound to site A
    user_id, patient = _patient(factory, fixture, email=PATIENT_EMAIL, patient_id=fixture.patient_id,
                                location_id=fixture.location_id)
    return World(factory, fixture, site_b_id, site_b_public_id, room_b_id, user_id, patient)


def _slots(world, principal, location_public_id):
    scheduling, _appointments = services()
    with world.factory() as db:
        return scheduling.compute_slots(db, principal, service_public_id=world.fixture.service_public_id,
                                        location_public_id=location_public_id, date_from=world.fixture.local_day,
                                        date_to=world.fixture.local_day,
                                        practitioner_public_id=world.fixture.practitioner_public_id,
                                        timezone_name="Europe/Rome")


def _book(world, principal, location_public_id, key, *, index=0, patient_public_id=None):
    slot = _slots(world, principal, location_public_id)[index]
    with world.factory() as db:
        return services()[1].create(
            db, principal, patient_public_id=patient_public_id, service_public_id=world.fixture.service_public_id,
            location_public_id=location_public_id, starts_at=slot.starts_at,
            practitioner_public_id=world.fixture.practitioner_public_id, slot_id=slot.slot_id, idempotency_key=key,
            request_fingerprint=sha256(key.encode()).digest(), timezone_name="Europe/Rome", request_id="c04-d3",
        ).appointment


def _listed(world, principal):
    with world.factory() as db:
        rows, total = services()[1].list(db, principal, page=1, page_size=100)
        return {row.public_id for row in rows}, total


# ------------------------------------------------------------------------------------------ the defect itself

def test_site_bound_patient_role_is_resolved_with_its_stored_site(world) -> None:
    """Guards the reproducer: without the stored site the other tests would pass for the wrong reason.
    C04.1 F70: the site stays on the stored UserRole row; the runtime principal no longer carries it."""
    assert world.patient.active_role_code == "PATIENT"
    with world.factory() as db:
        stored = db.scalar(select(UserRole.location_id).where(UserRole.user_id == world.patient_user_id))
    assert stored == world.fixture.location_id


def test_patient_sees_and_books_availability_on_every_site_of_the_organization(world) -> None:
    assert _slots(world, world.patient, world.fixture.location_public_id)
    on_b = _slots(world, world.patient, world.site_b_public_id)
    assert on_b and {slot.room_public_id for slot in on_b} <= {
        row for row in [_room_public_id(world, world.room_b_id)]}
    appointment = _book(world, world.patient, world.site_b_public_id, "c04-own-b")
    assert appointment.status == "BOOKED" and appointment.location_id == world.site_b_id


def _room_public_id(world, room_id):
    with world.factory() as db:
        return db.get(Room, room_id).public_id


def test_a_patient_principal_carrying_a_site_still_reaches_every_site_of_the_organization(world) -> None:
    """C04.2 review L06 item 10: since C04.1 F70 the runtime principal carries no site, so the other tests no longer reach
    the second layer (`Principal.site_scope`). A principal that does carry the stored site must behave the same."""
    site_bound = replace(world.patient, location_id=world.fixture.location_id)
    assert site_bound.site_scope is None
    assert _slots(world, site_bound, world.site_b_public_id)
    appointment = _book(world, site_bound, world.site_b_public_id, "c042-site-bound-b")
    assert appointment.status == "BOOKED" and appointment.location_id == world.site_b_id
    ids, total = _listed(world, site_bound)
    assert ids == {appointment.public_id} and total == 1
    with world.factory() as db:
        assert services()[1].read(db, site_bound, appointment.public_id).location_id == world.site_b_id


def test_patient_lists_reads_reschedules_and_cancels_own_visit_on_another_site(world) -> None:
    appointment = _book(world, world.patient, world.site_b_public_id, "c04-own-b")
    ids, total = _listed(world, world.patient)
    assert ids == {appointment.public_id} and total == 1
    _scheduling, appointments = services()
    with world.factory() as db:
        assert appointments.read(db, world.patient, appointment.public_id).location_id == world.site_b_id
    target = _slots(world, world.patient, world.site_b_public_id)[1]
    with world.factory() as db:
        moved = appointments.reschedule(
            db, world.patient, appointment_public_id=appointment.public_id, expected_version=appointment.version,
            starts_at=target.starts_at, practitioner_public_id=world.fixture.practitioner_public_id,
            slot_id=target.slot_id, reason_code="PATIENT_REQUEST", timezone_name="Europe/Rome", request_id=None)
    assert moved.location_id == world.site_b_id and moved.starts_at == target.starts_at
    with world.factory() as db:
        cancelled = appointments.cancel(db, world.patient, appointment_public_id=appointment.public_id,
                                        expected_version=moved.version, reason_code="PATIENT_REQUEST", request_id=None)
    assert cancelled.status == "CANCELLED"


def test_patient_change_window_still_applies_on_another_site(world) -> None:
    appointment = _book(world, world.patient, world.site_b_public_id, "c04-window-b")
    late = services(FrozenClock(appointment.starts_at - timedelta(hours=1)))[1]
    with world.factory() as db:
        with pytest.raises(BookingWindowClosedError):
            late.cancel(db, world.patient, appointment_public_id=appointment.public_id,
                        expected_version=appointment.version, reason_code="PATIENT_REQUEST", request_id=None)


def test_patient_catalog_lists_every_active_site_and_practitioner_and_rooms_stay_staff_only(world) -> None:
    # C04.2 review L06 item 10: renamed (was "..._but_rooms_stay_site_scoped"); since C04.1 F07 rooms are refused to the Patient.
    catalog = OrganizationService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with world.factory() as db:
        locations, total = catalog.list_locations(db, world.patient, 1, 100)
        assert total == 2 and {row.id for row in locations} == {world.fixture.location_id, world.site_b_id}
        practitioners, count = catalog.list_practitioners(db, world.patient, organization_timezone="Europe/Rome",
                                                          page=1, page_size=100)
        assert count == 1
        # C04.1 F07: rooms are a staff catalogue, refused to the Patient (the server assigns the room at booking)
        with pytest.raises(ForbiddenError):
            catalog.list_rooms(db, world.patient, 1, 100)


# ------------------------------------------------------------------------------------------ never wider than before

def test_other_patient_visits_stay_invisible_on_both_sites(world) -> None:
    with world.factory.begin() as db:
        other = Patient(organization_id=world.fixture.organization_id, first_name="Other", last_name="Person",
                        date_of_birth=world.fixture.local_day, status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        other_id = other.id
    _other_user, other_patient = _patient(world.factory, world.fixture, email="c04.other@example.com",
                                          patient_id=other_id, location_id=None)
    mine_b = _book(world, world.patient, world.site_b_public_id, "c04-mine-b")
    theirs_a = _book(world, other_patient, world.fixture.location_public_id, "c04-theirs-a")
    theirs_b = _book(world, other_patient, world.site_b_public_id, "c04-theirs-b", index=1)
    assert _listed(world, world.patient) == ({mine_b.public_id}, 1)
    _scheduling, appointments = services()
    for foreign in (theirs_a, theirs_b):
        with world.factory() as db:
            with pytest.raises(ResourceNotFoundError):
                appointments.read(db, world.patient, foreign.public_id)
        with world.factory() as db:
            with pytest.raises(ResourceNotFoundError):
                appointments.cancel(db, world.patient, appointment_public_id=foreign.public_id,
                                    expected_version=foreign.version, reason_code="PATIENT_REQUEST", request_id=None)


def test_another_organization_stays_invisible_to_the_patient(world) -> None:
    with world.factory.begin() as db:
        foreign_org = Organization(code="C04-FOREIGN", name="Foreign", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign_org)
        db.flush()
        foreign_site = Location(organization_id=foreign_org.id, code="FX", name="Foreign site", status="ACTIVE",
                                created_at=NOW, updated_at=NOW)
        db.add(foreign_site)
        db.flush()
        foreign_public_id = foreign_site.public_id
    with pytest.raises(ResourceNotFoundError):
        _slots(world, world.patient, foreign_public_id)
    catalog = OrganizationService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with world.factory() as db:
        locations, _total = catalog.list_locations(db, world.patient, 1, 100)
    assert foreign_public_id not in {row.public_id for row in locations}


def test_site_bound_reception_scope_is_unchanged(world) -> None:
    reception_a = world.fixture.principal                       # bound to site A
    org_wide = replace(reception_a, location_id=None)
    on_b = _book(world, org_wide, world.site_b_public_id, "c04-reception-b",
                 patient_public_id=world.fixture.patient_public_id)
    assert on_b.public_id not in _listed(world, reception_a)[0]
    assert on_b.public_id in _listed(world, org_wide)[0]
    _scheduling, appointments = services()
    with world.factory() as db:
        with pytest.raises(ResourceNotFoundError):
            appointments.read(db, reception_a, on_b.public_id)
    with pytest.raises(ResourceNotFoundError):
        _slots(world, reception_a, world.site_b_public_id)
    catalog = OrganizationService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with world.factory() as db:
        assert catalog.list_locations(db, reception_a, 1, 100)[1] == 1
        assert catalog.list_locations(db, org_wide, 1, 100)[1] == 2


def test_patient_with_organization_wide_role_behaves_the_same(world) -> None:
    with world.factory.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == world.patient_user_id)).location_id = None
    unbound = _patient_principal(world.factory, world.patient_user_id)
    assert unbound.location_id is None
    appointment = _book(world, unbound, world.site_b_public_id, "c04-unbound-b")
    assert _listed(world, unbound) == ({appointment.public_id}, 1)


# ------------------------------------------------------------------------------------------ HTTP, real session

def test_http_site_bound_patient_gets_both_sites_and_availability_on_the_other(world, runtime_settings) -> None:
    from tests_v2.test_f32_projections import application, login
    with TestClient(application(runtime_settings)) as client:
        login(client, PATIENT_EMAIL, context="PATIENT")
        locations = client.get("/api/v2/locations", params={"page_size": 100})
        assert locations.status_code == 200 and locations.json()["total"] == 2
        availability = client.get("/api/v2/availability", params={
            "service_public_id": str(world.fixture.service_public_id),
            "location_public_id": str(world.site_b_public_id),
            "date_from": world.fixture.local_day.isoformat(), "date_to": world.fixture.local_day.isoformat()})
        assert availability.status_code == 200, availability.text
        assert availability.json()["count"] > 0
