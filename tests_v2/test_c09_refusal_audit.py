"""C09 (audit-policy.md «Un denial è ACCESS_DENIED»): every refused operation on clinical data, reports, documents, operation
tokens, patients and governed resources writes exactly one ACCESS_DENIED, in its own transaction after the rollback, with
constant metadata and the requested identifier only; the public answer does not change because of the event.

What is NOT a denial stays without event: invalid data, stale versions, state conflicts, unknown catalogue entries, replays of a
consumed key, a nurse who cannot be assigned. Two tables drive the file: they are the source of C09_AUDIT_COVERAGE_MATRIX.csv."""
from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, update

from app.v2.clinical.models import Allergy, CareRelationship, Encounter, EncounterParticipant, Observation
from app.v2.documents.models import Document
from app.v2.identity.errors import ForbiddenError, IdentityError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Location, Organization, Patient, ProfessionalCredential, Room, Specialty, StaffMember
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.reports.models import Report, ReportVersion
from app.v2.appointments.models import OperationToken
from app.v2.shared.operation_tokens import OperationTokenService
from app.v2.shared.scope_denial import OutOfScope, absent, audited_denials
from tests_v2.identity_support import NOW, create_user
from tests_v2.l2_support import documents_for, longitudinal, other_organization, role_permissions, second_doctor
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c06_nurse_participation_races import _context
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_reports_documents import PDF

SCOPE, ROLE = "OUT_OF_SCOPE", None
REQUEST = "req-c09"


def denials(factory):
    with factory() as db:
        return db.execute(select(AuditEvent.target_type, AuditEvent.target_public_id, AuditEvent.metadata_json, AuditEvent.outcome,
                                 AuditEvent.active_role_code, AuditEvent.request_id)
                          .where(AuditEvent.event_code == "ACCESS_DENIED").order_by(AuditEvent.id)).all()


def meta(permission, reason):
    return {"permission_code": permission, **({"reason_code": reason} if reason else {})}


# ---------------------------------------------------------------------------------------------------- clinical, per service
@pytest.fixture
def clinic(identity_database, tmp_path):
    from app.v2.clinical.report_context import ClinicalReportContext
    from app.v2.reports.service import ReportService

    c = _context(identity_database)
    for who in ("doctor", "nurse"):
        c[who] = replace(c[who], permissions=role_permissions(identity_database, who.upper()))
    c["manager"] = replace(c["doctor"], active_role_code="HEALTH_MANAGER")
    c["reports"] = ReportService(c["encounters"].clock, c["encounters"].audit, ClinicalReportContext(c["encounters"], c["encounters"].relationships))
    c["documents"] = documents_for(c["reports"], tmp_path)
    c["tokens"] = OperationTokenService(c["encounters"].clock, c["encounters"], c["documents"])
    c["other"], _practitioner = second_doctor(identity_database, c["fixture"], email="doctor.c09@example.com", code="C09D",
                                              location_id=c["fixture"].location_id)
    with identity_database() as db:
        c["report"] = c["reports"].create(db, c["doctor"], encounter_public_id=c["encounter"].public_id, report_type="CLINICAL", body="Referto sintetico")
    with identity_database() as db:
        c["allergy"] = c["clinical"].create_assertion(db, c["doctor"], kind="allergy", encounter_public_id=c["encounter"].public_id,
                                                      clinical_code_public_id=c["allergy_id"],
                                                      payload={"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None}, request_id=None)
    with identity_database() as db:
        c["nurse_staff"] = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == c["nurse"].user_id))
    return c


def _observe(c, who, encounter=None, code=None):
    return lambda db: c["clinical"].create_observation(
        db, c[who], encounter_public_id=encounter or c["encounter"].public_id, clinical_code_public_id=code or c["code_id"],
        value_type="QUANTITY", value_numeric=Decimal("77"), unit_code="/min", status="FINAL", request_id=REQUEST)


def _correct(c, who, version=1):
    return lambda db: c["clinical"].correct_observation(
        db, c[who], public_id=c["own"].public_id, expected_version=version, reason_code="TRANSCRIPTION_ERROR", value_type="QUANTITY",
        value_numeric=Decimal("71"), unit_code="/min", request_id=REQUEST)


def _cancel(c, who, version=1):
    return lambda db: c["clinical"].enter_observation_in_error(
        db, c[who], public_id=c["own"].public_id, expected_version=version, reason_code="DATA_ENTRY_ERROR", request_id=REQUEST)


def _assess(c, who, operation, target=None, version=1):
    extra = {"VERIFY": {"method_code": "PATIENT_CONFIRMATION", "outcome": "CONFIRMED"}, "CORRECT": {"reason_code": "TRANSCRIPTION_ERROR"},
             "ENTER_IN_ERROR": {"reason_code": "DATA_ENTRY_ERROR"}, "RESOLVE": {"effective_at": NOW}}[operation]
    return lambda db: c["clinical"].assess_assertion(
        db, c[who], acting_encounter_public_id=c["encounter"].public_id, kind="allergies",
        public_id=target or c["allergy"].public_id, operation=operation, expected_version=version, request_id=REQUEST, **extra)


def _assertion(c, who, kind="allergy"):
    payload = {"allergy": {"assertion": "PRESENT", "clinical_status": "ACTIVE", "note": None},
               "problem": {"status": "ACTIVE", "onset_at": None, "note": None},
               "medication": {"status": "ACTIVE", "dosage_text": None, "started_at": None}}[kind]
    return lambda db: c["clinical"].create_assertion(db, c[who], kind=kind, encounter_public_id=c["encounter"].public_id,
                                                     clinical_code_public_id=c["allergy_id"], payload=payload, request_id=REQUEST)


