"""C05.1 CS-10 / L2-BL-01: staff report lists identify the patient, the author and the current version.

The list must let a Doctor tell drafts of different patients apart without opening each one, and it must do so
with a bounded number of queries (no per-row lookup) while keeping the MB-14 visibility predicate.
"""
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import event, select

from app.v2.organization.models import Patient, Practitioner, StaffMember
from app.v2.reports.models import Report, ReportVersion
from app.v2.clinical.models import Encounter
from tests_v2.l2_support import longitudinal, nurse, second_doctor
from tests_v2.test_reports_documents import setup_report


def _count_queries(session):
    counter = {"n": 0}

    def before(*_args, **_kwargs):
        counter["n"] += 1

    engine = session.get_bind()
    event.listen(engine, "before_cursor_execute", before)
    return counter, lambda: event.remove(engine, "before_cursor_execute", before)


def test_report_list_items_carry_patient_author_and_current_version(identity_database):
    _, doctor, service, draft = setup_report(identity_database)
    with identity_database() as db:
        patient = db.get(Patient, draft.patient_id)
        staff = db.scalar(select(StaffMember).join(Practitioner, Practitioner.staff_member_id == StaffMember.id)
                          .where(Practitioner.id == draft.author_practitioner_id))
    with identity_database() as db:
        rows, total = service.list(db, doctor, page_size=25, status="DRAFT")
    assert total == 1
    item = rows[0]
    assert item["patient"] == {"public_id": str(patient.public_id), "first_name": patient.first_name,
                               "last_name": patient.last_name, "date_of_birth": patient.date_of_birth.isoformat()}
    assert item["author"] == {"display_name": f"{staff.first_name} {staff.last_name}", "is_self": True}
    assert item["version_no"] == 1


def test_report_list_lookup_cost_does_not_grow_with_the_page(identity_database):
    _, doctor, service, draft = setup_report(identity_database)
    with identity_database.begin() as db:
        for index in range(1, 11):
            timestamp = draft.created_at + timedelta(minutes=index)
            report = Report(organization_id=draft.organization_id, encounter_id=draft.encounter_id,
                            patient_id=draft.patient_id, author_practitioner_id=draft.author_practitioner_id,
                            report_type=draft.report_type, sequence=index + 1, status="FINAL",
                            created_at=timestamp, updated_at=timestamp)
            db.add(report)
            db.flush()
            version = ReportVersion(report_id=report.id, version_no=1, status="FINAL", body="Referto sintetico",
                                    author_practitioner_id=report.author_practitioner_id,
                                    agent_user_id=doctor.user_id, agent_role="DOCTOR", activity="FINALIZE",
                                    occurred_at=timestamp, recorded_at=timestamp, finalized_at=timestamp)
            db.add(version)
            db.flush()
            report.current_version_id = version.id
    with identity_database() as db:
        counter, stop = _count_queries(db)
        try:
            service.list(db, doctor, page_size=1)
            small = counter["n"]
            counter["n"] = 0
            rows, total = service.list(db, doctor, page_size=11)
            large = counter["n"]
        finally:
            stop()
    assert total == 11 and len(rows) == 11
    assert all(row["patient"]["public_id"] and row["version_no"] == 1 for row in rows)
    assert large == small, f"report list issued {large} queries for 11 rows vs {small} for 1 row"


def test_report_list_never_shows_a_colleague_episode_and_flags_a_non_author_reader(identity_database):
    fixture, doctor, service, draft = setup_report(identity_database)
    other, other_practitioner_id = second_doctor(identity_database, fixture, email="other.cs10@example.com",
                                                 code="DOC-CS10", location_id=fixture.location_id)
    longitudinal(identity_database, fixture, other_practitioner_id)
    with identity_database() as db:
        service.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="finalize")
    with identity_database() as db:  # ADR-047: lists stay episode-bound, even with a longitudinal relationship
        rows, total = service.list(db, other, page_size=25)
    assert total == 0 and rows == []
    with identity_database() as db:
        encounter = db.get(Encounter, draft.encounter_id)
    assigned = nurse(identity_database, fixture, encounter, "CLINICAL_RECORD", email="nurse.cs10@example.com", code="NUR-CS10")
    with identity_database() as db:
        rows, total = service.list(db, assigned, page_size=25)
    assert total == 1
    assert rows[0]["author"]["is_self"] is False and rows[0]["author"]["display_name"]
    assert rows[0]["patient"]["public_id"] == str(fixture.patient_public_id)
