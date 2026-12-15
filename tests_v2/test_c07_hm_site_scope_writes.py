"""C07 Health Manager: writes stay inside the site scope of the active assignment (permission-matrix.md:108).

T1 closure without a site, T2 block naming a practitioner or no room, T3 practitioner role/service assignments: a
site-bound Health Manager is refused (403) and the refusal is audited as ACCESS_DENIED (audit-policy.md «Un denial è ACCESS_DENIED»); an
organization-wide Health Manager keeps the previous behaviour. T4: the encounter transitions are gated by
encounter.manage only, so a Health Manager is refused by the permission gate, with ACCESS_DENIED. T5: an invalid
longitudinal interval is a 422 validation error (api-contracts.md:148).
"""
from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Location, PractitionerRole
from app.v2.scheduling.models import ClosureDay, ScheduleBlock
from tests_v2.identity_support import NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_identity_api import ORIGIN, identity_app, login

SITE_MANAGER = "c07-site-manager@example.com"
ORG_MANAGER = "c07-org-manager@example.com"


@pytest.fixture
def hm_scope(identity_database):
    scenario = build_scheduling_fixture(identity_database)
    site_id = create_user(identity_database, email=SITE_MANAGER, roles=("HEALTH_MANAGER",))
    org_id = create_user(identity_database, email=ORG_MANAGER, roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        other_site = Location(organization_id=scenario.organization_id, code="C07-OTHER", name="Sede C07 fuori perimetro",
                              status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other_site)
        db.flush()
        for user_id, location_id in ((site_id, scenario.location_id), (org_id, None)):
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id = scenario.organization_id
            assignment.location_id = location_id
        return scenario, other_site.public_id


def _signed_in(client: TestClient, email: str) -> dict[str, str]:
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _denials(identity_database, permission_code: str) -> int:
    with identity_database() as db:
        rows = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED")).all()
        return sum(1 for row in rows if (row.metadata_json or {}).get("permission_code") == permission_code)


def test_site_bound_hm_cannot_create_org_wide_closure(hm_scope, identity_database, runtime_settings) -> None:
    scenario, _other = hm_scope
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, SITE_MANAGER)
        before = _denials(identity_database, "organization.manage")
        response = client.post("/api/v2/admin/closure-days", json={"closed_date": "2026-09-02", "reason": "QA"}, headers=headers)
        assert response.status_code == 403, response.text
        assert response.json()["code"] == "FORBIDDEN"
        # The own site keeps working.
        own = client.post("/api/v2/admin/closure-days", headers=headers,
                          json={"location_public_id": str(scenario.location_public_id), "closed_date": "2026-09-03", "reason": "QA"})
        assert own.status_code == 201, own.text
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ClosureDay).where(ClosureDay.location_id.is_(None))) == 0
    assert _denials(identity_database, "organization.manage") == before + 1


def test_org_wide_hm_still_creates_org_wide_closure(hm_scope, identity_database, runtime_settings) -> None:
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, ORG_MANAGER)
        response = client.post("/api/v2/admin/closure-days", json={"closed_date": "2026-09-02", "reason": "QA"}, headers=headers)
        assert response.status_code == 201, response.text
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ClosureDay).where(ClosureDay.location_id.is_(None))) == 1


def test_site_bound_hm_cannot_block_practitioner_without_room(hm_scope, identity_database, runtime_settings) -> None:
    scenario, _other = hm_scope
    block = {"practitioner_public_id": str(scenario.practitioner_public_id), "starts_at": "2026-09-01T13:00:00+02:00",
             "ends_at": "2026-09-01T14:00:00+02:00", "reason": "QA"}
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, SITE_MANAGER)
        before = _denials(identity_database, "organization.manage")
        response = client.post("/api/v2/admin/schedule-blocks", json=block, headers=headers)
        assert response.status_code == 403, response.text
        # RV02-01: a practitioner block is practitioner-global (occupancy and slots key on the practitioner with no
        # site), so naming a room of the own site does not make it site-local: still refused and audited.
        with_room = client.post("/api/v2/admin/schedule-blocks", headers=headers,
                                json={**block, "room_public_id": str(scenario.room_public_id)})
        assert with_room.status_code == 403, with_room.text
        room_only = client.post("/api/v2/admin/schedule-blocks", headers=headers,
                                json={key: value for key, value in {**block, "room_public_id": str(scenario.room_public_id)}.items()
                                      if key != "practitioner_public_id"})
        assert room_only.status_code == 201, room_only.text
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ScheduleBlock).where(ScheduleBlock.practitioner_id.is_not(None))) == 0
        assert db.scalar(select(func.count()).select_from(ScheduleBlock).where(ScheduleBlock.room_id.is_not(None))) == 1
    assert _denials(identity_database, "organization.manage") == before + 2


