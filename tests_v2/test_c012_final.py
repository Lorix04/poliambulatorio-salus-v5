"""C01.2 final: appointment coherence after encounter invalidation, clinical projections of invalidated
encounters, correction chains, allergies needing verification, invalidated-report access and races (ADR-037)."""

from __future__ import annotations

import threading
import time
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from app.v2.appointments.models import Appointment, ResourceOccupancy
from app.v2.clinical.models import Encounter, EncounterParticipant, Observation
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.organization.models import ClinicalCode, StaffMember
from app.v2.reports.models import Report
from app.v2.reports.service import ReportService
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import book, first_slot_or_none
from tests_v2.test_encounters import checked_in, staff_principal

REJECTED = (InvalidStateError, PreconditionFailedError, ResourceNotFoundError, ForbiddenError)


def _codes(factory, fixture):
    with factory.begin() as db:
        hr = ClinicalCode(organization_id=fixture.organization_id, category="OBSERVATION", system="urn:salus:demo", code="HR-C012",
                          version_label="1", display="Heart rate", status="ACTIVE", created_at=NOW, updated_at=NOW)
        pen = ClinicalCode(organization_id=fixture.organization_id, category="ALLERGY", system="urn:salus:demo", code="PEN-C012",
                           version_label="1", display="Penicillin", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([hr, pen]); db.flush()
        return hr.public_id, pen.public_id


def _started(factory):
    fixture, doctor, appointments, relationships, encounters, appointment, encounter = checked_in(factory)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read"})
    with factory() as db:
        encounter = encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    clinical = ClinicalRecordService(encounters.clock, encounters.audit, encounters, relationships)
    return fixture, doctor, appointments, relationships, encounters, clinical, appointment, encounter


def _second_encounter(factory, fixture, doctor, appointments, encounters):
    booked = book(factory, fixture, key="booking-c012-2", service=appointments).appointment
    with factory() as db:
        _appointment, encounter = encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id,
                                                      expected_version=booked.version, request_id=None)
    with factory() as db:
        return encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)


def _observe(factory, clinical, doctor, encounter, code, value, minutes, status="FINAL"):
    with factory() as db:
        return clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code,
                                           value_type="QUANTITY", value_numeric=Decimal(value), unit_code="/min",
                                           effective_at=NOW - timedelta(minutes=minutes), status=status, request_id=None)


def _eie(factory, encounters, doctor, encounter):
    with factory() as db:
        current = db.get(Encounter, encounter.id).version
    with factory() as db:
        return encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=current,
                                           reason_code="WRONG_PATIENT", request_id=None)


# ---------------------------------------------------------------- 1. appointment coherence
def test_invalidating_a_started_encounter_keeps_the_appointment_slot_and_history(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, encounters, _clinical, appointment, encounter = _started(identity_database)
    with identity_database() as db:
        booked_start = db.get(Appointment, appointment.id).starts_at
    _errored, updated = _eie(identity_database, encounters, doctor, encounter)
    assert updated.status == "CHECKED_IN"  # started visit: not an annulment before delivery
    with identity_database() as db:
        assert db.get(Appointment, appointment.id).status == "CHECKED_IN"
        assert db.scalar(select(ResourceOccupancy.active).where(ResourceOccupancy.appointment_id == appointment.id)) is True
        history = db.execute(text("select event_code from appointment_history where appointment_id=:a order by sequence"), {"a": appointment.id}).scalars().all()
        assert history == ["BOOKED", "CHECKED_IN"]  # administrative chronology unchanged
    offered = first_slot_or_none(identity_database, fixture)
    assert offered is None or offered.starts_at != booked_start  # no new availability, no double booking


def test_invalidating_a_never_started_encounter_still_cancels_the_appointment(identity_database) -> None:
    _fixture, doctor, _appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:
        _errored, updated = encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=1,
                                                        reason_code="WRONG_CHECK_IN", request_id=None)
    assert updated.status == "CANCELLED"