def _report(c, who, encounter=None):
    return lambda db: c["reports"].create(db, c[who], encounter_public_id=encounter or c["encounter"].public_id, report_type="CLINICAL", body="x",
                                          request_id=REQUEST)


def _mutate(c, who, action, public_id=None, version=1):
    extra = {"draft": {"body": "x"}, "finalize": {}, "amendments": {"body": "x", "reason_code": "ADDENDUM", "base_version": 1},
             "entered-in-error": {"reason_code": "DATA_ENTRY_ERROR"}}[action]
    return lambda db: c["reports"].mutate(db, c[who], public_id=public_id or c["report"].public_id, expected_version=version, action=action,
                                          request_id=REQUEST, **extra)


def _upload(c, who, target_type, public_id, kind="CLINICAL"):
    return lambda db: c["documents"].upload(db, c[who], target_type=target_type, target_public_id=public_id, kind=kind, category=None,
                                            data=PDF, filename="c09.pdf", declared_mime="application/pdf", request_id=REQUEST)


def _token(c, who):
    return lambda db: c["tokens"].issue(db, c[who], operation="clinical.allergy.create", target_type="Encounter",
                                        target_public_id=c["encounter"].public_id, request_id=REQUEST)


def _encounter(c, who, command, version=None, encounter=None):
    extra = {"reason_code": "DATA_ENTRY_ERROR"} if command == "entered_in_error" else {}
    return lambda db: getattr(c["encounters"], command)(db, c[who], public_id=encounter or c["encounter"].public_id,
                                                        expected_version=version or c["encounter"].version, request_id=REQUEST, **extra)


def _assign(c, who, staff=None):
    return lambda db: c["clinical"].assign_nurse(db, c[who], encounter_public_id=c["encounter"].public_id,
                                                 staff_public_id=staff or c["nurse_staff"], task_scope="VITAL_SIGNS", request_id=REQUEST)


def _end(c, who, version=1):
    return lambda db: c["clinical"].end_participation(db, c[who], participant_public_id=c["participant"].public_id, expected_version=version,
                                                      request_id=REQUEST)


# name -> (call, target type, target key, permission, reason, public error)
CLINICAL = {
    "doctor-observation-create": (lambda c: _observe(c, "other"), "Encounter", "encounter", "clinical.observation.create", SCOPE, ResourceNotFoundError),
    "doctor-observation-correct": (lambda c: _correct(c, "other"), "Observation", "own", "clinical.observation.correct", SCOPE, ResourceNotFoundError),
    "doctor-observation-cancel": (lambda c: _cancel(c, "other"), "Observation", "own", "clinical.observation.enter_in_error", SCOPE, ResourceNotFoundError),
    **{f"doctor-{kind}-create": (lambda c, kind=kind: _assertion(c, "other", kind), "Encounter", "encounter", "clinical.assertion.create", SCOPE, ResourceNotFoundError)
       for kind in ("allergy", "problem", "medication")},
    **{f"doctor-assertion-{code}": (lambda c, operation=operation: _assess(c, "other", operation), "Encounter", "encounter", f"clinical.assertion.{code}", SCOPE, ResourceNotFoundError)
       for operation, code in (("VERIFY", "verify"), ("CORRECT", "correct"), ("ENTER_IN_ERROR", "enter_in_error"), ("RESOLVE", "resolve"))},
    **{f"nurse-assertion-{code}": (lambda c, operation=operation: _assess(c, "nurse", operation), "Encounter", "encounter", f"clinical.assertion.{code}", ROLE, ForbiddenError)
       for operation, code in (("VERIFY", "verify"), ("CORRECT", "correct"), ("ENTER_IN_ERROR", "enter_in_error"), ("RESOLVE", "resolve"))},
    "doctor-assertion-of-another-patient": (lambda c: _assess(c, "doctor", "VERIFY", target=uuid4()), "Encounter", "encounter", "clinical.assertion.verify", SCOPE, ResourceNotFoundError),
    "nurse-allergy-create": (lambda c: _assertion(c, "nurse"), "Encounter", "encounter", "clinical.assertion.create", ROLE, ForbiddenError),
    **{f"doctor-encounter-{command}": (lambda c, command=command: _encounter(c, "other", command), "Encounter", "encounter", "encounter.manage", SCOPE, ResourceNotFoundError)
       for command in ("start", "complete", "entered_in_error")},
    "nurse-encounter-entered_in_error": (lambda c: _encounter(c, "nurse", "entered_in_error"), "Encounter", "encounter", "encounter.manage", ROLE, ForbiddenError),
    "doctor-assign-nurse": (lambda c: _assign(c, "other"), "Encounter", "encounter", "encounter.manage", SCOPE, ResourceNotFoundError),
    "nurse-assign-nurse": (lambda c: _assign(c, "nurse"), "Encounter", "encounter", "encounter.manage", ROLE, ForbiddenError),
    "doctor-end-assignment": (lambda c: _end(c, "other"), "EncounterParticipant", "participant", "encounter.manage", SCOPE, ResourceNotFoundError),
    "nurse-end-assignment": (lambda c: _end(c, "nurse"), "EncounterParticipant", "participant", "encounter.manage", ROLE, ForbiddenError),
    **{f"{who}-{method}": (lambda c, who=who, method=method: lambda db: getattr(c["clinical"], method)(
        db, c[who], public_id=c["encounter"].public_id, page=1, page_size=10, request_id=REQUEST),
        "Encounter", "encounter", "encounter.manage", reason, error)
       for method in ("nurse_options", "nurse_assignments") for who, reason, error in (("other", SCOPE, ResourceNotFoundError), ("nurse", ROLE, ForbiddenError))},
    "doctor-report-create": (lambda c: _report(c, "other"), "Encounter", "encounter", "report.manage", SCOPE, ResourceNotFoundError),
    **{f"doctor-report-{action}": (lambda c, action=action: _mutate(c, "other", action), "Report", "report", "report.manage", SCOPE, ResourceNotFoundError)
       for action in ("draft", "finalize", "amendments", "entered-in-error")},
    "doctor-upload-encounter": (lambda c: _upload(c, "other", "Encounter", c["encounter"].public_id), "Encounter", "encounter", "document.upload", SCOPE, ResourceNotFoundError),
    "doctor-upload-patient": (lambda c: _upload(c, "doctor", "Patient", c["fixture"].patient_public_id), "Patient", "patient", "document.upload", SCOPE, ResourceNotFoundError),
    "nurse-token-of-another-operation": (lambda c: _token(c, "nurse"), "Encounter", "encounter", "observation.create", ROLE, ForbiddenError),
    "token-of-another-role": (lambda c: _token(c, "manager"), "Encounter", "encounter", "observation.create", ROLE, ForbiddenError),
}


