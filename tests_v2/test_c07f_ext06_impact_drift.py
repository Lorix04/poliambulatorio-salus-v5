"""EXT-C07-06, closed by R01-C. The C07 version of this test pinned the gap; the corrective contract is now approved.

A booking committed between the preview and the confirmation changes the impact (one more future appointment left to
Reception) without changing the practitioner's version, so If-Match alone cannot see it. The confirmation now carries the
counts of the preview: the stale one is refused and changes nothing, the one made on the new counts goes through. Same
deterministic sequence as before (no timing). Nothing is cancelled or reassigned either way: the booking stays BOOKED.
"""
from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import select

from app.v2.appointments.models import Appointment
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import LifecycleImpactChangedError
from app.v2.lifecycle.service import LifecycleService
from app.v2.organization.models import Practitioner
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book


def test_a_booking_between_preview_and_confirmation_changes_the_impact_but_not_the_version(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    clock = FrozenClock(NOW)
    service = LifecycleService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())
    manager = replace(fixture.principal, active_role_code="HEALTH_MANAGER", permissions=frozenset({"staff.manage"}), location_id=None)
    with identity_database() as db:
        public_id = db.get(Practitioner, fixture.practitioner_id).public_id
    with identity_database() as db:
        preview = service.impact(db, manager, resource_type="practitioners", public_id=public_id)
    booked = book(identity_database, fixture).appointment                       # committed after the preview
    with identity_database() as db:
        again = service.impact(db, manager, resource_type="practitioners", public_id=public_id)
    assert again.counts["future_appointments"] == preview.counts["future_appointments"] + 1
    assert again.version == preview.version                                     # the If-Match the operator holds still matches

    def confirm(counts):
        with identity_database() as db:
            return service.transition(db, manager, resource_type="practitioners", public_id=public_id, action="inactivate",
                                      expected_version=preview.version, reason_code="LEFT_ORGANIZATION", request_id="ext06",
                                      expected_counts=counts)

    with pytest.raises(LifecycleImpactChangedError):                            # the stale preview is refused (the gap, closed)
        confirm(preview.counts)
    with identity_database() as db:
        row = db.get(Practitioner, fixture.practitioner_id)
        assert (row.status, row.version) == ("ACTIVE", preview.version)
    assert confirm(again.counts).status == "INACTIVE"
    with identity_database() as db:
        assert db.scalar(select(Appointment.status).where(Appointment.id == booked.id)) == "BOOKED"   # nothing automatic
