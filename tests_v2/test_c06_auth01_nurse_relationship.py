"""C06 C06-AUTH-01 (user decision PD-02, 2026-12-12): a Nurse operation that derives from an encounter assignment also
needs a valid care relationship of the encounter's responsible Doctor, bound to that encounter (the same predicate as
the Doctor's clinical reads, `EncounterService._visible_statement`), checked in the same transaction as the write and
protected from concurrent revocation (relationship rows FOR SHARE after the encounter lock; every revoker takes FOR UPDATE).

Covered: active (control), revoked, expired, concurrent revocation in both orders, dossier read, report read, encounter
read, site isolation, an assignment on another encounter with its own valid relationship (independent access stays).
Refusals stay masked (404). Nothing earlier is invalidated, no assignment is ended automatically.
Token issuance/use/replay after a revocation are in test_c06_operation_tokens_rev2.py.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from sqlalchemy import or_, select, update

from app.v2.clinical.models import CareRelationship, EncounterParticipant, Observation
from app.v2.identity.errors import ResourceNotFoundError
from tests_v2.identity_support import NOW
from tests_v2.l2_support import other_location
from tests_v2.test_c06_nurse_participation_races import WRITES, _context, _pause_on_audit, _state, _wait_for_lock_wait, _writes


def _episode_relationships(c):
    return or_(CareRelationship.encounter_id == c["encounter"].id, CareRelationship.appointment_id == c["encounter"].appointment_id)


def _end_relationship(factory, c, how):
    with factory.begin() as db:
        # expired: valid_until = valid_from (the range CHECK allows it; the service clock is past it)
        values = {"status": "REVOKED", "revoked_at": NOW} if how == "revoked" else {"valid_until": CareRelationship.valid_from}
        db.execute(update(CareRelationship).where(_episode_relationships(c), CareRelationship.status == "ACTIVE").values(**values))


def _patient_public_id(factory, c):
    from app.v2.organization.models import Patient
    with factory() as db:
        return db.scalar(select(Patient.public_id).where(Patient.id == c["encounter"].patient_id))


@pytest.mark.parametrize("write", WRITES)
def test_active_relationship_allows_every_nurse_write(identity_database, write):
    c = _context(identity_database)
    with identity_database() as db:
        _writes(c)[write](db)


@pytest.mark.parametrize("how", ["revoked", "expired"])
@pytest.mark.parametrize("write", WRITES)
def test_nurse_write_is_refused_when_the_doctor_relationship_ended(identity_database, how, write):
    c = _context(identity_database)
    _end_relationship(identity_database, c, how)
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)[write](db)
    assert _state(identity_database, c) == before
    with identity_database() as db:  # nothing invalidated, the assignment is not ended automatically
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id)) == "ACTIVE"
        assert db.scalar(select(Observation.status).where(Observation.public_id == c["own"].public_id)) == "FINAL"


@pytest.mark.parametrize("how", ["revoked", "expired"])
def test_dossier_encounter_and_report_reads_are_masked_after_the_relationship_ended(identity_database, how):
    c = _context(identity_database)
    patient = _patient_public_id(identity_database, c)
    from app.v2.clinical.report_context import ClinicalReportContext
    reports = ClinicalReportContext(c["encounters"], c["clinical"].relationships)   # the report and document read context
    with identity_database() as db:
        assert c["clinical"].dossier(db, c["nurse"], patient, request_id=None)["observations"]
    with identity_database() as db:
        assert reports.resolve(db, c["nurse"], public_id=c["encounter"].public_id, write=False) is not None
    _end_relationship(identity_database, c, how)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.resolve(db, c["nurse"], public_id=c["encounter"].public_id, write=False)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["clinical"].dossier(db, c["nurse"], patient, request_id=None)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        c["encounters"].read(db, c["nurse"], c["encounter"].public_id, request_id=None)


def test_relationship_snapshotted_to_another_site_does_not_authorize(identity_database):
    c = _context(identity_database)
    nurse = replace(c["nurse"], location_id=c["encounter"].location_id)  # a single-site Nurse of the encounter's site
    c = {**c, "nurse": nurse}
    with identity_database() as db:
        _writes(c)["observation_save"](db)                                 # control: same site
    other_id, _ = other_location(identity_database, c["encounter"].organization_id, "C06-OTHER")
    with identity_database.begin() as db:
        db.execute(update(CareRelationship).where(_episode_relationships(c), CareRelationship.status == "ACTIVE").values(location_id=other_id))
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)


def _paused_revocation(c, monkeypatch):
    return _pause_on_audit(c["clinical"], monkeypatch, {"CARE_RELATIONSHIP_REVOKED"})


def _revoke(c):
    return lambda db: _revoke_in_tx(db, c)


def _revoke_in_tx(db, c):
    with db.begin():
        c["clinical"].relationships.revoke_for_appointment(db, c["encounter"].appointment_id, c["doctor"], "C06_TEST_REVOCATION")


def test_concurrent_revocation_first_blocks_and_then_refuses_the_nurse_write(identity_database, monkeypatch):
    c = _context(identity_database)
    before = _state(identity_database, c)
    reached, go, pid = _paused_revocation(c, monkeypatch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        def revoke():
            with identity_database() as db:
                return _revoke(c)(db)
        revoking = pool.submit(revoke)
        assert reached.wait(10), "the revocation never reached its paused point"

        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the Nurse write was not blocked by the revocation"
        finally:
            go.set()
        revoking.result(timeout=15)
        with pytest.raises(ResourceNotFoundError):
            writing.result(timeout=15)
    assert _state(identity_database, c) == before


def test_nurse_write_first_holds_the_relationship_and_the_revocation_waits(identity_database, monkeypatch):
    c = _context(identity_database)
    reached, go, pid = _pause_on_audit(c["clinical"], monkeypatch, {"OBSERVATION_CREATED"})
    with ThreadPoolExecutor(max_workers=2) as pool:
        def attempt():
            with identity_database() as db:
                return _writes(c)["observation_save"](db)
        writing = pool.submit(attempt)
        assert reached.wait(10)

        def revoke():
            with identity_database() as db:
                return _revoke(c)(db)
        revoking = pool.submit(revoke)
        try:
            assert _wait_for_lock_wait(identity_database, pid["paused"]), "the revocation was not blocked by the Nurse write"
        finally:
            go.set()
        writing.result(timeout=15)
        revoking.result(timeout=15)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):  # and nothing after the revocation
        _writes(c)["observation_save"](db)


def test_an_assignment_on_another_encounter_with_its_own_valid_relationship_keeps_working(identity_database):
    """Independent access: revoking the relationship of encounter 1 neither blocks the Nurse's assignment on encounter 2
    (same patient, its own valid relationship) nor hides encounter 2's values from the Nurse task dossier."""
    from decimal import Decimal
    from app.v2.organization.models import StaffMember
    from tests_v2.test_appointments import book
    c = _context(identity_database)
    fixture = c["fixture"]
    second = book(identity_database, fixture, key="booking-c06-2", service=c["appointments"]).appointment
    with identity_database() as db:
        _appointment, encounter2 = c["encounters"].check_in(db, fixture.principal, appointment_public_id=second.public_id,
                                                            expected_version=second.version, request_id="check-in-2")
    with identity_database() as db:
        encounter2 = c["encounters"].start(db, c["doctor"], public_id=encounter2.public_id, expected_version=1, request_id=None)
    with identity_database() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == c["nurse"].user_id))
    with identity_database() as db:
        c["clinical"].assign_nurse(db, c["doctor"], encounter_public_id=encounter2.public_id, staff_public_id=staff_public_id,
                                   task_scope="VITAL_SIGNS", request_id=None)
    _end_relationship(identity_database, c, "revoked")                       # encounter 1 only
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)["observation_save"](db)
    with identity_database() as db:
        saved = c["clinical"].create_observation(db, c["nurse"], encounter_public_id=encounter2.public_id, clinical_code_public_id=c["code_id"],
                                                 value_type="QUANTITY", value_numeric=Decimal("77"), unit_code="/min", status="FINAL", request_id=None)
    with identity_database() as db:
        rows = c["clinical"].dossier(db, c["nurse"], _patient_public_id(identity_database, c), request_id=None)["observations"]
    assert {row["public_id"] for row in rows} == {str(saved.public_id)}     # encounter 1 values no longer in the task view


@pytest.mark.parametrize("write", WRITES)
def test_nurse_write_is_refused_when_the_responsible_doctor_is_no_longer_active(identity_database, write):
    """C06 review R02-F6: a relationship of a deactivated responsible practitioner is not valid for the Doctor
    (effective_capabilities requires Practitioner ACTIVE), so it does not carry the Nurse either. Masked 404, nothing
    invalidated, the assignment is not ended automatically."""
    from app.v2.organization.models import Practitioner
    c = _context(identity_database)
    with identity_database.begin() as db:
        db.execute(update(Practitioner).where(Practitioner.id == c["encounter"].responsible_practitioner_id).values(status="INACTIVE"))
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _writes(c)[write](db)
    assert _state(identity_database, c) == before
    with identity_database() as db:
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == c["participant"].public_id)) == "ACTIVE"
