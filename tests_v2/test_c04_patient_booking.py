"""C04 D4 (C04-F18/F19): characterization of the room policy the Patient portal relies on.

The portal shows one row per time (slots that differ only by room collapse) and books without slot_id, so the server
assigns the first free compatible room at commit (AppointmentService._candidate). The retry of an unknown outcome
reuses the Idempotency-Key and is replayed, never duplicated. Synthetic data, guarded test database.
"""

from __future__ import annotations

from hashlib import sha256

import pytest
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.identity.errors import SlotAlreadyBookedError
from app.v2.scheduling.models import ScheduleBlock
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import services
from tests_v2.test_c04_patient_multisite import _slots, world  # noqa: F401  (pytest fixture)


def _book_without_room(world, key, starts_at):
    with world.factory() as db:
        return services()[1].create(
            db, world.patient, patient_public_id=None, service_public_id=world.fixture.service_public_id,
            location_public_id=world.fixture.location_public_id, starts_at=starts_at,
            practitioner_public_id=world.fixture.practitioner_public_id, slot_id=None, idempotency_key=key,
            request_fingerprint=sha256(key.encode()).digest(), timezone_name="Europe/Rome", request_id="c04-d4",
        )


def test_same_time_slots_differ_only_by_room_and_the_server_assigns_a_free_room(world) -> None:
    slots = _slots(world, world.patient, world.fixture.location_public_id)
    first_time = slots[0].starts_at
    same_time = [slot for slot in slots if slot.starts_at == first_time]
    assert {slot.practitioner_public_id for slot in same_time} == {world.fixture.practitioner_public_id}
    assert len({slot.room_public_id for slot in same_time}) == 2          # what the portal collapses into one row
    with world.factory.begin() as db:                                     # the first room becomes busy meanwhile
        db.add(ScheduleBlock(organization_id=world.fixture.organization_id, room_id=world.fixture.room_id,
                             starts_at=same_time[0].occupancy_starts_at, ends_at=same_time[0].occupancy_ends_at,
                             reason="C04 D4 room taken", status="ACTIVE", created_at=NOW, updated_at=NOW))
    booked = _book_without_room(world, "c04-d4-room", first_time).appointment
    assert booked.status == "BOOKED"
    assert booked.room_id == world.fixture.second_room_id


def test_unknown_outcome_retry_is_replayed_and_a_taken_time_is_slot_already_booked(world) -> None:
    first_time = _slots(world, world.patient, world.fixture.location_public_id)[0].starts_at
    original = _book_without_room(world, "c04-d4-retry", first_time)
    retry = _book_without_room(world, "c04-d4-retry", first_time)        # same key: the response was lost
    assert (original.replayed, retry.replayed) == (False, True)
    assert retry.appointment.id == original.appointment.id
    with pytest.raises(SlotAlreadyBookedError):                           # the practitioner is now busy in every room
        _book_without_room(world, "c04-d4-other", first_time)
    with world.factory() as db:
        assert db.scalar(select(func.count()).select_from(Appointment)) == 1
