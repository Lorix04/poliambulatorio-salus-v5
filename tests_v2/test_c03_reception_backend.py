"""C03 Reception backend corrections (findings C03-F08/F09 check-in window, C03-F11 MB-03 administrative closure,
C03-F22/F23 portal access, C03-F01 session workplace). Synthetic data only, guarded test database."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select, update

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import CareRelationship, Encounter
from app.v2.clinical.service import EncounterService
from app.v2.identity.errors import InvalidStateError
from app.v2.organization.models import Patient
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW, grant_portal_link
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_appointments import book
from tests_v2.test_encounters import phase9_services


def _booked(factory):
    """Book the fixture's first slot (Mon 31 Aug 2026, Europe/Rome) with the clock at NOW (Thu 27 Aug 2026)."""
    fixture = build_scheduling_fixture(factory)
    appointments, relationships, _encounters = phase9_services(FrozenClock(NOW))
    booked = book(factory, fixture, service=appointments).appointment
    return fixture, appointments, relationships, booked


def _check_in_at(factory, fixture, appointments, relationships, booked, instant: datetime):
    clock = FrozenClock(instant)
    appointments.clock = clock
    relationships.clock = clock
    encounters = EncounterService(clock, appointments.audit, appointments, relationships)
    with factory() as db:
        return encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id,
                                   expected_version=booked.version, request_id="c03-check-in")


def _assert_untouched(factory, booked) -> None:
    with factory() as db:
        row = db.get(Appointment, booked.id)
        assert (row.status, row.version) == ("BOOKED", booked.version)
        assert db.scalar(select(func.count()).select_from(Encounter).where(Encounter.appointment_id == booked.id)) == 0
        assert db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.appointment_id == booked.id, CareRelationship.scope == "ACTIVE_CARE")) == 0


def test_check_in_days_before_the_visit_day_is_refused_without_side_effects(identity_database) -> None:
    fixture, appointments, relationships, booked = _booked(identity_database)
    with pytest.raises(InvalidStateError):
        _check_in_at(identity_database, fixture, appointments, relationships, booked, NOW)
    _assert_untouched(identity_database, booked)


@pytest.mark.parametrize(
    ("instant", "allowed"),
    [
        # 30 Aug 23:59 Europe/Rome (CEST, UTC+2): the evening before the visit day
        (datetime(2026, 8, 30, 21, 59, tzinfo=timezone.utc), False),
        # 31 Aug 00:30 Europe/Rome: already the visit day although still 30 Aug in UTC
        (datetime(2026, 8, 30, 22, 30, tzinfo=timezone.utc), True),
        # 31 Aug 23:30 Europe/Rome: late arrival, same visit day
        (datetime(2026, 8, 31, 21, 30, tzinfo=timezone.utc), True),
        # 1 Sep 00:30 Europe/Rome: the day after the visit
        (datetime(2026, 8, 31, 22, 30, tzinfo=timezone.utc), False),
    ],
)
def test_check_in_is_allowed_only_on_the_local_visit_day(identity_database, instant, allowed) -> None:
    fixture, appointments, relationships, booked = _booked(identity_database)
    if allowed:
        appointment, encounter = _check_in_at(identity_database, fixture, appointments, relationships, booked, instant)
        assert appointment.status == "CHECKED_IN" and encounter.status == "PLANNED"
    else:
        with pytest.raises(InvalidStateError):
            _check_in_at(identity_database, fixture, appointments, relationships, booked, instant)
        _assert_untouched(identity_database, booked)


@pytest.mark.parametrize("status", ["DECEASED", "ARCHIVED"])
def test_check_in_of_a_patient_who_is_not_active_is_refused(identity_database, status) -> None:
    fixture, appointments, relationships, booked = _booked(identity_database)
    with identity_database.begin() as db:
        db.execute(update(Patient).where(Patient.id == fixture.patient_id).values(status=status))
    with pytest.raises(InvalidStateError):
        _check_in_at(identity_database, fixture, appointments, relationships, booked,
                     datetime(2026, 8, 31, 5, 30, tzinfo=timezone.utc))
    _assert_untouched(identity_database, booked)


# --- C03-F11 / MB-03 (ADR-043): administrative closure of an appointment whose started visit was invalidated ---

from dataclasses import replace  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.v2.appointments.models import AppointmentHistory, ResourceOccupancy  # noqa: E402
from app.v2.appointments.service import AppointmentService  # noqa: E402
from app.v2.identity.errors import ForbiddenError, PreconditionFailedError, ResourceNotFoundError  # noqa: E402
from app.v2.identity.models import AuditEvent  # noqa: E402
from tests_v2.test_encounters import checked_in  # noqa: E402
from tests_v2.test_f32_projections import ORIGIN, application, login  # noqa: E402