def test_appointment_projection_flags_an_invalidated_clinical_access(identity_database) -> None:
    from app.v2.appointments.api import _clinical_access_invalidated

    _fixture, doctor, _appointments, _relationships, encounters, _clinical, appointment, encounter = _started(identity_database)
    with identity_database() as db:
        assert _clinical_access_invalidated(db, [appointment.id]) == set()
    _eie(identity_database, encounters, doctor, encounter)
    with identity_database() as db:
        assert _clinical_access_invalidated(db, [appointment.id]) == {appointment.id}


# ---------------------------------------------------------------- 2. observations and allergies of invalidated encounters
def test_observations_of_an_invalidated_encounter_stay_in_history_but_leave_current_projections(identity_database) -> None:
    fixture, doctor, appointments, _relationships, encounters, clinical, _appointment, first = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    wrong = _observe(identity_database, clinical, doctor, first, hr, "180", 20)
    _eie(identity_database, encounters, doctor, first)
    second = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    valid = _observe(identity_database, clinical, doctor, second, hr, "72", 5)
    with identity_database() as db:
        items = {i["public_id"]: i for i in clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]}
    assert items[str(wrong.public_id)]["status"] == "FINAL"  # nothing deleted or rewritten
    assert items[str(wrong.public_id)]["encounter_invalidated"] is True
    assert items[str(wrong.public_id)]["is_current"] is False
    assert items[str(valid.public_id)]["encounter_invalidated"] is False and items[str(valid.public_id)]["is_current"] is True


def test_allergy_recorded_only_in_an_invalidated_encounter_requires_verification(identity_database) -> None:
    fixture, doctor, appointments, _relationships, encounters, clinical, _appointment, first = _started(identity_database)
    _hr, pen = _codes(identity_database, fixture)
    with identity_database.begin() as db:
        other = ClinicalCode(organization_id=fixture.organization_id, category="ALLERGY", system="urn:salus:demo", code="LAT-C012",
                             version_label="1", display="Latex", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other); db.flush(); latex = other.public_id
    with identity_database() as db:
        only_in_invalid = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=first.public_id, clinical_code_public_id=pen,
                                                    payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None)
    _eie(identity_database, encounters, doctor, first)
    second = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    with identity_database() as db:
        valid = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=second.public_id, clinical_code_public_id=latex,
                                          payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None)
    with identity_database() as db:
        allergies = {a["public_id"]: a for a in clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["allergies"]}
    row = allergies[str(only_in_invalid.public_id)]
    assert row["status"] == "ACTIVE"  # still visible, not hidden
    assert row["source_encounter_invalidated"] is True and row["verification_required"] is True
    assert allergies[str(valid.public_id)]["source_encounter_invalidated"] is False
    assert allergies[str(valid.public_id)]["verification_required"] is False  # validly recorded allergy stays confirmed


# ---------------------------------------------------------------- 3. correction chains
def test_correction_chain_original_correction_invalidation_and_new_registration(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, _encounters, clinical, _appointment, encounter = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    original = _observe(identity_database, clinical, doctor, encounter, hr, "999", 30)
    with identity_database() as db:
        correction = clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                                  value_type="QUANTITY", value_numeric=Decimal("99"), unit_code="/min", request_id=None)
    with identity_database() as db, pytest.raises(InvalidStateError):  # second correction of the same original
        clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=2, reason_code="TRANSCRIPTION",
                                     value_type="QUANTITY", value_numeric=Decimal("98"), unit_code="/min", request_id=None)
    with identity_database() as db:
        clinical.enter_observation_in_error(db, doctor, public_id=correction.public_id, expected_version=1, reason_code="WRONG_PATIENT", request_id=None)
    with identity_database() as db:
        items = {i["public_id"]: i for i in clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]}
    assert items[str(original.public_id)]["is_current"] is False  # not silently restored
    assert items[str(original.public_id)]["superseded_by_public_id"] == str(correction.public_id)
    assert items[str(correction.public_id)]["status"] == "ENTERED_IN_ERROR" and items[str(correction.public_id)]["is_current"] is False
    assert len(items) == 2  # the whole chain is preserved
    fresh = _observe(identity_database, clinical, doctor, encounter, hr, "71", 1)
    with identity_database() as db:
        items = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]
    assert [i["public_id"] for i in items if i["is_current"]] == [str(fresh.public_id)]
    assert [i["public_id"] for i in items] == [str(fresh.public_id), str(correction.public_id), str(original.public_id)]


