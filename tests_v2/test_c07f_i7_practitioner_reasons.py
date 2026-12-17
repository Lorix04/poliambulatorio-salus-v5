"""C07 final closure, I7 (user approval 2026-12-14): the administrative deactivation of a PRACTITIONER takes a reason from
a closed list, checked by the server: LEFT_ORGANIZATION, TEMPORARY_SUSPENSION, CREATED_IN_ERROR, ADMINISTRATIVE_CORRECTION
(the list the UI already offered, practitioner-deactivation.mjs). Only POST /admin/lifecycle/practitioners/{id}/inactivate
was concerned. Since then the archive (R01-B) and, with C08 Q02, the restore and the reactivation of a practitioner or a
StaffMember have their own closed lists (test_c08_lifecycle_reasons.py); every other resource of the shared lifecycle service
keeps its contract (`^[A-Z0-9_]+$`, at most 64 characters). The perimeter check stays first (a site-bound manager is refused with
403 before any reason check). A refused reason is 422 REASON_NOT_ALLOWED and changes nothing; the reasons never trigger
any automatic effect on bookings, relationships or assignments.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import HealthcareService, Practitioner, StaffMember
from tests_v2.identity_support import create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ORG_HM = "c07f-i7-org-hm@example.com"
SITE_HM = "c07f-i7-site-hm@example.com"
APPROVED = ["LEFT_ORGANIZATION", "TEMPORARY_SUSPENSION", "CREATED_IN_ERROR", "ADMINISTRATIVE_CORRECTION"]


@pytest.fixture
def i7(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    for email, location in ((ORG_HM, None), (SITE_HM, fixture.location_id)):
        user_id = create_user(identity_database, email=email, roles=("HEALTH_MANAGER",))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id, assignment.location_id = fixture.organization_id, location
    return fixture


def _signed(client, email):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _practitioner(factory, fixture):
    with factory() as db:
        row = db.get(Practitioner, fixture.practitioner_id)
        return row.public_id, row.version, row.status


def _changes(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED"))


def _post(client, headers, kind, public_id, action, version, reason, *, counts=True):
    body = {"reason_code": reason}
    if counts and action == "inactivate" and kind in ("practitioners", "staff"):   # R01-C: the counts of the preview
        preview = client.get(f"/api/v2/admin/lifecycle/{kind}/{public_id}/impact", headers=ORIGIN)
        assert preview.status_code in (200, 403, 404), preview.text   # a broken preview is not a missing one
        if preview.status_code == 200:
            body["expected_counts"] = preview.json()["data"]["counts"]
    return client.post(f"/api/v2/admin/lifecycle/{kind}/{public_id}/{action}", json=body,
                       headers={**headers, "If-Match": f'"{kind[:-1] if kind != "staff" else "staff"}:{public_id}:{version}"'})


@pytest.mark.parametrize("reason", APPROVED)
def test_each_approved_reason_deactivates_the_practitioner_and_is_audited(i7, identity_database, runtime_settings, reason):
    public_id, version, _status = _practitioner(identity_database, i7)
    with TestClient(identity_app(runtime_settings)) as client:
        response = _post(client, _signed(client, ORG_HM), "practitioners", public_id, "inactivate", version, reason)
    assert response.status_code == 200, response.text
    with identity_database() as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED")).one()
    assert event.metadata_json == {"reason_code": reason}


@pytest.mark.parametrize("reason", ["QA", "OTHER", "LEFT_ORGANISATION", "SCHEDULE_CHANGED", "END_OF_CARE", "MALATTIA_LUNGA"])
def test_a_reason_outside_the_list_is_refused_and_changes_nothing(i7, identity_database, runtime_settings, reason):
    public_id, version, status = _practitioner(identity_database, i7)
    before = _changes(identity_database)
    with TestClient(identity_app(runtime_settings)) as client:
        response = _post(client, _signed(client, ORG_HM), "practitioners", public_id, "inactivate", version, reason)
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "REASON_NOT_ALLOWED"
    assert _practitioner(identity_database, i7) == (public_id, version, status)
    assert _changes(identity_database) == before


def test_the_perimeter_check_comes_first_for_a_site_bound_manager(i7, identity_database, runtime_settings):
    public_id, version, _status = _practitioner(identity_database, i7)
    with TestClient(identity_app(runtime_settings)) as client:
        response = _post(client, _signed(client, SITE_HM), "practitioners", public_id, "inactivate", version, "QA")
    assert response.status_code == 403, response.text


def test_other_lifecycle_operations_keep_their_contract(i7, identity_database, runtime_settings):
    """Reactivation, a StaffMember who is not a practitioner and the other resources still accept a pattern-conforming reason.
    R01-B (REV-F2) closed the rest: archive, and the deactivation of the StaffMember of a practitioner, take a listed reason."""
    public_id, version, _status = _practitioner(identity_database, i7)
    with identity_database() as db:
        service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == i7.service_public_id))
        staff = db.scalar(select(StaffMember).join(Practitioner, Practitioner.staff_member_id == StaffMember.id).where(Practitioner.id == i7.practitioner_id))
        unlinked = StaffMember(organization_id=i7.organization_id, employee_code="I7-PLAIN", first_name="Prova", last_name="Segreteria",
                               email="i7-plain@example.com", status="ACTIVE", created_at=service.created_at, updated_at=service.updated_at)
        db.add(unlinked); db.commit()
        plain_ref = (unlinked.public_id, unlinked.version)
        service_ref, staff_ref = (service.public_id, service.version), (staff.public_id, staff.version)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _signed(client, ORG_HM)
        off = _post(client, headers, "practitioners", public_id, "inactivate", version, "TEMPORARY_SUSPENSION")
        on = _post(client, headers, "practitioners", public_id, "activate", version + 1, "SUSPENSION_ENDED")
        off_again = _post(client, headers, "practitioners", public_id, "inactivate", version + 2, "TEMPORARY_SUSPENSION")
        free_archive = _post(client, headers, "practitioners", public_id, "archive", version + 3, "QA_ARCHIVE")
        archived = _post(client, headers, "practitioners", public_id, "archive", version + 3, "ADMINISTRATIVE_CORRECTION")
        free_staff = _post(client, headers, "staff", staff_ref[0], "inactivate", staff_ref[1], "QA_STAFF")
        staff_off = _post(client, headers, "staff", staff_ref[0], "inactivate", staff_ref[1], "ADMINISTRATIVE_CORRECTION")
        plain_off = _post(client, headers, "staff", plain_ref[0], "inactivate", plain_ref[1], "QA_STAFF", counts=False)
        service_off = _post(client, headers, "services", service_ref[0], "inactivate", service_ref[1], "QA_SERVICE")
    accepted = (off, on, off_again, archived, staff_off, plain_off, service_off)
    assert [r.status_code for r in accepted] == [200] * 7, [r.text for r in accepted]
    assert [(r.status_code, r.json()["code"]) for r in (free_archive, free_staff)] == [(422, "REASON_NOT_ALLOWED")] * 2