CLOSURE_REASON = "VISITA DA RIPROGRAMMARE"


def _invalidated_after_start(factory):
    """CHECKED_IN appointment whose Encounter was started and then entered in error by the responsible Doctor (ADR-037)."""
    fixture, doctor, appointments, _relationships, encounters, _appointment, encounter = checked_in(factory)
    with factory() as db:
        started = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    with factory() as db:
        _errored, kept = encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=started.version,
                                                     reason_code="WRONG_PATIENT", request_id=None)
    assert kept.status == "CHECKED_IN"
    return fixture, doctor, appointments, encounters, kept


def _close(factory, appointments, principal, row, *, version=None):
    with factory() as db:
        return appointments.close_administratively(db, principal, appointment_public_id=row.public_id,
                                                   expected_version=row.version if version is None else version,
                                                   reason_code=CLOSURE_REASON, request_id="c03-close")


def test_reception_closes_an_invalidated_started_visit_without_reopening_the_slot(identity_database) -> None:
    fixture, _doctor, appointments, _encounters, kept = _invalidated_after_start(identity_database)
    closed = _close(identity_database, appointments, fixture.principal, kept)
    assert (closed.status, closed.version) == ("CHECKED_IN", kept.version + 1)
    with identity_database() as db:
        assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == kept.id)) is True
        history = list(db.scalars(select(AppointmentHistory).where(AppointmentHistory.appointment_id == kept.id)
                                  .order_by(AppointmentHistory.sequence)))
        assert [row.event_code for row in history] == ["BOOKED", "CHECKED_IN", "ADMINISTRATIVELY_CLOSED"]
        last = history[-1]
        assert (last.reason_code, last.sequence, last.actor_user_id) == (CLOSURE_REASON, closed.version, fixture.principal.user_id)
        assert last.before_json["status"] == last.after_json["status"] == "CHECKED_IN"
        audit = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "APPOINTMENT_ADMINISTRATIVELY_CLOSED"))
        assert audit is not None and audit.target_public_id == kept.public_id and audit.outcome == "SUCCESS"
        assert audit.metadata_json == {"reason_code": CLOSURE_REASON}
        assert AppointmentService.administrative_closures(db, [kept.id]) == {kept.id: last.occurred_at}
        assert AppointmentService.reconciliation_issues(db) == []


def test_administrative_closure_is_recorded_once_and_honours_the_version(identity_database) -> None:
    fixture, _doctor, appointments, _encounters, kept = _invalidated_after_start(identity_database)
    with pytest.raises(PreconditionFailedError):
        _close(identity_database, appointments, fixture.principal, kept, version=kept.version + 5)
    closed = _close(identity_database, appointments, fixture.principal, kept)
    with pytest.raises(InvalidStateError):
        _close(identity_database, appointments, fixture.principal, closed)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AppointmentHistory).where(
            AppointmentHistory.appointment_id == kept.id, AppointmentHistory.event_code == "ADMINISTRATIVELY_CLOSED")) == 1


@pytest.mark.parametrize("state", ["booked", "planned_encounter", "fulfilled", "cancelled_before_start"])
def test_administrative_closure_requires_a_checked_in_visit_with_invalidated_access(identity_database, state) -> None:
    fixture, doctor, appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    if state == "booked":
        appointment = book(identity_database, fixture, key="booking-2", service=appointments).appointment
    elif state == "fulfilled":
        with identity_database() as db:
            started = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
        with identity_database() as db:
            _completed, appointment = encounters.complete(db, doctor, public_id=encounter.public_id,
                                                          expected_version=started.version, request_id=None)
    elif state == "cancelled_before_start":
        with identity_database() as db:
            _errored, appointment = encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=1,
                                                                reason_code="WRONG_CHECK_IN", request_id=None)
        assert appointment.status == "CANCELLED"
    with pytest.raises(InvalidStateError):
        _close(identity_database, appointments, fixture.principal, appointment)


@pytest.mark.parametrize("role", ["DOCTOR", "NURSE", "HEALTH_MANAGER", "PATIENT"])
def test_administrative_closure_is_reserved_to_reception(identity_database, role) -> None:
    fixture, _doctor, appointments, _encounters, kept = _invalidated_after_start(identity_database)
    with pytest.raises(ForbiddenError):
        _close(identity_database, appointments, replace(fixture.principal, active_role_code=role), kept)