def test_multiple_corrections_form_one_chain_with_a_single_current_value(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, _encounters, clinical, _appointment, encounter = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    original = _observe(identity_database, clinical, doctor, encounter, hr, "60", 30)
    with identity_database() as db:
        first = clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                             value_type="QUANTITY", value_numeric=Decimal("61"), unit_code="/min", request_id=None)
    with identity_database() as db:
        second = clinical.correct_observation(db, doctor, public_id=first.public_id, expected_version=1, reason_code="TRANSCRIPTION",
                                              value_type="QUANTITY", value_numeric=Decimal("62"), unit_code="/min", request_id=None)
    with identity_database() as db:
        items = clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"]
    by_id = {i["public_id"]: i for i in items}
    assert [i["public_id"] for i in items if i["is_current"]] == [str(second.public_id)]
    assert by_id[str(second.public_id)]["replaces_public_id"] == str(first.public_id)
    assert by_id[str(first.public_id)]["replaces_public_id"] == str(original.public_id)
    assert [i["public_id"] for i in items] == [str(second.public_id), str(first.public_id), str(original.public_id)]


def test_observation_chains_are_isolated_between_patients_sites_and_organizations(identity_database) -> None:
    fixture, doctor, _appointments, _relationships, _encounters, clinical, _appointment, encounter = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    _observe(identity_database, clinical, doctor, encounter, hr, "70", 5)
    other_site = replace(doctor, location_id=doctor.location_id + 9999)
    other_org = replace(doctor, organization_id=doctor.organization_id + 9999, location_id=None)
    for outsider in (other_site, other_org):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            clinical.dossier(db, outsider, fixture.patient_public_id, request_id=None)
    from datetime import date
    from app.v2.organization.models import Organization, Patient
    with identity_database.begin() as db:  # same-organization patient without relationship, and a patient of another organization
        same_org = Patient(organization_id=fixture.organization_id, first_name="Altro", last_name="Paziente", date_of_birth=date(1980, 1, 1),
                           status="ACTIVE", created_at=NOW, updated_at=NOW)
        org = Organization(code="C012-OTHER", name="Other C012", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([same_org, org]); db.flush()
        foreign = Patient(organization_id=org.id, first_name="Estero", last_name="Paziente", date_of_birth=date(1980, 1, 1),
                          status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign); db.flush()
        targets = (same_org.public_id, foreign.public_id)
    for patient_public_id in targets:
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            clinical.dossier(db, doctor, patient_public_id, request_id=None)


# ---------------------------------------------------------------- 5. invalidated reports and administrative roles
@pytest.mark.parametrize("role", ["RECEPTION", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN"])
def test_administrative_roles_cannot_read_an_invalidated_report(identity_database, role) -> None:
    fixture, doctor, _appointments, relationships, encounters, _clinical, _appointment, encounter = _started(identity_database)
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    with identity_database() as db:
        report = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Synthetic", request_id=None)
    with identity_database() as db:
        report = reports.mutate(db, doctor, public_id=report.public_id, expected_version=report.version, action="finalize")
    with identity_database() as db:
        report = reports.mutate(db, doctor, public_id=report.public_id, expected_version=report.version, action="entered-in-error", reason_code="WRONG_PATIENT")
    admin = replace(fixture.principal, active_role_code=role, permissions=frozenset({"report.read", "document.read"}))
    with identity_database() as db, pytest.raises(REJECTED):
        reports.authorized(db, admin, report.public_id)
    with identity_database() as db:
        assert reports.authorized(db, doctor, report.public_id).status == "ENTERED_IN_ERROR"  # authorized clinician keeps history


def test_new_report_after_an_invalidated_one_has_its_own_identity(identity_database) -> None:
    _fixture, doctor, _appointments, relationships, encounters, _clinical, _appointment, encounter = _started(identity_database)
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    with identity_database() as db:
        old = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="VISIT_REPORT", body="Prima versione", request_id=None)
    with identity_database() as db:
        old = reports.mutate(db, doctor, public_id=old.public_id, expected_version=old.version, action="finalize")
    with identity_database() as db:
        old = reports.mutate(db, doctor, public_id=old.public_id, expected_version=old.version, action="entered-in-error", reason_code="WRONG_PATIENT")
    with identity_database() as db:
        new = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="VISIT_REPORT", body="Nuovo referto", request_id=None)
    assert new.public_id != old.public_id and new.sequence == old.sequence + 1 and new.encounter_id == old.encounter_id
    with identity_database() as db:
        assert db.get(Report, old.id).status == "ENTERED_IN_ERROR"  # not overwritten
        codes = db.execute(text("select event_code from audit_events where target_public_id=:r order by id"), {"r": old.public_id}).scalars().all()
    assert "REPORT_ENTERED_IN_ERROR" in codes


# ---------------------------------------------------------------- 6. races (deterministic interleavings)
def _pause_after_encounter_lock(monkeypatch, encounters):
    locked, release = threading.Event(), threading.Event()
    original = encounters._has_finalized_report

    def paused(db, encounter_id):
        locked.set()
        release.wait(10)
        return original(db, encounter_id)

    monkeypatch.setattr(encounters, "_has_finalized_report", paused)
    return locked, release


def _run(results, key, factory, action):
    try:
        with factory() as db:
            action(db)
        results[key] = "ok"
    except REJECTED as exc:
        results[key] = type(exc).__name__
    except Exception as exc:  # noqa: BLE001 - any database error (deadlock) must be visible to the assertion
        results[key] = f"ERROR:{type(exc).__name__}:{exc}"[:200]


def _race(first, second, locked, release, settle=1.5):
    t1 = threading.Thread(target=first); t1.start()
    assert locked.wait(10)
    t2 = threading.Thread(target=second); t2.start()
    time.sleep(settle)  # let the second transaction block on the encounter lock (deadlock_timeout is 1 s)
    release.set()
    t1.join(20); t2.join(20)


def test_end_participation_racing_with_invalidation_does_not_deadlock(identity_database, monkeypatch) -> None:
    fixture, doctor, _appointments, _relationships, encounters, clinical, _appointment, encounter = _started(identity_database)
    nurse = staff_principal(identity_database, fixture, "NURSE", "nurse.race.c012@example.com")
    with identity_database() as db:
        staff_id = db.scalar(select(StaffMember.id).where(StaffMember.user_id == nurse.user_id))
        participant = EncounterParticipant(encounter_id=encounter.id, staff_member_id=staff_id, role_code="NURSE", task_scope="VITAL_SIGNS",
                                           status="ACTIVE", started_at=NOW, version=1)
        db.add(participant); db.commit()
        participant_public_id = participant.public_id
    locked, release = _pause_after_encounter_lock(monkeypatch, encounters)
    results = {}
    _race(lambda: _run(results, "eie", identity_database, lambda db: encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="WRONG_PATIENT", request_id=None)),
          lambda: _run(results, "end", identity_database, lambda db: clinical.end_participation(db, doctor, participant_public_id=participant_public_id, expected_version=1, request_id=None)),
          locked, release)
    assert not any(str(v).startswith("ERROR") for v in results.values()), results
    assert results["eie"] == "ok"
    with identity_database() as db:
        assert db.scalar(select(EncounterParticipant.status).where(EncounterParticipant.public_id == participant_public_id)) == "ENDED"