def _target(c, key):
    return c["fixture"].patient_public_id if key == "patient" else c[key].public_id


def _snapshot(factory):
    with factory() as db:
        return [db.scalar(select(func.count()).select_from(model)) for model in (Observation, Allergy, EncounterParticipant, Report, ReportVersion, Document, OperationToken)] + [
            db.execute(select(AuditEvent.event_code, func.count()).where(AuditEvent.event_code != "ACCESS_DENIED").group_by(AuditEvent.event_code).order_by(AuditEvent.event_code)).all(),
            db.execute(select(Encounter.status, Encounter.version).order_by(Encounter.id)).all(),
            db.execute(select(Observation.status, Observation.version).order_by(Observation.id)).all()]


@pytest.fixture
def as_runtime(runtime_settings):
    """The sessions of the application role, with its grants only (the fixtures write as the owner)."""
    engine = create_v2_engine(runtime_settings)
    yield create_session_factory(engine)
    engine.dispose()


@pytest.mark.parametrize("name", CLINICAL)
def test_a_refused_clinical_operation_is_audited_once(clinic, identity_database, as_runtime, name):
    call, target_type, key, permission, reason, error = CLINICAL[name]
    before = _snapshot(identity_database)
    assert denials(identity_database) == []
    with as_runtime() as db, pytest.raises(error) as refused:
        call(clinic)(db)
    assert (refused.value.status_code, refused.value.code) == (error.status_code, error.code)
    assert [(r.target_type, r.target_public_id, r.metadata_json, r.outcome, r.request_id) for r in denials(identity_database)] == [
        (target_type, _target(clinic, key), meta(permission, reason), "DENIED", REQUEST)]
    assert _snapshot(identity_database) == before


@pytest.mark.parametrize("name", ["doctor-observation-create", "doctor-encounter-start", "doctor-report-create", "doctor-report-finalize"])
def test_an_unknown_target_and_a_foreign_one_give_the_same_answer_and_the_same_record(clinic, identity_database, name):
    missing = uuid4()
    unknown = {"doctor-observation-create": _observe(clinic, "other", encounter=missing), "doctor-encounter-start": _encounter(clinic, "other", "start", encounter=missing),
               "doctor-report-create": _report(clinic, "other", encounter=missing), "doctor-report-finalize": _mutate(clinic, "other", "finalize", public_id=missing)}[name]
    answers = []
    for run in (CLINICAL[name][0](clinic), unknown):
        with identity_database() as db, pytest.raises(ResourceNotFoundError) as refused:
            run(db)
        answers.append((refused.value.status_code, refused.value.code))
    rows = denials(identity_database)
    assert answers[0] == answers[1] and len(rows) == 2 and rows[1].target_public_id == missing
    assert (rows[0].target_type, rows[0].metadata_json) == (rows[1].target_type, rows[1].metadata_json)


def test_a_write_after_the_care_window_is_audited(clinic, identity_database):
    with identity_database.begin() as db:
        db.execute(update(CareRelationship).where(CareRelationship.encounter_id == clinic["encounter"].id)
                   .values(valid_from=NOW - timedelta(days=2), valid_until=NOW - timedelta(minutes=1)))
    for call in (_observe(clinic, "doctor"), _mutate(clinic, "doctor", "draft")):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            call(db)
    assert [r.metadata_json for r in denials(identity_database)] == [meta("clinical.observation.create", SCOPE), meta("report.manage", SCOPE)]


