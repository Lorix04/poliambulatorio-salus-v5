"""C07 DEC-C07-15 / DEC-C07-03 / DEC-C07-14: rules for new MANUAL LONGITUDINAL care relationships.

DEC-15 (duplicates): a new relationship is refused with 409 CARE_RELATIONSHIP_CONFLICT when an *effective* (ACTIVE,
not ended) MANUAL LONGITUDINAL relationship already exists for the same organization, patient, practitioner and site
whose interval overlaps the new one. A row without a resolved site (location NULL / scope_level UNRESOLVED) covers
every site, so it can never be used to bypass the check. Independent relationships stay legitimate: a later
non-overlapping interval, another site, after revocation or after expiry. Two concurrent creations are serialized by
a transaction advisory lock on (organization, patient, practitioner): exactly one wins.

DEC-03 / DEC-14 (eligibility): the practitioner and its StaffMember are ACTIVE, the recipient holds a current DOCTOR
assignment, the patient is ACTIVE (a non-ACTIVE patient is answered as not found: the Health Manager has no patient
read), the end lies in the future, and the reason belongs to the closed list CONTINUITY_OF_CARE, REFERRAL, COVERAGE,
ADMINISTRATIVE_CORRECTION. A refused creation writes no CARE_RELATIONSHIP_CREATED audit row.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Event

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.models import CareRelationship
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Location, Patient, Practitioner, StaffMember
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_encounters import staff_principal
from tests_v2.test_identity_api import ORIGIN, identity_app, login

SITE_MANAGER = "c07-rules-site-manager@example.com"
ORG_MANAGER = "c07-rules-org-manager@example.com"
DOCTOR = "c07-rules-doctor@example.com"
PATH = "/api/v2/care-relationships/longitudinal"


@pytest.fixture
def rules(identity_database):
    scenario = build_scheduling_fixture(identity_database)
    # The recipient practitioner holds a current DOCTOR assignment at the fixture site (DEC-03).
    staff_principal(identity_database, scenario, "DOCTOR", DOCTOR)
    site_id = create_user(identity_database, email=SITE_MANAGER, roles=("HEALTH_MANAGER",))
    org_id = create_user(identity_database, email=ORG_MANAGER, roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        other = Location(organization_id=scenario.organization_id, code="C07-R2", name="Sede C07 seconda",
                         status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        for user_id, location_id in ((site_id, scenario.location_id), (org_id, None)):
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id = scenario.organization_id
            assignment.location_id = location_id
        return scenario, other


def _headers(client, email):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _command(scenario, *, start=None, days=30, site=None, reason="CONTINUITY_OF_CARE"):
    start = start or NOW + timedelta(hours=1)
    return {"activation": "SCHEDULED", "patient_public_id": str(scenario.patient_public_id), "practitioner_public_id": str(scenario.practitioner_public_id),
            "location_public_id": str(site or scenario.location_public_id), "valid_from": start.isoformat(),
            "valid_until": (start + timedelta(days=days)).isoformat(), "reason_code": reason}


def _created(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_CREATED"))


def _manual_rows(factory, scenario):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.patient_id == scenario.patient_id, CareRelationship.source == "MANUAL",
            CareRelationship.scope == "LONGITUDINAL"))


def _insert(factory, scenario, *, location_id, scope_level="LOCATION", status="ACTIVE", start, end):
    with factory.begin() as db:
        row = CareRelationship(organization_id=scenario.organization_id, patient_id=scenario.patient_id,
                               practitioner_id=scenario.practitioner_id, location_id=location_id, scope_level=scope_level,
                               source="MANUAL", scope="LONGITUDINAL", status=status, valid_from=start, valid_until=end,
                               reason_code="CONTINUITY_OF_CARE", created_by=scenario.principal.user_id, version=1,
                               created_at=NOW, updated_at=NOW)
        db.add(row)


# --- DEC-15: duplicates -------------------------------------------------------------------------------------------

def test_exact_duplicate_and_overlap_are_refused_with_409_and_no_audit(rules, identity_database, runtime_settings):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, SITE_MANAGER)
        first = client.post(PATH, json=_command(scenario), headers=headers)
        assert first.status_code == 201, first.text
        audited = _created(identity_database)
        duplicate = client.post(PATH, json=_command(scenario), headers=headers)
        overlap = client.post(PATH, json=_command(scenario, start=NOW + timedelta(days=2)), headers=headers)
    for response in (duplicate, overlap):
        assert response.status_code == 409, response.text
        body = response.json()
        assert body["code"] == "CARE_RELATIONSHIP_CONFLICT"
        assert str(scenario.patient_public_id) not in response.text      # no identifiers of the existing row
    assert _created(identity_database) == audited
    assert _manual_rows(identity_database, scenario) == 1


def test_independent_relationships_stay_legitimate(rules, identity_database, runtime_settings):
    """Adjacent later interval, revoke-then-recreate, another site (org-wide doctor): all accepted."""
    scenario, other = rules
    with identity_database.begin() as db:      # the doctor works organization-wide, so both sites are coherent
        doctor = db.scalar(select(UserRole).join(StaffMember, StaffMember.user_id == UserRole.user_id).join(
            Practitioner, Practitioner.staff_member_id == StaffMember.id).where(Practitioner.id == scenario.practitioner_id))
        doctor.location_id = None
    start = NOW + timedelta(hours=1)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, ORG_MANAGER)
        first = client.post(PATH, json=_command(scenario, start=start), headers=headers)
        assert first.status_code == 201, first.text
        adjacent = client.post(PATH, json=_command(scenario, start=start + timedelta(days=30)), headers=headers)
        assert adjacent.status_code == 201, adjacent.text
        other_site = client.post(PATH, json=_command(scenario, start=start, site=other.public_id), headers=headers)
        assert other_site.status_code == 201, other_site.text
        data = first.json()["data"]
        revoked = client.post(f"/api/v2/care-relationships/{data['public_id']}/revoke", json={"reason_code": "END_OF_CARE"},
                              headers={**headers, "If-Match": f'"care-relationship:{data["public_id"]}:{data["version"]}"'})
        assert revoked.status_code == 200, revoked.text
        again = client.post(PATH, json=_command(scenario, start=start), headers=headers)
        assert again.status_code == 201, again.text


def test_expired_relationship_does_not_block_a_new_one(rules, identity_database, runtime_settings):
    scenario, _other = rules
    _insert(identity_database, scenario, location_id=scenario.location_id, start=NOW - timedelta(days=60), end=NOW - timedelta(days=1))
    with TestClient(identity_app(runtime_settings)) as client:
        # C07 final closure: a backdated start is no longer accepted, so a new relationship always starts at or after the
        # server instant and can no longer overlap a row that has already expired. This only checks that the expired row is
        # ignored; the boundary (a row ending exactly at the instant of the request) is pinned by the next test.
        body = {**_command(scenario), "activation": "NOW", "valid_until": (NOW + timedelta(days=30)).isoformat()}
        body.pop("valid_from")
        response = client.post(PATH, json=body, headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 201, response.text


@pytest.mark.parametrize(("end", "expected"), [(NOW, 201), (NOW + timedelta(seconds=1), 409)], ids=["ends-now", "ends-after-now"])
def test_a_row_ending_exactly_at_the_request_instant_does_not_block_an_immediate_start(rules, identity_database, runtime_settings,
                                                                                       end, expected):
    # C07 final review F3: the half-open interval [valid_from, valid_until) ends at valid_until. A row ending exactly at the
    # server instant is no longer effective and does not block a NOW start; one second later it still does (409).
    scenario, _other = rules
    _insert(identity_database, scenario, location_id=scenario.location_id, start=NOW - timedelta(days=60), end=end)
    with TestClient(identity_app(runtime_settings)) as client:
        body = {**_command(scenario), "activation": "NOW", "valid_until": (NOW + timedelta(days=30)).isoformat()}
        body.pop("valid_from")
        response = client.post(PATH, json=body, headers=_headers(client, SITE_MANAGER))
    assert response.status_code == expected, response.text
    if expected == 409:
        assert response.json()["code"] == "CARE_RELATIONSHIP_CONFLICT"


def test_future_overlap_is_refused_but_future_disjoint_is_accepted(rules, identity_database, runtime_settings):
    scenario, _other = rules
    _insert(identity_database, scenario, location_id=scenario.location_id, start=NOW + timedelta(days=40), end=NOW + timedelta(days=70))
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, SITE_MANAGER)
        overlap = client.post(PATH, json=_command(scenario, start=NOW + timedelta(days=20), days=30), headers=headers)
        disjoint = client.post(PATH, json=_command(scenario, start=NOW + timedelta(days=1), days=30), headers=headers)
    assert overlap.status_code == 409, overlap.text
    assert disjoint.status_code == 201, disjoint.text


def test_unresolved_site_row_covers_every_site(rules, identity_database, runtime_settings):
    """A historical row with no resolved site (location NULL) cannot be bypassed by naming a site."""
    scenario, _other = rules
    _insert(identity_database, scenario, location_id=None, scope_level="UNRESOLVED", start=NOW - timedelta(days=1), end=NOW + timedelta(days=30))
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "CARE_RELATIONSHIP_CONFLICT"


def test_concurrent_creations_are_serialized_exactly_one_wins(rules, identity_database, monkeypatch):
    scenario, _other = rules
    clock = FrozenClock(NOW)
    service = CareRelationshipService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))
    manager = replace(staff_principal(identity_database, scenario, "HEALTH_MANAGER", "c07-rules-race@example.com"),
                      location_id=scenario.location_id)
    reached, go, pid = Event(), Event(), {}
    original = service._audit

    def audit_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if not reached.is_set():
            pid["holder"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15)
        return result

    monkeypatch.setattr(service, "_audit", audit_then_pause)

    def create():
        with identity_database() as db:
            return service.create_longitudinal(db, manager, patient_public_id=scenario.patient_public_id,
                                               practitioner_public_id=scenario.practitioner_public_id,
                                               location_public_id=scenario.location_public_id,
                                               activation="SCHEDULED", valid_from=NOW + timedelta(hours=1), valid_until=NOW + timedelta(days=30),
                                               reason_code="CONTINUITY_OF_CARE")

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(create)
        assert reached.wait(10)
        waiting = pool.submit(create)
        try:
            assert _wait_for_lock_wait(identity_database, pid["holder"]), "the second creation did not wait for the first"
        finally:
            go.set()
        first, second_error = holder.result(timeout=15), waiting.exception(timeout=15)
    assert first.status == "ACTIVE"
    assert getattr(second_error, "code", None) == "CARE_RELATIONSHIP_CONFLICT"
    assert _manual_rows(identity_database, scenario) == 1
    assert _created(identity_database) == 1


# --- DEC-03 / DEC-14: eligibility -----------------------------------------------------------------------------------

@pytest.mark.parametrize("target, status", [("practitioner", "INACTIVE"), ("staff", "INACTIVE"), ("practitioner", "ARCHIVED")])
def test_inactive_practitioner_or_staff_is_refused(rules, identity_database, runtime_settings, target, status):
    scenario, _other = rules
    with identity_database.begin() as db:
        practitioner = db.get(Practitioner, scenario.practitioner_id)
        (practitioner if target == "practitioner" else db.get(StaffMember, practitioner.staff_member_id)).status = status
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "INVALID_STATE_TRANSITION"
    assert _manual_rows(identity_database, scenario) == 0


def test_recipient_without_current_doctor_assignment_is_refused(rules, identity_database, runtime_settings):
    scenario, _other = rules
    with identity_database.begin() as db:
        doctor = db.scalar(select(UserRole).join(StaffMember, StaffMember.user_id == UserRole.user_id).join(
            Practitioner, Practitioner.staff_member_id == StaffMember.id).where(Practitioner.id == scenario.practitioner_id))
        doctor.valid_until = NOW - timedelta(minutes=1)
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "INVALID_STATE_TRANSITION"


@pytest.mark.parametrize("status", ["ARCHIVED", "DECEASED"])
def test_non_active_patient_is_answered_as_not_found(rules, identity_database, runtime_settings, status):
    scenario, _other = rules
    with identity_database.begin() as db:
        db.get(Patient, scenario.patient_id).status = status
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 404, response.text
    assert response.json()["code"] == "RESOURCE_NOT_FOUND"
    assert _manual_rows(identity_database, scenario) == 0


def test_end_in_the_past_is_a_validation_error(rules, identity_database, runtime_settings):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario, start=NOW - timedelta(days=10), days=9), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.parametrize("reason", ["CHRONIC_FOLLOW_UP", "QA_CONTINUITY", "continuity_of_care"])
def test_reason_outside_the_closed_list_is_a_validation_error(rules, identity_database, runtime_settings, reason):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario, reason=reason), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422, response.text
    assert response.json()["code"] == "VALIDATION_ERROR"
    assert reason not in response.text


def test_service_backstop_refuses_a_reason_outside_the_closed_list_without_writing(rules, identity_database):
    """The API answers 422 first; a direct service call (another caller) is still refused and writes nothing."""
    from app.v2.identity.errors import ReasonNotAllowedError
    scenario, _other = rules
    clock = FrozenClock(NOW)
    service = CareRelationshipService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))
    manager = replace(staff_principal(identity_database, scenario, "HEALTH_MANAGER", "c07-rules-backstop@example.com"),
                      location_id=scenario.location_id)
    with identity_database() as db:
        before = db.scalar(select(func.count()).select_from(CareRelationship))
    with identity_database() as db, pytest.raises(ReasonNotAllowedError):
        service.create_longitudinal(db, manager, patient_public_id=scenario.patient_public_id,
                                    practitioner_public_id=scenario.practitioner_public_id,
                                    location_public_id=scenario.location_public_id,
                                    activation="SCHEDULED", valid_from=NOW + timedelta(hours=1), valid_until=NOW + timedelta(days=30),
                                    reason_code="QA_CONTINUITY")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(CareRelationship)) == before


@pytest.mark.parametrize("reason", ["CONTINUITY_OF_CARE", "REFERRAL", "COVERAGE", "ADMINISTRATIVE_CORRECTION"])
def test_each_closed_reason_is_accepted_and_audited_verbatim(rules, identity_database, runtime_settings, reason):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_command(scenario, reason=reason), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 201, response.text
    with identity_database() as db:
        row = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_CREATED")).one()
    assert row.metadata_json == {"reason_code": reason}


def test_every_identity_error_code_has_a_public_message():
    """F41 (found in C07): an IdentityError whose code lacks a PUBLIC_MESSAGES entry is rendered as a 500 by the handler
    in app/v2/main.py (KeyError). This pinned the pre-existing CatalogValidationError (VALIDATION_ERROR) gap too."""
    from app.v2.identity import errors

    def subclasses(cls):
        for sub in cls.__subclasses__():
            yield sub
            yield from subclasses(sub)

    missing = sorted({cls.code for cls in subclasses(errors.IdentityError)} - set(errors.PUBLIC_MESSAGES))
    assert missing == []