@pytest.mark.parametrize("winner", ["invalidation", "finalization"])
def test_invalidation_racing_with_finalization_has_one_consistent_outcome(identity_database, monkeypatch, winner) -> None:
    _fixture, doctor, _appointments, relationships, encounters, _clinical, _appointment, encounter = _started(identity_database)
    reports = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    with identity_database() as db:
        draft = reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Synthetic", request_id=None)
    results = {}
    eie = lambda: _run(results, "eie", identity_database, lambda db: encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="WRONG_PATIENT", request_id=None))  # noqa: E731
    fin = lambda: _run(results, "finalize", identity_database, lambda db: reports.mutate(db, doctor, public_id=draft.public_id, expected_version=draft.version, action="finalize"))  # noqa: E731
    if winner == "invalidation":
        locked, release = _pause_after_encounter_lock(monkeypatch, encounters)
        _race(eie, fin, locked, release)
    else:
        locked, release = threading.Event(), threading.Event()
        original = reports._audit

        def paused(*args, **kwargs):
            locked.set(); release.wait(10)
            return original(*args, **kwargs)
        monkeypatch.setattr(reports, "_audit", paused)
        _race(fin, eie, locked, release)
    assert not any(str(v).startswith("ERROR") for v in results.values()), results
    with identity_database() as db:
        state = (db.get(Encounter, encounter.id).status, db.get(Report, draft.id).status)
    assert state == (("ENTERED_IN_ERROR", "DRAFT") if winner == "invalidation" else ("IN_PROGRESS", "FINAL")), (state, results)