@pytest.mark.parametrize("scope", ["other_site", "other_organization"])
def test_administrative_closure_outside_the_reception_scope_is_masked(identity_database, scope) -> None:
    fixture, _doctor, appointments, _encounters, kept = _invalidated_after_start(identity_database)
    principal = (replace(fixture.principal, location_id=fixture.location_id + 9999) if scope == "other_site"
                 else replace(fixture.principal, organization_id=fixture.organization_id + 9999, location_id=None))
    with pytest.raises(ResourceNotFoundError):
        _close(identity_database, appointments, principal, kept)


def test_administrative_closure_http_contract_and_projections(identity_database, runtime_settings) -> None:
    fixture, _doctor, _appointments, encounters, kept = _invalidated_after_start(identity_database)
    path = f"/api/v2/appointments/{kept.public_id}"
    with TestClient(application(runtime_settings, encounters.clock)) as client:
        context = login(client, "reception.scheduling@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        before = client.get(path)
        assert before.status_code == 200
        assert before.json()["data"]["clinical_access_invalidated"] is True
        assert before.json()["data"]["administratively_closed_at"] is None
        body = {"reason_code": CLOSURE_REASON}
        assert client.post(path + "/administrative-closure", headers=headers, json=body).status_code == 428
        stale = f'"appointment:{kept.public_id}:{kept.version + 3}"'
        assert client.post(path + "/administrative-closure", headers={**headers, "If-Match": stale}, json=body).status_code == 412
        assert client.post(path + "/administrative-closure", headers={**headers, "If-Match": before.headers["ETag"]},
                           json={"reason_code": ""}).status_code == 422
        closed = client.post(path + "/administrative-closure", headers={**headers, "If-Match": before.headers["ETag"]}, json=body)
        assert closed.status_code == 200, closed.text
        data = closed.json()["data"]
        assert data["status"] == "CHECKED_IN" and data["clinical_access_invalidated"] is True
        assert data["administratively_closed_at"] is not None
        assert closed.headers["ETag"] == f'"appointment:{kept.public_id}:{kept.version + 1}"'
        again = client.post(path + "/administrative-closure", headers={**headers, "If-Match": closed.headers["ETag"]}, json=body)
        assert again.status_code == 409 and again.json()["code"] == "INVALID_STATE_TRANSITION"
        agenda = client.get("/api/v2/appointments/agenda", params={"local_date": "2026-08-31"})
        assert agenda.status_code == 200
        rows = [row for row in agenda.json()["items"] if row["public_id"] == str(kept.public_id)]
        assert len(rows) == 1 and rows[0]["administratively_closed_at"] == data["administratively_closed_at"]
        listed = client.get("/api/v2/appointments", params={"local_date": "2026-08-31"})
        rows = [row for row in listed.json()["items"] if row["public_id"] == str(kept.public_id)]
        assert len(rows) == 1 and rows[0]["administratively_closed_at"] == data["administratively_closed_at"]
    with TestClient(application(runtime_settings, encounters.clock)) as doctor_client:
        doctor_context = login(doctor_client, "doctor.encounter@example.com")
        denied = doctor_client.post(path + "/administrative-closure",
                                    headers={**ORIGIN, "X-CSRF-Token": doctor_context["csrf_token"],
                                             "If-Match": closed.headers["ETag"]}, json=body)
        assert denied.status_code in {403, 404}


def test_patient_reads_a_closed_visit_without_the_administrative_closure_field(identity_database, runtime_settings) -> None:
    """ADR-043 D3: the closure is a Reception administrative fact; the Patient DTOs stay as before (no new field)."""
    from app.v2.patients.models import PatientAccountLink
    from tests_v2.identity_support import create_user as create_account
    fixture, _doctor, appointments, encounters, kept = _invalidated_after_start(identity_database)
    _close(identity_database, appointments, fixture.principal, kept)
    user_id = create_account(identity_database, email="closure.patient@example.com")
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=user_id, status="ACTIVE", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW))
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = fixture.organization_id
    with TestClient(application(runtime_settings, encounters.clock)) as client:
        login(client, "closure.patient@example.com", "PATIENT")
        detail = client.get(f"/api/v2/appointments/{kept.public_id}")
        assert detail.status_code == 200, detail.text
        assert "administratively_closed_at" not in detail.json()["data"]
        listed = client.get("/api/v2/appointments")
        assert listed.status_code == 200, listed.text
        rows = [row for row in listed.json()["items"] if row["public_id"] == str(kept.public_id)]
        assert len(rows) == 1 and "administratively_closed_at" not in rows[0]


