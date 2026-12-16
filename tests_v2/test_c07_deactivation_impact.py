"""C07 DEC-C07-06: impact preview before deactivating a practitioner or a staff member (counts only, nothing changes).

GET /api/v2/admin/lifecycle/{practitioners|staff}/{id}/impact, permission staff.manage, organization-wide manager only
(DEC-C07-01: a site-bound manager is refused with 403 and ACCESS_DENIED, as for the transition itself). It returns the
resource status and version (with the ETag the transition expects) and five counts:
- future_appointments: appointments of the practitioner BOOKED or CHECKED_IN that have not ended yet;
- open_encounters: encounters PLANNED or IN_PROGRESS for which the practitioner is responsible;
- active_care_relationships: ACTIVE relationships of the practitioner not yet ended;
- nurse_assignments: ACTIVE NURSE participations in those open encounters;
- own_participations: ACTIVE participations of the staff member itself (staff only; 0 for a practitioner).
No name, no patient identifier. The preview writes nothing; the transition still requires If-Match and a reason code
and changes nothing else (no cancellation, reassignment or revocation). The effect of the deactivation on authorizations
and on operation tokens is pinned by the existing PD-02a tests (see the C07 report), not repeated here.
"""
from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.lifecycle.service import LifecycleService
from app.v2.organization.models import Practitioner, StaffMember
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import FrozenClock
from app.v2.shared.scope_denial import SiteScopeDenied
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.test_c06_nurse_participation_races import _context
from tests_v2.test_identity_api import ORIGIN, identity_app, login


def _service():
    clock = FrozenClock(NOW)
    return LifecycleService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY), SchedulingLockManager())


def _manager(c, *, site=False):
    fixture = c["fixture"]
    return replace(fixture.principal, active_role_code="HEALTH_MANAGER", permissions=frozenset({"staff.manage"}),
                   location_id=fixture.location_id if site else None)


def _expected(db, practitioner_id, staff_id=None):
    """Independent recount with the documented definitions (plain SQL, not the service code)."""
    open_encounters = select(Encounter.id).where(Encounter.responsible_practitioner_id == practitioner_id,
                                                 Encounter.status.in_(("PLANNED", "IN_PROGRESS")))
    return {
        "future_appointments": db.scalar(select(func.count()).select_from(Appointment).where(
            Appointment.practitioner_id == practitioner_id, Appointment.status.in_(("BOOKED", "CHECKED_IN")), Appointment.ends_at > NOW)),
        "open_encounters": db.scalar(select(func.count()).select_from(open_encounters.subquery())),
        "active_care_relationships": db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.practitioner_id == practitioner_id, CareRelationship.status == "ACTIVE",
            (CareRelationship.valid_until.is_(None)) | (CareRelationship.valid_until > NOW))),
        "nurse_assignments": db.scalar(select(func.count()).select_from(EncounterParticipant).where(
            EncounterParticipant.role_code == "NURSE", EncounterParticipant.status == "ACTIVE",
            EncounterParticipant.encounter_id.in_(open_encounters))),
        "own_participations": 0 if staff_id is None else db.scalar(select(func.count()).select_from(EncounterParticipant).where(
            EncounterParticipant.staff_member_id == staff_id, EncounterParticipant.status == "ACTIVE")),
    }


def test_practitioner_impact_counts_match_the_definitions_and_nothing_is_written(identity_database):
    c = _context(identity_database)
    practitioner_id = c["fixture"].practitioner_id
    with identity_database() as db:
        public_id = db.get(Practitioner, practitioner_id).public_id
        expected = _expected(db, practitioner_id)
        audits = db.scalar(select(func.count()).select_from(AuditEvent))
    assert expected["open_encounters"] == 1 and expected["nurse_assignments"] == 1 and expected["active_care_relationships"] >= 1
    with identity_database() as db:
        impact = _service().impact(db, _manager(c), resource_type="practitioners", public_id=public_id)
    assert (impact.status, impact.version) == ("ACTIVE", 1)
    assert impact.counts == expected
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent)) == audits          # a preview writes nothing
        assert db.get(Practitioner, practitioner_id).status == "ACTIVE"