@pytest.mark.parametrize("winner", ["invalidation", "observation"])
def test_invalidation_racing_with_observation_recording(identity_database, monkeypatch, winner) -> None:
    fixture, doctor, _appointments, _relationships, encounters, clinical, _appointment, encounter = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    results = {}
    eie = lambda: _run(results, "eie", identity_database, lambda db: encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=encounter.version, reason_code="WRONG_PATIENT", request_id=None))  # noqa: E731
    obs = lambda: _run(results, "obs", identity_database, lambda db: clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=hr, value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", status="FINAL", request_id=None))  # noqa: E731
    if winner == "invalidation":
        locked, release = _pause_after_encounter_lock(monkeypatch, encounters)
        _race(eie, obs, locked, release)
    else:
        locked, release = threading.Event(), threading.Event()
        original = clinical._audit

        def paused(*args, **kwargs):
            locked.set(); release.wait(10)
            return original(*args, **kwargs)
        monkeypatch.setattr(clinical, "_audit", paused)
        _race(obs, eie, locked, release)
    assert not any(str(v).startswith("ERROR") for v in results.values()), results
    assert results["eie"] == "ok"
    with identity_database() as db:
        count = db.scalar(select(func.count()).select_from(text("observations")).where(text("encounter_id=:e")).params(e=encounter.id))
    if winner == "invalidation":
        assert results["obs"] != "ok" and count == 0
    else:
        assert results["obs"] == "ok" and count == 1
        monkeypatch.undo()
        with identity_database() as db:
            row = db.execute(text("select o.public_id from observations o where o.encounter_id=:e"), {"e": encounter.id}).scalar_one()
        with identity_database() as db:
            item = ClinicalRecordService.observation_dict(db.scalar(select(Observation).where(Observation.public_id == row)), db)
        assert item["encounter_invalidated"] is True and item["is_current"] is False


def test_same_allergen_cannot_be_rerecorded_while_the_unverified_statement_is_active(identity_database) -> None:
    """Documents the deferred residual (ADR-037 'Rinvii'): uq_allergies_active_coded_item blocks a second active record."""
    from sqlalchemy.exc import IntegrityError

    fixture, doctor, appointments, _relationships, encounters, clinical, _appointment, first = _started(identity_database)
    _hr, pen = _codes(identity_database, fixture)
    with identity_database() as db:
        clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=first.public_id, clinical_code_public_id=pen,
                                  payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None)
    _eie(identity_database, encounters, doctor, first)
    second = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    with identity_database() as db, pytest.raises(IntegrityError):
        clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=second.public_id, clinical_code_public_id=pen,
                                  payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None)


def test_appointment_detail_flags_only_a_checked_in_appointment(identity_database) -> None:
    from app.v2.appointments.api import _detail

    fixture, doctor, appointments, _relationships, encounters, appointment, encounter = checked_in(identity_database)
    with identity_database() as db:  # never-started encounter: the appointment is cancelled, not "invalidated visit"
        encounters.entered_in_error(db, doctor, public_id=encounter.public_id, expected_version=1, reason_code="WRONG_CHECK_IN", request_id=None)
    with identity_database() as db:
        row = db.get(Appointment, appointment.id)
        assert row.status == "CANCELLED"
        assert _detail(db, row, fixture.principal, appointments)["clinical_access_invalidated"] is False