# --- C03-F23 (revoke a pending invitation) and C03-F22 (portal access state on the patient detail) ---

from datetime import timedelta  # noqa: E402

from app.v2.identity.delivery import InMemoryIdentityDelivery  # noqa: E402
from app.v2.identity.models import Invitation  # noqa: E402
from app.v2.patients.models import PatientAccountLink  # noqa: E402
from tests_v2.identity_support import PASSWORD  # noqa: E402
from tests_v2.test_patient_portal import _app as portal_app, _login as portal_login, _prepare as portal_prepare  # noqa: E402


def _reception_headers(client):
    context = portal_login(client, "reception.scheduling@example.com")
    return {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}


def _portal_access(client, fixture):
    response = client.get(f"/api/v2/patients/{fixture.patient_public_id}")
    assert response.status_code == 200, response.text
    return response.json()["data"]["portal_access"]


def test_reception_withdraws_a_pending_portal_invitation(identity_database, runtime_settings) -> None:
    fixture = portal_prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = portal_app(runtime_settings, delivery)
    with TestClient(application) as reception:
        headers = _reception_headers(reception)
        base = f"/api/v2/patients/{fixture.patient_public_id}"
        assert reception.post(base + "/portal-invitations", headers=headers, json={"reason_code": "PORTAL_REQUEST"}).status_code == 202
        revoked = reception.post(base + "/portal-link/revoke", headers=headers, json={"reason_code": "WRONG_EMAIL"})
        assert revoked.status_code == 200, revoked.text
        assert revoked.json()["data"]["status"] == "REVOKED"
    with identity_database() as db:
        link = db.scalar(select(PatientAccountLink))
        assert (link.status, link.user_id, link.revoked_by) == ("REVOKED", None, fixture.principal.user_id)
        assert link.revoked_at is not None
        statuses = list(db.scalars(select(Invitation.status).where(Invitation.purpose == "PATIENT_PORTAL")))
        assert statuses == ["REVOKED"]
        audit = db.scalar(select(AuditEvent).where(AuditEvent.event_code == "PATIENT_ACCOUNT_LINK_REVOKED"))
        assert audit is not None and audit.metadata_json == {"reason_code": "WRONG_EMAIL"}
    with TestClient(application) as anonymous:
        activation = anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                                    json={"token": delivery.deliveries[-1].token, "new_password": PASSWORD})
        assert activation.status_code == 400
    with TestClient(application) as reception:
        headers = _reception_headers(reception)
        again = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-invitations", headers=headers,
                               json={"reason_code": "CORRECTED_EMAIL"})
        assert again.status_code == 202
        missing = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke", headers=headers,
                                 json={"reason_code": "WITHDRAWN"})
        assert missing.status_code == 200
        nothing = reception.post(f"/api/v2/patients/{fixture.patient_public_id}/portal-link/revoke", headers=headers,
                                 json={"reason_code": "WITHDRAWN"})
        assert nothing.status_code == 404
    with identity_database() as db:
        assert [row.status for row in db.scalars(select(PatientAccountLink).order_by(PatientAccountLink.id))] == ["REVOKED", "REVOKED"]


def test_withdrawing_a_pending_invitation_locks_in_the_activation_order(identity_database, runtime_settings) -> None:
    """C03 review R10: activation locks invitation -> link -> patient. Withdrawal must take the same order, otherwise a
    withdrawal racing an activation of the same invitation can deadlock."""
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    fixture = portal_prepare(identity_database)
    application = portal_app(runtime_settings, InMemoryIdentityDelivery())
    locks: list[str] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "FOR UPDATE" in statement:
            locks.append(statement)

    with TestClient(application) as reception:
        headers = _reception_headers(reception)
        base = f"/api/v2/patients/{fixture.patient_public_id}"
        assert reception.post(base + "/portal-invitations", headers=headers, json={"reason_code": "PORTAL_REQUEST"}).status_code == 202
        event.listen(Engine, "before_cursor_execute", capture)
        try:
            revoked = reception.post(base + "/portal-link/revoke", headers=headers, json={"reason_code": "WRONG_EMAIL"})
        finally:
            event.remove(Engine, "before_cursor_execute", capture)
        assert revoked.status_code == 200, revoked.text
    first_invitation = next(index for index, sql in enumerate(locks) if "FROM invitations" in sql)
    first_link = next(index for index, sql in enumerate(locks) if "FROM patient_account_links" in sql)
    assert first_invitation < first_link


