"""C08-E: Q02 (closed reasons for restore and reactivation) and Q08 (mandatory impact for the deactivation of a Nurse).

Q02, practitioners and StaffMembers only. ARCHIVED -> INACTIVE: ARCHIVED_IN_ERROR, RETURN_TO_ORGANIZATION,
ADMINISTRATIVE_CORRECTION. INACTIVE -> ACTIVE, a separate explicit step: RETURN_TO_SERVICE, SUSPENSION_ENDED,
ADMINISTRATIVE_CORRECTION. Neither brings back a relationship, an assignment or a booking.
Q08: the StaffMember of a Nurse (current NURSE assignment, or a NURSE participation still active) follows the R01 contract of a
linked StaffMember: closed reason, the five confirmed counts, re-check in the transaction. Other staff keep their contract.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.organization.models import StaffMember
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_c07_hm_concurrency import _pause_after, _race
from tests_v2.test_c07f_i7_practitioner_reasons import ORG_HM, SITE_HM, i7  # noqa: F401
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_r01_lifecycle_concurrency import _nurse_context
from tests_v2.test_r01_lifecycle_contract import KINDS, LEAVE, Admin, _etag, _events, _ref, _unlinked, admin  # noqa: F401

RESTORE = ["ARCHIVED_IN_ERROR", "RETURN_TO_ORGANIZATION", "ADMINISTRATIVE_CORRECTION"]
ACTIVATE = ["RETURN_TO_SERVICE", "SUSPENSION_ENDED", "ADMINISTRATIVE_CORRECTION"]


def _in(admin, kind, public_id, status):  # noqa: F811
    counts, etag = admin.preview(kind, public_id)
    etag = admin.send(kind, public_id, "inactivate", etag, expected_counts=counts).headers["ETag"]
    return admin.send(kind, public_id, "archive", etag).headers["ETag"] if status == "ARCHIVED" else etag


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("restore, activate", list(zip(RESTORE, ACTIVATE)))
def test_restore_then_a_separate_activation_with_the_approved_reasons(i7, admin, identity_database, kind, restore, activate):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    restored = admin.send(kind, public_id, "restore", _in(admin, kind, public_id, "ARCHIVED"), restore)
    assert (restored.status_code, restored.json()["data"]["status"]) == (200, "INACTIVE"), restored.text
    active = admin.send(kind, public_id, "activate", restored.headers["ETag"], activate)
    assert (active.status_code, active.json()["data"]["status"]) == (200, "ACTIVE"), active.text
    with identity_database() as db:
        audited = db.scalars(select(AuditEvent.metadata_json).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED").order_by(AuditEvent.id)).all()
    assert audited[-2:] == [{"reason_code": restore}, {"reason_code": activate}]


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action, reason", [("restore", "QA"), ("restore", "RETURN_TO_SERVICE"), ("restore", LEAVE),
                                            ("activate", "QA"), ("activate", "ARCHIVED_IN_ERROR"), ("activate", "TEMPORARY_SUSPENSION")])
def test_a_reason_of_another_list_is_refused_without_effects(i7, admin, identity_database, kind, action, reason):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    etag = _in(admin, kind, public_id, "ARCHIVED" if action == "restore" else "INACTIVE")
    before = _ref(identity_database, i7, kind), _events(identity_database)
    refused = admin.send(kind, public_id, action, etag, reason)
    assert (refused.status_code, refused.json().get("code")) == (422, "REASON_NOT_ALLOWED"), refused.text
    assert (_ref(identity_database, i7, kind), _events(identity_database)) == before


@pytest.mark.parametrize("action", ["restore", "activate"])
@pytest.mark.parametrize("kind", KINDS)
def test_the_perimeter_is_decided_before_the_reason(i7, runtime_settings, identity_database, kind, action):  # noqa: F811
    public_id, version, _ = _ref(identity_database, i7, kind)
    with TestClient(identity_app(runtime_settings)) as client:
        refused = Admin(client, SITE_HM).send(kind, public_id, action, _etag(kind, public_id, version), "QA")
    assert (refused.status_code, refused.json()["code"]) == (403, "FORBIDDEN")


def test_a_person_without_a_practitioner_follows_the_same_lists(i7, admin, identity_database):  # noqa: F811
    staff = _unlinked(identity_database, i7)
    off = admin.send("staff", staff, "inactivate", _etag("staff", staff, 1), "QA_STAFF")
    refused = admin.send("staff", staff, "activate", off.headers["ETag"], "QA_STAFF")
    assert (refused.status_code, refused.json().get("code")) == (422, "REASON_NOT_ALLOWED"), refused.text
    assert admin.send("staff", staff, "activate", off.headers["ETag"], "RETURN_TO_SERVICE").status_code == 200


def test_the_other_resources_keep_their_own_reasons(i7, admin, identity_database):  # noqa: F811
    off = admin.send("services", i7.service_public_id, "inactivate", f'"service:{i7.service_public_id}:1"', "QA_SERVICE")
    assert off.status_code == 200, off.text
    assert admin.send("services", i7.service_public_id, "activate", off.headers["ETag"], "QA_SERVICE").status_code == 200


# ---- Q08 -------------------------------------------------------------------------------------------------------------
def _account(factory, fixture, role, code):
    """A StaffMember without a practitioner whose account has this current role."""
    email = f"{code.lower()}@example.com"
    user_id = create_user(factory, email=email, roles=(role,))
    with factory.begin() as db:
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        assignment.organization_id, assignment.location_id = fixture.organization_id, fixture.location_id
        row = StaffMember(organization_id=fixture.organization_id, user_id=user_id, employee_code=code, first_name="Nora", last_name=code,
                          email=email, status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        return row.public_id, user_id


def _status(factory, public_id):
    with factory() as db:
        return db.scalar(select(StaffMember.status).where(StaffMember.public_id == public_id))


def test_a_nurse_is_deactivated_only_with_a_listed_reason_and_the_confirmed_counts(i7, admin, identity_database):  # noqa: F811
    nurse, _ = _account(identity_database, i7, "NURSE", "C08-NURSE")
    counts, etag = admin.preview("staff", nurse)
    free = admin.send("staff", nurse, "inactivate", etag, "QA_STAFF", expected_counts=counts)
    bare = admin.send("staff", nurse, "inactivate", etag, LEAVE)
    changed = admin.send("staff", nurse, "inactivate", etag, LEAVE, expected_counts={**counts, "own_participations": 1})
    assert [(r.status_code, r.json().get("code")) for r in (free, bare, changed)] == [
        (422, "REASON_NOT_ALLOWED"), (422, "VALIDATION_ERROR"), (409, "LIFECYCLE_IMPACT_CHANGED")], [r.text for r in (free, bare, changed)]
    assert _status(identity_database, nurse) == "ACTIVE" and _events(identity_database) == 0
    assert admin.send("staff", nurse, "inactivate", etag, LEAVE, expected_counts=counts).status_code == 200


@pytest.mark.parametrize("status", ["INVITED", "SUSPENDED"])
def test_the_state_of_the_account_does_not_remove_the_preview(i7, admin, identity_database, status):  # noqa: F811
    nurse, user_id = _account(identity_database, i7, "NURSE", "C08-NURSE")
    with identity_database.begin() as db:
        user = db.get(User, user_id)
        user.status = status
        if status == "INVITED":
            user.password_hash = None
    assert admin.send("staff", nurse, "inactivate", _etag("staff", nurse, 1), LEAVE).status_code == 422


@pytest.mark.parametrize("role", ["RECEPTION", "AUDITOR"])
def test_non_clinical_staff_keep_a_deactivation_without_preview(i7, admin, identity_database, role):  # noqa: F811
    staff, _ = _account(identity_database, i7, role, f"C08-{role}")
    assert admin.send("staff", staff, "inactivate", _etag("staff", staff, 1), "QA_STAFF").status_code == 200


def _moved_to_reception(db, user_id):
    db.execute(text("UPDATE user_roles SET role_id=(SELECT id FROM roles WHERE code='RECEPTION') WHERE user_id=:u AND is_current"), {"u": user_id})


def test_a_former_nurse_with_an_activity_still_open_needs_the_preview(identity_database):
    """The role is gone, the participation is not: the operator must still see it."""
    g, _clinical, _encounter, nurse, assign = _nurse_context(identity_database)
    assign()
    with identity_database.begin() as db:
        _moved_to_reception(db, nurse.user_id)

    def deactivate(counts=None):
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version, reason_code=LEAVE, request_id=None, expected_counts=counts)
    with pytest.raises(Exception) as refused:
        deactivate()
    assert getattr(refused.value, "code", None) == "VALIDATION_ERROR", refused.value
    assert deactivate(g.counts("staff", nurse.public_id)).status == "INACTIVE"
    with identity_database() as db:      # nothing is cancelled or reassigned by the deactivation
        assert db.scalar(text("SELECT count(*) FROM encounter_participants WHERE role_code='NURSE' AND status='ACTIVE'")) == 1


def test_a_former_nurse_whose_activity_has_ended_needs_no_preview(identity_database):
    """Neither the role nor a past participation alone: what counts is the current role or an activity still open."""
    g, _clinical, _encounter, nurse, assign = _nurse_context(identity_database)
    assign()
    with identity_database.begin() as db:
        _moved_to_reception(db, nurse.user_id)
        db.execute(text("UPDATE encounter_participants SET status='ENDED', ended_at=now() WHERE staff_member_id=:s"), {"s": nurse.id})
    with identity_database() as db:
        assert g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                    expected_version=nurse.version, reason_code="QA", request_id=None).status == "INACTIVE"


def test_someone_who_becomes_a_nurse_during_the_wait_is_not_deactivated_without_preview(identity_database, monkeypatch):
    g, _clinical, _encounter, nurse, _assign = _nurse_context(identity_database)
    with identity_database.begin() as db:
        _moved_to_reception(db, nurse.user_id)

    class Other:
        def change(self, db):
            db.execute(text("SELECT id FROM staff_members WHERE id=:s FOR UPDATE"), {"s": nurse.id})
            db.execute(text("UPDATE user_roles SET role_id=(SELECT id FROM roles WHERE code='NURSE') WHERE user_id=:u AND is_current"), {"u": nurse.user_id})
    other = Other()
    reached, go, pid = _pause_after(other, "change", monkeypatch)

    def promote():
        with identity_database() as db, db.begin():
            other.change(db)

    def deactivate():
        with identity_database() as db:
            return g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                        expected_version=nurse.version, reason_code="QA", request_id=None)
    _first, error = _race(identity_database, promote, deactivate, reached, go, pid)
    assert getattr(error, "code", None) == "LIFECYCLE_IMPACT_CHANGED", error
    assert _status(identity_database, nurse.public_id) == "ACTIVE" and g.events() == 0


def test_a_change_of_role_waits_for_the_deactivation_that_has_already_excluded_a_nurse(identity_database, runtime_settings, monkeypatch):
    """RV3-3, the other commit order, with the real command: while a deactivation without preview is being written, the person
    cannot become a Nurse under it."""
    g, _clinical, _encounter, nurse, _assign = _nurse_context(identity_database)
    create_user(identity_database, email="c08-role-admin@example.com", roles=("SYSADMIN",))
    with identity_database.begin() as db:
        _moved_to_reception(db, nurse.user_id)
        user = db.get(User, nurse.user_id)
        url, etag = f"/api/v2/admin/users/{user.public_id}/roles", f'"user:{user.public_id}:{user.version}"'
        organization = str(db.scalar(text("SELECT public_id FROM organizations WHERE id=:i"), {"i": g.manager.organization_id}))
    original, seen = g.service._target, {}
    with TestClient(identity_app(runtime_settings)) as client, ThreadPoolExecutor(max_workers=1) as pool:
        headers = {**ORIGIN, "If-Match": etag, "X-CSRF-Token": login(client, "c08-role-admin@example.com").json()["data"]["csrf_token"]}

        def after_the_check(*args):
            seen["change"] = pool.submit(client.post, url, headers=headers, json={"role_code": "NURSE", "organization_public_id": organization, "reason_code": "ROLE_CHANGE"})
            seen["waited"] = _wait_for_lock_wait(identity_database, seen["db"].scalar(text("SELECT pg_backend_pid()")), timeout=10)
            return original(*args)
        monkeypatch.setattr(g.service, "_target", after_the_check)
        with identity_database() as db:
            seen["db"] = db
            g.service.transition(db, g.manager, resource_type="staff", public_id=nurse.public_id, action="inactivate",
                                 expected_version=nurse.version, reason_code="QA", request_id=None)
        assert seen["change"].result(timeout=10).status_code == 201
    assert seen["waited"], "the role changed under a deactivation confirmed without preview"
