"""C07 DEC-C07-07 §3: dynamic check of the case «responsible StaffMember INACTIVE while its Practitioner stays ACTIVE».

History: until rc6 this file was the CHARACTERIZATION of finding F42 (the Nurse still wrote and read with the responsible
StaffMember INACTIVE, because PD-02a reads `practitioners.status` only). The user approved the corrective contract
(C07_DESIGN_DECISIONS.md §4) on 2026-12-14; as planned in §4.6 the assertion is flipped consciously: the same scenario is
now refused (masked 404). The full guard coverage lives in test_c07f_f42_staff_active.py. Nothing is revoked, invalidated or
deleted; no clinical takeover by non-clinical actors.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select, update

from app.v2.identity.errors import ResourceNotFoundError

from app.v2.organization.models import Practitioner, StaffMember
from tests_v2.test_c06_auth01_nurse_relationship import _patient_public_id
from tests_v2.test_c06_nurse_participation_races import _context, _writes


def _set_staff_of_responsible(factory, c, status):
    with factory.begin() as db:
        practitioner = db.get(Practitioner, c["encounter"].responsible_practitioner_id)
        db.execute(update(StaffMember).where(StaffMember.id == practitioner.staff_member_id).values(status=status))
        assert practitioner.status == "ACTIVE"


def test_nurse_no_longer_writes_or_reads_when_the_responsible_staff_member_is_inactive(identity_database):
    c = _context(identity_database)
    _set_staff_of_responsible(identity_database, c, "INACTIVE")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)                       # F42 fixed: was allowed until rc6
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["clinical"].dossier(db, c["nurse"], _patient_public_id(identity_database, c), request_id=None)
    with identity_database() as db:
        staff_status = db.scalar(select(StaffMember.status).join(Practitioner, Practitioner.staff_member_id == StaffMember.id)
                                 .where(Practitioner.id == c["encounter"].responsible_practitioner_id))
    assert staff_status == "INACTIVE"