@pytest.mark.parametrize("who", ["doctor", "nurse"])
def test_an_inactive_staff_member_with_a_live_session_is_audited(clinic, identity_database, who):
    """SEC-04: the account is still signed in, its StaffMember is not ACTIVE any more. Reads, lists and writes: one event each."""
    with identity_database.begin() as db:
        db.execute(update(StaffMember).where(StaffMember.user_id == clinic[who].user_id).values(status="INACTIVE"))
    calls = [_observe(clinic, who), _encounter(clinic, who, "start"),
             lambda db: clinic["encounters"].read(db, clinic[who], clinic["encounter"].public_id, request_id=REQUEST),
             lambda db: clinic["clinical"].dossier(db, clinic[who], clinic["fixture"].patient_public_id, request_id=REQUEST),
             lambda db: clinic["encounters"].list(db, clinic[who], page=1, page_size=10, request_id=REQUEST),
             lambda db: clinic["reports"].list(db, clinic[who], request_id=REQUEST)]
    for number, call in enumerate(calls, 1):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            call(db)
        assert len(denials(identity_database)) == number
    assert [(r.target_type, r.metadata_json["permission_code"]) for r in denials(identity_database)][-2:] == [
        (None, "clinical.dossier.read"), (None, "report.read")]


def test_a_doctor_who_sees_a_report_without_being_its_author_is_refused_and_audited_once(clinic, identity_database):
    clinic["reader"], practitioner = second_doctor(identity_database, clinic["fixture"], email="doctor.reader.c09@example.com", code="C09R",
                                                   location_id=clinic["fixture"].location_id)
    longitudinal(identity_database, clinic["fixture"], practitioner)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _mutate(clinic, "reader", "finalize")(db)
    # RV-C09 (mutant M13): not responsible for the encounter, the reader stops at the perimeter (report_context.py), before
    # the author check; the refusal is the masked one.
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in denials(identity_database)] == [
        ("Report", clinic["report"].public_id, meta("report.manage", "OUT_OF_SCOPE"))]


def test_the_responsible_doctor_who_is_not_the_author_is_refused_by_role_and_audited_once(clinic, identity_database):
    """The encounter passes to a colleague after the draft: the colleague may write on it, but the report stays its author's."""
    clinic["reader"], practitioner = second_doctor(identity_database, clinic["fixture"], email="doctor.heir.c09@example.com", code="C09H",
                                                   location_id=clinic["fixture"].location_id)
    longitudinal(identity_database, clinic["fixture"], practitioner)
    with identity_database.begin() as db:
        db.execute(update(Encounter).where(Encounter.public_id == clinic["encounter"].public_id).values(responsible_practitioner_id=practitioner))
        db.add(ProfessionalCredential(practitioner_id=practitioner, issuer="OMCEO", credential_number="C09H-1", valid_from=NOW.date() - timedelta(days=1),
                                      valid_until=NOW.date() + timedelta(days=30), verified_at=NOW, status="VALID", created_at=NOW, updated_at=NOW))
    with identity_database() as db, pytest.raises(ForbiddenError):
        _mutate(clinic, "reader", "finalize")(db)
    assert [(r.target_type, r.target_public_id, r.metadata_json) for r in denials(identity_database)] == [
        ("Report", clinic["report"].public_id, meta("report.manage", None))]


NOT_DENIALS = {
    "unknown-clinical-code": (lambda c: _observe(c, "doctor", code=uuid4()), ResourceNotFoundError),
    "stale-observation": (lambda c: _cancel(c, "nurse", version=9), PreconditionFailedError),
    "stale-encounter": (lambda c: _encounter(c, "doctor", "complete", version=99), PreconditionFailedError),
    "started-encounter": (lambda c: _encounter(c, "doctor", "start"), InvalidStateError),
    "stale-assertion": (lambda c: _assess(c, "doctor", "VERIFY", version=9), PreconditionFailedError),
    "stale-report": (lambda c: _mutate(c, "doctor", "draft", version=9), PreconditionFailedError),
    "draft-report-amended": (lambda c: _mutate(c, "doctor", "amendments"), InvalidStateError),
    "unknown-nurse": (lambda c: _assign(c, "doctor", staff=uuid4()), ResourceNotFoundError),
    "stale-assignment": (lambda c: _end(c, "doctor", version=9), PreconditionFailedError),
    "wrong-document-kind": (lambda c: _upload(c, "doctor", "Encounter", c["encounter"].public_id, kind="ADMINISTRATIVE"), InvalidStateError),
}


@pytest.mark.parametrize("name", NOT_DENIALS)
def test_what_is_not_a_denial_is_not_audited_as_one(clinic, identity_database, name):
    call, error = NOT_DENIALS[name]
    with identity_database() as db, pytest.raises(error):
        call(clinic)(db)
    assert denials(identity_database) == []


def test_a_completed_encounter_refuses_a_new_assignment_without_a_denial(clinic, identity_database):
    """The doctor is authorized: no ACCESS_DENIED. C09.1 (decision C09-Q08): the state is answered 409 INVALID_STATE_TRANSITION
    (it was 403 by the C09 contract); the assertion that no refusal is recorded is unchanged."""
    with identity_database() as db:
        _encounter(clinic, "doctor", "complete")(db)
    with identity_database.begin() as db:      # the relationship outlives the visit, so that only the state refuses
        db.execute(update(CareRelationship).where(CareRelationship.encounter_id == clinic["encounter"].id)
                   .values(status="ACTIVE", valid_until=NOW + timedelta(days=5)))
    with identity_database() as db, pytest.raises(InvalidStateError):
        _assign(clinic, "doctor")(db)
    assert denials(identity_database) == []


# ------------------------------------------------------------------------------------------------- administration, over HTTP
SITE, ORG, DESK, ADMIN, WATCH = "c09-site@example.com", "c09-org@example.com", "reception.scheduling@example.com", "c09-admin@example.com", "c09-auditor@example.com"


