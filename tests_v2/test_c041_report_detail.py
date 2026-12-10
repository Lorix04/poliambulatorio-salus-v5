"""C04.1 F60 + F49: the Patient report detail names the real service and carries the patient's own identity.

F60: `service_name` is the booked service (encounter -> appointment -> healthcare service), not a label derived from the
report type. F49: the report paper shows the patient's name and date of birth from the report read itself, so the page
no longer needs `GET /patients/me` (a second identity read that wrote a PATIENT_RECORD_READ «Tu» entry on every report
view). Both fields only in the PATIENT branch; the operators' reads are unchanged. Synthetic data only.
"""

from __future__ import annotations

from dataclasses import replace

from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import Encounter
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import HealthcareService, Patient
from app.v2.patients.models import PatientAccountLink
from tests_v2.identity_support import NOW
from tests_v2.l2_support import role_permissions
from tests_v2.test_reports_documents import change, setup_report


def _patient(factory, fixture):
    with factory.begin() as db:
        if db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.patient_id == fixture.patient_id)) is None:
            db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=fixture.principal.user_id, status="ACTIVE",
                                      created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
    return replace(fixture.principal, active_role_code="PATIENT", permissions=role_permissions(factory, "PATIENT") | {"report.read"})


def _expected(factory):
    with factory() as db:
        encounter = db.scalar(select(Encounter).where(Encounter.id == db.scalar(
            select(Encounter.id).join(Appointment, Appointment.id == Encounter.appointment_id).limit(1))))
        service = db.scalar(select(HealthcareService.name).join(Appointment, Appointment.healthcare_service_id == HealthcareService.id)
                            .where(Appointment.id == encounter.appointment_id))
        patient = db.get(Patient, encounter.patient_id)
        return service, {"first_name": patient.first_name, "last_name": patient.last_name,
                         "date_of_birth": patient.date_of_birth.isoformat()}


def test_the_patient_reads_the_real_service_and_the_own_identity_without_a_record_read(identity_database):
    fixture, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    patient = _patient(identity_database, fixture)
    service_name, identity = _expected(identity_database)
    with identity_database() as db:
        before = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PATIENT_RECORD_READ"))
    with identity_database() as db:
        result = reports.read(db, patient, row.public_id)
    assert result["service_name"] == service_name
    assert result["patient"] == identity
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "PATIENT_RECORD_READ")) == before  # only REPORT_READ is written


def test_the_operators_read_is_unchanged(identity_database):
    _, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    with identity_database() as db:
        result = reports.read(db, doctor, row.public_id)
    assert "patient" not in result and "service_name" not in result


def test_an_invalidated_report_still_names_the_service_but_no_content(identity_database):
    fixture, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    row = change(identity_database, reports, doctor, row, "entered-in-error", reason_code="WRONG_REPORT")
    patient = _patient(identity_database, fixture)
    with identity_database() as db:
        result = reports.read(db, patient, row.public_id)
    assert result.get("invalidated") is True and "versions" not in result
    assert result["service_name"]


def test_the_patient_list_names_the_service_with_one_lookup(identity_database):
    fixture, doctor, reports, row = setup_report(identity_database)
    change(identity_database, reports, doctor, row, "finalize")
    patient = _patient(identity_database, fixture)
    service_name, _ = _expected(identity_database)
    with identity_database() as db:
        items, total = reports.list(db, patient)
    assert total == 1 and items[0]["service_name"] == service_name
    assert "patient" not in items[0]  # the list carries no identity
    with identity_database() as db:
        staff_items, _ = reports.list(db, doctor)
    assert all("service_name" not in item for item in staff_items)