def test_staff_impact_counts_its_practitioner_and_its_own_participations(identity_database):
    c = _context(identity_database)
    with identity_database() as db:
        nurse_staff = db.scalar(select(StaffMember).where(StaffMember.user_id == c["nurse"].user_id))
        doctor_staff_id = db.get(Practitioner, c["fixture"].practitioner_id).staff_member_id
        doctor_staff = db.get(StaffMember, doctor_staff_id)
        expected_nurse = {"future_appointments": 0, "open_encounters": 0, "active_care_relationships": 0, "nurse_assignments": 0,
                          "own_participations": 1}
        expected_doctor = _expected(db, c["fixture"].practitioner_id, doctor_staff_id)
    with identity_database() as db:
        nurse = _service().impact(db, _manager(c), resource_type="staff", public_id=nurse_staff.public_id)
        doctor = _service().impact(db, _manager(c), resource_type="staff", public_id=doctor_staff.public_id)
    assert nurse.counts == expected_nurse
    assert doctor.counts == expected_doctor


def test_site_bound_manager_is_refused_and_unknown_or_foreign_resources_are_404(identity_database):
    c = _context(identity_database)
    with identity_database() as db:
        public_id = db.get(Practitioner, c["fixture"].practitioner_id).public_id
    with identity_database() as db, pytest.raises(SiteScopeDenied):
        _service().impact(db, _manager(c, site=True), resource_type="practitioners", public_id=public_id)
    with identity_database() as db:
        denied = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED", AuditEvent.target_public_id == public_id))
        assert denied.metadata_json == {"permission_code": "staff.manage", "reason_code": "OUT_OF_SCOPE"}
    foreign = replace(_manager(c), organization_id=c["fixture"].organization_id + 999)
    for principal, target in ((_manager(c), c["fixture"].patient_public_id), (foreign, public_id)):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            _service().impact(db, principal, resource_type="practitioners", public_id=target)


ORG_HM = "c07-dec06-org@example.com"


def test_http_impact_returns_counts_and_the_etag_the_transition_accepts(identity_database, runtime_settings):
    c = _context(identity_database)
    user_id = create_user(identity_database, email=ORG_HM, roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        assignment.organization_id, assignment.location_id = c["fixture"].organization_id, None
        public_id = db.get(Practitioner, c["fixture"].practitioner_id).public_id
    before = _untouched(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        signed = login(client, ORG_HM)
        headers = {**ORIGIN, "X-CSRF-Token": signed.json()["data"]["csrf_token"]}
        preview = client.get(f"/api/v2/admin/lifecycle/practitioners/{public_id}/impact", headers=ORIGIN)
        assert preview.status_code == 200, preview.text
        data = preview.json()["data"]
        assert set(data) == {"resource_type", "public_id", "status", "version", "counts"}
        assert set(data["counts"]) == {"future_appointments", "open_encounters", "active_care_relationships", "nurse_assignments", "own_participations"}
        assert all(isinstance(v, int) and v >= 0 for v in data["counts"].values())
        etag = preview.headers["ETag"]
        assert etag == f'"practitioner:{public_id}:1"'
        done = client.post(f"/api/v2/admin/lifecycle/practitioners/{public_id}/inactivate", headers={**headers, "If-Match": etag},
                           json={"reason_code": "LEFT_ORGANIZATION", "expected_counts": data["counts"]})   # R01-C: the counts confirmed
        assert done.status_code == 200, done.text
    assert _untouched(identity_database) == before                                   # nothing else changes
    assert before["participants"]["ACTIVE"] >= 1 and before["relationships"]["ACTIVE"] >= 1


def _untouched(factory):
    """Status histogram of everything the deactivation must leave alone (bookings, encounters, relationships, assignments)."""
    with factory() as db:
        def histogram(model):
            return dict(db.execute(select(model.status, func.count()).group_by(model.status)).all())
        return {"appointments": histogram(Appointment), "encounters": histogram(Encounter),
                "relationships": histogram(CareRelationship), "participants": histogram(EncounterParticipant)}