def test_org_wide_hm_still_blocks_practitioner_without_room(hm_scope, identity_database, runtime_settings) -> None:
    scenario, _other = hm_scope
    block = {"practitioner_public_id": str(scenario.practitioner_public_id), "starts_at": "2026-09-01T13:00:00+02:00",
             "ends_at": "2026-09-01T14:00:00+02:00", "reason": "QA"}
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, ORG_MANAGER)
        assert client.post("/api/v2/admin/schedule-blocks", json=block, headers=headers).status_code == 201


def test_site_bound_hm_assignments_stay_in_site(hm_scope, identity_database, runtime_settings) -> None:
    scenario, other = hm_scope
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, SITE_MANAGER)
        before = _denials(identity_database, "staff.manage")
        base_service = {"practitioner_public_id": str(scenario.practitioner_public_id),
                        "service_public_id": str(scenario.service_public_id)}
        for payload in ({**base_service, "location_public_id": str(other)}, base_service):
            response = client.post("/api/v2/admin/practitioner-services", json=payload, headers=headers)
            assert response.status_code == 403, (payload, response.text)
        base_role = {"practitioner_public_id": str(scenario.practitioner_public_id), "code": "C07_QA"}
        for payload in ({**base_role, "location_public_id": str(other)}, base_role):
            response = client.post("/api/v2/admin/practitioner-roles", json=payload, headers=headers)
            assert response.status_code == 403, (payload, response.text)
        own_service = client.post("/api/v2/admin/practitioner-services", headers=headers,
                                  json={**base_service, "location_public_id": str(scenario.location_public_id)})
        # The fixture already assigns this practitioner to this service at the own site (uq_practitioner_services_scope):
        # reaching the unique constraint (409, not 403) proves the site check lets the own site through.
        assert (own_service.status_code, own_service.json()["code"]) == (409, "RESOURCE_CONFLICT"), own_service.text
        own_role = client.post("/api/v2/admin/practitioner-roles", headers=headers,
                               json={**base_role, "location_public_id": str(scenario.location_public_id)})
        assert own_role.status_code == 201, own_role.text
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(PractitionerRole).where(PractitionerRole.code == "C07_QA")) == 1
    # Only the refusals that the old code let through are new denials: the null-site role, the other-site and null-site
    # service. The other-site role was already a 403 and is now audited too: four refusals, four events.
    assert _denials(identity_database, "staff.manage") == before + 4


def test_org_wide_hm_assignments_unchanged(hm_scope, identity_database, runtime_settings) -> None:
    scenario, other = hm_scope
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, ORG_MANAGER)
        response = client.post("/api/v2/admin/practitioner-services", headers=headers,
                               json={"practitioner_public_id": str(scenario.practitioner_public_id),
                                     "service_public_id": str(scenario.service_public_id), "location_public_id": str(other)})
        assert response.status_code == 201, response.text
        role = client.post("/api/v2/admin/practitioner-roles", headers=headers,
                           json={"practitioner_public_id": str(scenario.practitioner_public_id), "code": "C07_ORG"})
        assert role.status_code == 201, role.text


@pytest.mark.parametrize("transition", ["start", "complete"])
def test_hm_encounter_transition_refused_by_permission_gate_with_audit(hm_scope, identity_database, runtime_settings, transition) -> None:
    target = uuid4()
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, SITE_MANAGER)
        before = _denials(identity_database, "encounter.manage")
        response = client.post(f"/api/v2/encounters/{target}/{transition}",
                               headers={**headers, "If-Match": f'"encounter:{target}:1"'})
        assert response.status_code == 403, response.text
    assert _denials(identity_database, "encounter.manage") == before + 1