@pytest.fixture
def office(identity_database, runtime_settings):
    s = build_scheduling_fixture(identity_database)
    foreign_org, foreign_site = other_organization(identity_database, "C09X")
    ids = {email: create_user(identity_database, email=email, roles=(role,)) for email, role in (
        (SITE, "HEALTH_MANAGER"), (ORG, "HEALTH_MANAGER"), (ADMIN, "SYSADMIN"), (WATCH, "AUDITOR"))}
    with identity_database.begin() as db:
        sister = Location(organization_id=s.organization_id, code="C09-S2", name="Seconda sede", status="ACTIVE", created_at=NOW, updated_at=NOW)
        patient = Patient(organization_id=foreign_org, first_name="Ada", last_name="Estranea", date_of_birth=NOW.date(), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add_all([sister, patient]); db.flush()
        room = Room(location_id=sister.id, code="C09-R", name="Stanza", room_type="GENERAL", capacity=1, status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(room); db.flush()
        for email, site in ((SITE, s.location_id), (ORG, None), (WATCH, None)):
            link = db.scalar(select(UserRole).where(UserRole.user_id == ids[email]))
            link.organization_id, link.location_id = s.organization_id, site
        refs = {"own_site": db.get(Location, s.location_id).public_id, "sister": sister.public_id, "sister_room": room.public_id, "foreign_site": db.get(Location, foreign_site).public_id, "foreign_org": db.get(Organization, foreign_org).public_id,
                "foreign_patient": patient.public_id, "missing": uuid4(), "specialty": db.scalar(select(Specialty.public_id).limit(1)),
                "own_org": s.organization_public_id, "practitioner": s.practitioner_public_id, "patient": s.patient_public_id, "service": s.service_public_id}
    with TestClient(identity_app(runtime_settings)) as client:
        yield refs, client


def _room(r, where):
    return "post", "/api/v2/admin/rooms", {"location_public_id": str(r[where]), "code": "C09", "name": "Stanza", "room_type": "GENERAL", "capacity": 1}, {}


def _staff(r, where):
    return "post", "/api/v2/admin/staff", {"organization_public_id": str(r["own_org"]), "location_public_id": str(r[where]), "employee_code": "C09",
                                           "first_name": "Eva", "last_name": "Prova", "email": "eva.c09@example.com"}, {}


def _template(r, where):
    return "post", "/api/v2/admin/availability-templates", {
        "practitioner_public_id": str(r["practitioner"]), "location_public_id": str(r[where]), "weekday": 0, "local_start": "09:00", "local_end": "10:00",
        "valid_from": "2026-09-01", "valid_until": "2026-12-31"}, {}


def _exception(r, where):
    return "post", "/api/v2/admin/availability-exceptions", {
        "practitioner_public_id": str(r["practitioner"]), "location_public_id": str(r[where]), "local_date": "2026-09-01", "local_start": "09:00",
        "local_end": "10:00", "kind": "ADD", "reason": "QA"}, {}


def _closure(r, where):
    return "post", "/api/v2/admin/closure-days", {"location_public_id": str(r[where]), "closed_date": "2026-09-02", "reason": "QA"}, {}


def _location(r, where):
    return "post", "/api/v2/admin/locations", {"organization_public_id": str(r[where]), "code": "C09", "name": "Sede"}, {}


def _service(r, where):
    return "post", "/api/v2/admin/services", {"organization_public_id": str(r[where]), "specialty_public_id": str(r["specialty"]), "code": "C09",
                                              "name": "Servizio", "duration_minutes": 20}, {}


def _code(r, where):
    return "post", "/api/v2/admin/clinical-codes", {"organization_public_id": str(r[where]), "category": "OBSERVATION", "system": "urn:salus:qa",
                                                    "code": "C09", "version_label": "1", "display": "Codice"}, {}


def _account(r, organization="own_org", site=None):
    return "post", "/api/v2/admin/staff-accounts", {"email": "nuovo.c09@example.com", "role_code": "NURSE", "organization_public_id": str(r[organization]),
                                                    "location_public_id": str(r[site]) if site else None, "employee_code": "C09", "first_name": "Eva",
                                                    "last_name": "Prova"}, {}


def _block(r, room):
    return "post", "/api/v2/admin/schedule-blocks", {"room_public_id": str(r[room]), "starts_at": "2026-09-02T08:00:00Z", "ends_at": "2026-09-02T09:00:00Z",
                                                     "reason": "QA"}, {}


def _relationship(r, patient="patient", where=None):
    return "post", "/api/v2/care-relationships/longitudinal", {
        "activation": "NOW", "patient_public_id": str(r[patient]), "practitioner_public_id": str(r["practitioner"]),
        "valid_until": (NOW + timedelta(days=30)).isoformat(), "reason_code": "CONTINUITY_OF_CARE", **({"location_public_id": str(r[where])} if where else {})}, {}


def _patient(r, method, path="", body=None, etag=False):
    return method, f"/api/v2/patients/{r['foreign_patient']}{path}", body, {"If-Match": f'"patient:{r["foreign_patient"]}:1"'} if etag else {}


CONSENT = {"purpose_code": "CARE", "decision": "GRANTED", "collection_channel": "IN_PERSON"}

# name -> (account, request, status, target type, target key, permission)
OFFICE = {
    "room-of-another-site": (SITE, lambda r: _room(r, "sister"), 403, "Location", "sister", "organization.manage"),
    "room-of-an-unknown-site": (SITE, lambda r: _room(r, "missing"), 403, "Location", "missing", "organization.manage"),
    "room-of-another-organization": (ORG, lambda r: _room(r, "foreign_site"), 404, "Location", "foreign_site", "organization.manage"),
    "room-unknown-for-the-organization": (ORG, lambda r: _room(r, "missing"), 404, "Location", "missing", "organization.manage"),
    "staff-of-another-site": (SITE, lambda r: _staff(r, "sister"), 403, "Location", "sister", "staff.manage"),
    "staff-of-an-unknown-site": (SITE, lambda r: _staff(r, "missing"), 403, "Location", "missing", "staff.manage"),
    "staff-of-another-organization": (ORG, lambda r: _staff(r, "foreign_site"), 404, "Location", "foreign_site", "staff.manage"),
    "account-in-another-organization": (ORG, lambda r: _account(r, "foreign_org"), 404, "Organization", "foreign_org", "staff.manage"),
    "account-at-a-site-of-another-organization": (ORG, lambda r: _account(r, site="foreign_site"), 404, "Location", "foreign_site", "staff.manage"),
    "practitioner-for-an-unknown-member": (ORG, lambda r: ("post", "/api/v2/admin/practitioners", {
        "staff_public_id": str(r["missing"]), "registration_scheme": "QA", "registration_number": "1"}, {}), 404, "StaffMember", "missing", "staff.manage"),
    "credential-of-an-unknown-practitioner": (ORG, lambda r: ("post", "/api/v2/admin/credentials", {
        "practitioner_public_id": str(r["missing"]), "issuer": "QA", "credential_number": "1", "valid_from": "2026-01-01", "valid_until": "2027-01-01",
        "verified": True}, {}), 404, "Practitioner", "missing", "staff.manage"),
    "impact-of-an-unknown-member": (ORG, lambda r: ("get", f"/api/v2/admin/lifecycle/staff/{r['missing']}/impact", None, {}),
                                    404, "StaffMember", "missing", "staff.manage"),
    "block-of-a-room-of-another-site": (SITE, lambda r: _block(r, "sister_room"), 404, "Room", "sister_room", "organization.manage"),
    "block-of-an-unknown-room": (ORG, lambda r: _block(r, "missing"), 404, "Room", "missing", "organization.manage"),
    "publication-of-an-unknown-notice": (ORG, lambda r: ("post", f"/api/v2/privacy/notices/{r['missing']}/publish", {"expected_current_public_id": None},
                                                         {"If-Match": f'"privacy-notice:{r["missing"]}:1"'}), 404, "PrivacyNoticeVersion", "missing", "privacy.notice.manage"),
    "location-in-another-organization": (ORG, lambda r: _location(r, "foreign_org"), 404, "Organization", "foreign_org", "organization.manage"),
    "location-in-an-unknown-organization": (ORG, lambda r: _location(r, "missing"), 404, "Organization", "missing", "organization.manage"),
    "service-in-another-organization": (ORG, lambda r: _service(r, "foreign_org"), 404, "Organization", "foreign_org", "catalog.manage"),
    "service-in-an-unknown-organization": (ORG, lambda r: _service(r, "missing"), 404, "Organization", "missing", "catalog.manage"),
    "code-in-another-organization": (ORG, lambda r: _code(r, "foreign_org"), 404, "Organization", "foreign_org", "catalog.manage"),
    "code-in-an-unknown-organization": (ORG, lambda r: _code(r, "missing"), 404, "Organization", "missing", "catalog.manage"),
    "status-of-an-unknown-service": (ORG, lambda r: ("patch", f"/api/v2/admin/services/{r['missing']}/status", {"status": "INACTIVE"},
                                                     {"If-Match": f'"service:{r["missing"]}:1"'}), 404, "HealthcareService", "missing", "catalog.manage"),
    # RV-C09-03-2: the identifier recorded is the one of the practitioner, so is the type.
    "role-of-a-practitioner-not-of-the-site": (SITE, lambda r: ("post", "/api/v2/admin/practitioner-roles", {
        "practitioner_public_id": str(r["missing"]), "code": "QA", "location_public_id": str(r["own_site"])}, {}), 404, "Practitioner", "missing", "staff.manage"),
    "service-of-a-practitioner-not-of-the-site": (SITE, lambda r: ("post", "/api/v2/admin/practitioner-services", {
        "practitioner_public_id": str(r["missing"]), "service_public_id": str(r["service"]), "location_public_id": str(r["own_site"])}, {}), 404, "Practitioner", "missing", "staff.manage"),
    "template-of-a-practitioner-not-of-the-site": (SITE, lambda r: _template({**r, "practitioner": r["missing"]}, "own_site"), 404, "Practitioner", "missing", "organization.manage"),
    "exception-of-a-practitioner-not-of-the-site": (SITE, lambda r: _exception({**r, "practitioner": r["missing"]}, "own_site"), 404, "Practitioner", "missing", "organization.manage"),
    "account-search-without-management": (WATCH, lambda r: ("get", "/api/v2/admin/users?q=ada", None, {}), 403, None, None, "identity.user.manage"),
    "template-at-another-site": (SITE, lambda r: _template(r, "sister"), 404, "Location", "sister", "organization.manage"),
    "exception-at-another-site": (SITE, lambda r: _exception(r, "sister"), 404, "Location", "sister", "organization.manage"),
    "closure-of-a-room-of-another-site": (SITE, lambda r: ("post", "/api/v2/admin/closure-days", {
        "location_public_id": str(r["own_site"]), "room_public_id": str(r["sister_room"]), "closed_date": "2026-09-02", "reason": "QA"}, {}), 404, "Room", "sister_room", "organization.manage"),
    # RV-C09-02-6: effects beyond the site; the type recorded is the one of the identifier recorded.
    "location-by-a-site-manager": (SITE, lambda r: _location(r, "own_org"), 403, "Organization", "own_org", "organization.manage"),
    "service-by-a-site-manager": (SITE, lambda r: _service(r, "own_org"), 403, "Organization", "own_org", "catalog.manage"),
    "code-by-a-site-manager": (SITE, lambda r: _code(r, "own_org"), 403, "Organization", "own_org", "catalog.manage"),
    "practitioner-by-a-site-manager": (SITE, lambda r: ("post", "/api/v2/admin/practitioners", {
        "staff_public_id": str(r["missing"]), "registration_scheme": "QA", "registration_number": "1"}, {}), 403, "StaffMember", "missing", "staff.manage"),
    "credential-by-a-site-manager": (SITE, lambda r: ("post", "/api/v2/admin/credentials", {
        "practitioner_public_id": str(r["practitioner"]), "issuer": "QA", "credential_number": "1", "valid_from": "2026-01-01", "valid_until": "2027-01-01",
        "verified": True}, {}), 403, "Practitioner", "practitioner", "staff.manage"),
    "block-of-a-practitioner-by-a-site-manager": (SITE, lambda r: ("post", "/api/v2/admin/schedule-blocks", {
        "practitioner_public_id": str(r["practitioner"]), "starts_at": "2026-09-02T08:00:00Z", "ends_at": "2026-09-02T09:00:00Z", "reason": "QA"}, {}), 403, "Practitioner", "practitioner", "organization.manage"),
    "closure-of-another-site": (SITE, lambda r: _closure(r, "sister"), 404, "Location", "sister", "organization.manage"),
    "impact-of-an-unknown-rule": (ORG, lambda r: ("get", f"/api/v2/governance/availability-rules/template/{r['missing']}/impact", None, {}),
                                  404, "AvailabilityTemplate", "missing", "organization.manage"),
    "relationship-for-a-foreign-patient": (ORG, lambda r: _relationship(r, "foreign_patient"), 404, "Patient", "foreign_patient", "care_relationship.manage"),
    "relationship-at-another-site": (SITE, lambda r: _relationship(r, where="sister"), 404, "Location", "sister", "care_relationship.manage"),
    "revocation-of-an-unknown-relationship": (ORG, lambda r: ("post", f"/api/v2/care-relationships/{r['missing']}/revoke", {"reason_code": "CREATED_IN_ERROR"},
                                                              {"If-Match": f'"care-relationship:{r["missing"]}:1"'}), 404, "CareRelationship", "missing", "care_relationship.manage"),
    "lifecycle-of-an-unknown-room": (ORG, lambda r: ("post", f"/api/v2/admin/lifecycle/rooms/{r['missing']}/inactivate", {"reason_code": "QA"},
                                                     {"If-Match": f'"room:{r["missing"]}:1"'}), 404, "Room", "missing", "organization.manage"),
    "document-lifecycle-unknown": (ORG, lambda r: ("post", f"/api/v2/admin/documents/{r['missing']}/archive", {"reason_code": "QA"},
                                                   {"If-Match": f'"document:{r["missing"]}:1"'}), 404, "Document", "missing", "document.lifecycle.manage"),
    "patient-in-another-organization": (DESK, lambda r: ("post", "/api/v2/patients", {
        "organization_public_id": str(r["foreign_org"]), "first_name": "Eva", "last_name": "Prova", "date_of_birth": "1990-01-01"}, {}), 403, "Organization", "foreign_org", "patient.create"),
    "counts-of-another-site": (SITE, lambda r: ("get", f"/api/v2/governance/care-relationship-counts?location_public_id={r['sister']}", None, {}),
                               404, "Location", "sister", "care_relationship.manage"),
    "patient-record": (DESK, lambda r: _patient(r, "get"), 404, "Patient", "foreign_patient", "patient.read.demographics"),
    "patient-update": (DESK, lambda r: _patient(r, "patch", body={"phone": "1"}, etag=True), 404, "Patient", "foreign_patient", "patient.update"),
    "portal-invitation": (DESK, lambda r: _patient(r, "post", "/portal-invitations", {"reason_code": "QA"}), 404, "Patient", "foreign_patient", "patient.portal.invite"),
    "portal-relink": (DESK, lambda r: _patient(r, "post", "/portal-link/relink", {"reason_code": "IDENTITY_VERIFIED_AT_DESK"}), 404, "Patient", "foreign_patient", "patient.portal.invite"),
    "portal-revocation": (DESK, lambda r: _patient(r, "post", "/portal-link/revoke", {"reason_code": "QA"}), 404, "Patient", "foreign_patient", "patient.portal.invite"),
    "patient-consents": (DESK, lambda r: _patient(r, "get", "/consents"), 404, "Patient", "foreign_patient", "privacy.consent.collect"),
    "consent-record": (DESK, lambda r: _patient(r, "post", "/consents", {**CONSENT, "notice_public_id": str(r["missing"])}), 404, "Patient", "foreign_patient", "privacy.consent.collect"),
    "sysadmin-export": (ADMIN, lambda r: ("post", "/api/v2/audit-exports", {"reason_code": "QA"}, {}), 403, None, None, "audit.export"),
}


def _signed(client, account):
    answer = login(client, account)
    assert answer.status_code == 200, answer.text
    return {**ORIGIN, "X-CSRF-Token": answer.json()["data"]["csrf_token"], "X-Request-ID": REQUEST}


@pytest.mark.parametrize("name", OFFICE)
def test_a_refused_administrative_operation_is_audited_once(office, identity_database, name):
    refs, client = office
    account, request, status, target_type, key, permission = OFFICE[name]
    session = _signed(client, account)
    method, path, body, headers = request(refs)
    events = len(denials(identity_database))
    answer = client.request(method, path, json=body, headers={**session, **headers})
    assert answer.status_code == status, answer.text
    assert answer.json()["code"] == ("FORBIDDEN" if status == 403 else "RESOURCE_NOT_FOUND")
    assert [(r.target_type, r.target_public_id, r.metadata_json, r.request_id) for r in denials(identity_database)[events:]] == [
        (target_type, refs[key] if key else None, meta(permission, SCOPE if key else ROLE), REQUEST)]


def test_administrative_validation_and_stale_versions_are_not_denials(office, identity_database):
    refs, client = office
    session = _signed(client, ORG)
    answers = [client.post("/api/v2/admin/rooms", headers=session, json={"code": "X"}),
               client.patch(f"/api/v2/admin/services/{refs['service']}/status", headers={**session, "If-Match": f'"service:{refs["service"]}:99"'}, json={"status": "INACTIVE"}),
               client.post("/api/v2/admin/practitioner-services", headers=session, json={"practitioner_public_id": str(refs["practitioner"]), "service_public_id": str(refs["missing"])})]
    assert [answer.status_code for answer in answers] == [422, 412, 404]
    assert denials(identity_database) == []


def test_a_patient_without_a_portal_link_is_not_a_denial(office, identity_database):
    refs, client = office
    answer = client.post(f"/api/v2/patients/{refs['patient']}/portal-link/revoke", headers=_signed(client, DESK), json={"reason_code": "QA"})
    assert answer.status_code == 404 and denials(identity_database) == []


def test_the_event_of_a_portal_invitation_names_the_link_it_identifies(office, identity_database):
    """C09 AUD-37: the identifier was the one of the link, the type said Patient."""
    from app.v2.patients.models import PatientAccountLink

    refs, client = office
    with identity_database.begin() as db:
        db.execute(update(Patient).where(Patient.public_id == refs["patient"]).values(email="paziente.c09@example.com"))
    answer = client.post(f"/api/v2/patients/{refs['patient']}/portal-invitations", headers=_signed(client, DESK), json={"reason_code": "QA"})
    assert answer.status_code == 202, answer.text
    with identity_database() as db:
        link = db.scalar(select(PatientAccountLink.public_id))
        assert db.execute(select(AuditEvent.target_type, AuditEvent.target_public_id).where(AuditEvent.event_code == "INVITATION_CREATED")).all() == [
            ("PatientAccountLink", link)]


def test_nested_wrappers_record_one_refusal(clinic, identity_database):
    """A service that calls another one: the innermost names the target, the outermost records nothing more."""
    audit, target = clinic["encounters"].audit, uuid4()

    def wrapped(db, permission):
        return audited_denials(audit, db, clinic["other"], permission_code=permission, target_type="Encounter", target_public_id=target, request_id=REQUEST)
    with identity_database() as db, pytest.raises(OutOfScope), wrapped(db, "encounter.manage"), wrapped(db, "report.manage"):
        raise OutOfScope()
    assert [r.metadata_json for r in denials(identity_database)] == [meta("report.manage", SCOPE)]


def test_an_inactive_resource_of_the_own_organization_is_a_state_not_a_refusal(office, identity_database):
    refs, client = office
    with identity_database.begin() as db:
        db.execute(update(Location).where(Location.public_id == refs["sister"]).values(status="INACTIVE"))
        own = db.scalar(select(Location.organization_id).where(Location.public_id == refs["sister"]))
        assert not isinstance(absent(db, Location, refs["sister"], own), OutOfScope)
        assert isinstance(absent(db, Location, refs["foreign_site"], own), OutOfScope)
    answer = client.post("/api/v2/admin/staff", headers=_signed(client, ORG), json=_staff(refs, "sister")[2])
    assert answer.status_code == 404 and denials(identity_database) == []


def test_a_token_is_refused_to_a_role_that_lost_the_grant(clinic, identity_database):
    clinic["doctor"] = replace(clinic["doctor"], permissions=frozenset({"encounter.manage"}))
    with identity_database() as db, pytest.raises(ForbiddenError):
        _token(clinic, "doctor")(db)
    assert [(r.target_type, r.metadata_json) for r in denials(identity_database)] == [("Encounter", meta("observation.create", ROLE))]


def test_the_auditor_of_the_site_reads_the_refusal(clinic, identity_database):
    """From the recorder to the reader: a refusal on a resource of the site is in the register of its Auditor and in no other."""
    from app.v2.audit.service import AuditQueryService
    from tests_v2.test_audit_outbox_notifications import principal as reader
    foreign_org, foreign_site = other_organization(identity_database, "C09Y")
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _encounter(clinic, "other", "start")(db)
    service = AuditQueryService(clinic["encounters"].clock, clinic["encounters"].audit)
    s, found = clinic["fixture"], []
    for organization, site in ((s.organization_id, s.location_id), (s.organization_id, None), (s.organization_id, foreign_site), (foreign_org, None)):
        who = replace(reader(identity_database, organization_id=organization), location_id=site)
        with identity_database() as db:
            found.append([row["target_public_id"] for row in service.search(db, who, event_code="ACCESS_DENIED")[0]])
    own = [str(clinic["encounter"].public_id)]
    assert found == [own, own, [], []]