def test_patient_detail_exposes_the_portal_access_state(identity_database, runtime_settings) -> None:
    # C04.3 R1 (adaptation A8): portal_access gained relink_pending; every original key and value is still asserted.
    fixture = portal_prepare(identity_database)
    delivery = InMemoryIdentityDelivery()
    application = portal_app(runtime_settings, delivery)
    base = f"/api/v2/patients/{fixture.patient_public_id}"
    with TestClient(application) as reception:
        headers = _reception_headers(reception)
        assert _portal_access(reception, fixture) == {"status": "NONE", "invitation_expires_at": None, "relink_available": False, "relink_pending": False}
        assert reception.post(base + "/portal-invitations", headers=headers, json={"reason_code": "PORTAL_REQUEST"}).status_code == 202
        assert _portal_access(reception, fixture) == {"status": "INVITED",
                                                      "invitation_expires_at": (NOW + timedelta(hours=24)).isoformat(), "relink_available": False, "relink_pending": False}
        listed = reception.get("/api/v2/patients", params={"q": "Paziente"})
        assert listed.status_code == 200 and all("portal_access" not in row for row in listed.json()["items"])
    with TestClient(portal_app(runtime_settings, delivery, FrozenClock(NOW + timedelta(hours=25)))) as later:
        _reception_headers(later)
        assert _portal_access(later, fixture) == {"status": "INVITATION_EXPIRED",
                                                  "invitation_expires_at": (NOW + timedelta(hours=24)).isoformat(), "relink_available": False, "relink_pending": False}
    with TestClient(application) as anonymous:
        assert anonymous.post("/api/v2/auth/invitations/activate", headers=ORIGIN,
                              json={"token": delivery.deliveries[-1].token, "new_password": PASSWORD}).status_code == 204
    with TestClient(application) as reception:
        headers = _reception_headers(reception)
        assert _portal_access(reception, fixture) == {"status": "ACTIVE", "invitation_expires_at": None, "relink_available": False, "relink_pending": False}
        assert reception.post(base + "/portal-link/revoke", headers=headers, json={"reason_code": "REQUESTED"}).status_code == 200
        assert _portal_access(reception, fixture) == {"status": "REVOKED", "invitation_expires_at": None, "relink_available": True, "relink_pending": False}


# --- C03-F01: operator workplace context in GET /auth/session (staff roles, MFA satisfied only) ---

from app.v2.identity.models import UserRole  # noqa: E402
from app.v2.organization.models import Location, Organization, StaffMember  # noqa: E402
from tests_v2.identity_support import create_user  # noqa: E402


def test_session_exposes_the_staff_workplace_context(identity_database, runtime_settings) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database() as db:
        organization_name = db.get(Organization, fixture.organization_id).name
        location_name = db.get(Location, fixture.location_id).name
    application = application_for_session(runtime_settings)
    with TestClient(application) as client:
        data = login(client, "reception.scheduling@example.com")
        assert data["workplace"] == {"display_name": None, "organization_name": organization_name,
                                     "location_name": location_name}
    with identity_database.begin() as db:
        db.add(StaffMember(organization_id=fixture.organization_id, user_id=fixture.principal.user_id, employee_code="REC-C03",
                           first_name="Nora", last_name="Bianchi", email="reception.scheduling@example.com",
                           status="ACTIVE", created_at=NOW, updated_at=NOW))
        db.execute(update(UserRole).where(UserRole.user_id == fixture.principal.user_id).values(location_id=None))
    with TestClient(application) as client:
        data = login(client, "reception.scheduling@example.com")
        assert data["workplace"] == {"display_name": "Nora Bianchi", "organization_name": organization_name,
                                     "location_name": None}


def test_session_workplace_is_absent_before_mfa_and_for_patients(identity_database, runtime_settings) -> None:
    build_scheduling_fixture(identity_database)
    grant_portal_link(identity_database, create_user(identity_database, email="workplace.patient@example.com", roles=("PATIENT",)))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    application = application_for_session(runtime_settings)
    with TestClient(application) as client:
        pending = client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": "reception.scheduling@example.com", "password": PASSWORD, "account_context": "STAFF"})
        assert pending.status_code == 200 and pending.json()["data"]["mfa_state"] != "SATISFIED"
        assert "workplace" not in pending.json()["data"]
        session = client.get("/api/v2/auth/session")
        assert session.status_code == 200 and "workplace" not in session.json()["data"]
    with TestClient(application) as client:
        data = login(client, "workplace.patient@example.com", "PATIENT")
        assert "workplace" not in data


def application_for_session(settings):
    return application(settings, FrozenClock(NOW))