@pytest.mark.parametrize("days", [0, -1, 366])
def test_longitudinal_invalid_interval_is_validation_error(hm_scope, identity_database, runtime_settings, days) -> None:
    scenario, _other = hm_scope
    start = NOW + timedelta(hours=1)
    payload = {"activation": "SCHEDULED", "patient_public_id": str(scenario.patient_public_id), "practitioner_public_id": str(scenario.practitioner_public_id),
               "valid_from": start.isoformat(), "valid_until": (start + timedelta(days=days)).isoformat(),
               "reason_code": "CONTINUITY_OF_CARE"}
    app = identity_app(runtime_settings)
    with TestClient(app) as client:
        headers = _signed_in(client, SITE_MANAGER)
        response = client.post("/api/v2/care-relationships/longitudinal", json=payload, headers=headers)
        assert response.status_code == 422, response.text
        assert response.json()["code"] == "VALIDATION_ERROR"


def test_hm_entered_in_error_refused_by_permission_gate_with_audit(hm_scope, identity_database, runtime_settings) -> None:
    """RV06-08: the third route through the same _transition gate (with its reason body) is refused by the gate too."""
    target = uuid4()
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _signed_in(client, SITE_MANAGER)
        before = _denials(identity_database, "encounter.manage")
        response = client.post(f"/api/v2/encounters/{target}/entered-in-error", json={"reason_code": "DATA_ENTRY_ERROR"},
                               headers={**headers, "If-Match": f'"encounter:{target}:1"'})
        assert response.status_code == 403, response.text
    assert _denials(identity_database, "encounter.manage") == before + 1


def test_site_scope_denial_audit_row_content(hm_scope, identity_database, runtime_settings) -> None:
    """RV06-07: the ACCESS_DENIED row carries outcome, actor, role, target type and only the two allowlisted keys."""
    from app.v2.identity.models import User
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _signed_in(client, SITE_MANAGER)
        response = client.post("/api/v2/admin/closure-days", json={"closed_date": "2026-09-02", "reason": "QA"}, headers=headers)
        assert response.status_code == 403, response.text
    with identity_database() as db:
        actor = db.scalar(select(User.id).where(User.email == SITE_MANAGER))
        row = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED").order_by(AuditEvent.id.desc())).first()
        assert row.outcome == "DENIED"
        assert row.actor_user_id == actor
        assert row.active_role_code == "HEALTH_MANAGER"
        assert row.target_type == "ClosureDay"
        assert row.target_public_id is None
        assert row.metadata_json == {"permission_code": "organization.manage", "reason_code": "OUT_OF_SCOPE"}


@pytest.mark.parametrize("extra, status", [(timedelta(days=365), 201), (timedelta(days=365, seconds=1), 422)])
def test_longitudinal_interval_boundary_is_365_days(hm_scope, identity_database, runtime_settings, extra, status) -> None:
    """RV06-09: exactly 365 days is accepted (care-relationship-policy.md:41), one second more is a validation error."""
    scenario, _other = hm_scope
    from tests_v2.test_encounters import staff_principal
    staff_principal(identity_database, scenario, "DOCTOR", "c07-boundary-doctor@example.com")   # DEC-C07-03 recipient
    start = NOW + timedelta(hours=1)
    payload = {"activation": "SCHEDULED", "patient_public_id": str(scenario.patient_public_id), "practitioner_public_id": str(scenario.practitioner_public_id),
               "location_public_id": str(scenario.location_public_id),
               "valid_from": start.isoformat(), "valid_until": (start + extra).isoformat(), "reason_code": "CONTINUITY_OF_CARE"}
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _signed_in(client, SITE_MANAGER)
        response = client.post("/api/v2/care-relationships/longitudinal", json=payload, headers=headers)
        assert response.status_code == status, response.text
        if status == 422:
            assert response.json()["code"] == "VALIDATION_ERROR"
