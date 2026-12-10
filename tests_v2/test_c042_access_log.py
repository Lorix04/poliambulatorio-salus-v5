"""C04.2 F49 (C041-F2-2): the Patient access log classifies «Tu» by identity, never by role alone.

Rules (artifacts/qa-salus-v5-claude-c04_2-20261209/C04_2_PRODUCT_DECISIONS.md D-12, L05 design):
- an event is the patient's own («Tu», `own: true`) only if its actor is the signed-in account, its role is PATIENT and it
  happened inside one of that account's link windows to THIS patient (activated_at <= occurred_at < revoked_at);
- a PATIENT-role event that is not own (another account, a previous account, outside the windows, unknown actor) is never
  listed; an event without a role is never listed (ambiguous);
- staff events on a document are listed only if the document never had a link outside this patient (no link history exists,
  so a document that moved between patients is ambiguous and hidden: fail-closed);
- filters apply before count and paging; the audit is never modified.
Real PostgreSQL (guarded test database). Synthetic data only.
"""

from __future__ import annotations

from datetime import date, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.v2.documents.models import Document, DocumentLink
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent, UserRole
from app.v2.organization.models import Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.service import PrivacyService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD, create_user
from tests_v2.l2_support import documents_for, other_organization, upload_to_current_version
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_f32_projections import ORIGIN, application
from tests_v2.test_privacy_core import scoped_principal
from tests_v2.test_reports_documents import change, setup_report

H = timedelta(hours=1)
M = timedelta(minutes=1)


def _privacy():
    clock = FrozenClock(NOW + 48 * H)
    return PrivacyService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))


def _patient(factory, fixture):
    return scoped_principal(factory, fixture, "PATIENT", {"privacy.read.own"})


def _window(factory, patient_id, user_id, created_by, start, end=None):
    with factory.begin() as db:
        db.add(PatientAccountLink(patient_id=patient_id, user_id=user_id, status="REVOKED" if end else "ACTIVE",
                                  created_at=start, created_by=created_by, activated_at=start, revoked_at=end,
                                  revoked_by=created_by if end else None))


def _event(factory, at, actor, role, target_type, target, code="PATIENT_RECORD_READ"):
    with factory.begin() as db:
        db.add(AuditEvent(occurred_at=at, event_code=code, outcome="SUCCESS", actor_user_id=actor, active_role_code=role,
                          target_type=target_type, target_public_id=target, metadata_json={}, schema_version=1))


def _log(factory, principal, actor, page=1, page_size=100):
    with factory() as db:
        return _privacy().access_log(db, principal, page=page, page_size=page_size, actor=actor)


def _rows(factory, principal, actor):
    items, total = _log(factory, principal, actor)
    return [(item["occurred_at"], item["actor_role"], item["own"]) for item in items], total


def _second_patient(factory, organization_id, first="Bruno", last="Secondo"):
    with factory.begin() as db:
        other = Patient(organization_id=organization_id, first_name=first, last_name=last, email=None,
                        date_of_birth=date(1979, 5, 5), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        return other.id, other.public_id


def test_own_reads_are_identified_by_the_account_and_staff_reads_never_are(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW)
    _event(identity_database, NOW + M, patient.user_id, "PATIENT", "Patient", fixture.patient_public_id)
    _event(identity_database, NOW + 2 * M, fixture.principal.user_id, "DOCTOR", "Patient", fixture.patient_public_id)
    every, total = _rows(identity_database, patient, "all")
    assert total == 2
    assert every == [((NOW + 2 * M).isoformat(), "DOCTOR", False), ((NOW + M).isoformat(), "PATIENT", True)]
    assert _rows(identity_database, patient, "own") == ([((NOW + M).isoformat(), "PATIENT", True)], 1)
    assert _rows(identity_database, patient, "staff") == ([((NOW + 2 * M).isoformat(), "DOCTOR", False)], 1)


def test_a_patient_role_read_by_another_account_is_never_listed_nor_counted(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    stranger = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW)
    _event(identity_database, NOW + M, stranger.user_id, "PATIENT", "Patient", fixture.patient_public_id)
    for actor in ("own", "staff", "all"):
        assert _rows(identity_database, patient, actor) == ([], 0), actor


def test_reads_outside_the_accounts_link_windows_are_never_own(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW, NOW + H)  # revoked
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW + 3 * H)  # relinked
    for at in (NOW + M, NOW + H, NOW + 2 * H, NOW + 3 * H + M):
        _event(identity_database, at, patient.user_id, "PATIENT", "Patient", fixture.patient_public_id)
    own, total = _rows(identity_database, patient, "own")
    assert total == 2  # the read at the revocation instant and the read between the windows are not own
    assert [row[0] for row in own] == [(NOW + 3 * H + M).isoformat(), (NOW + M).isoformat()]
    assert _rows(identity_database, patient, "all") == (own, 2)


def test_a_previous_account_of_the_same_patient_is_not_you(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    previous = _patient(identity_database, fixture)
    current = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, previous.user_id, fixture.principal.user_id, NOW, NOW + H)
    _window(identity_database, fixture.patient_id, current.user_id, fixture.principal.user_id, NOW + 2 * H)
    _event(identity_database, NOW + M, previous.user_id, "PATIENT", "Patient", fixture.patient_public_id)
    _event(identity_database, NOW + 2 * H + M, current.user_id, "PATIENT", "Patient", fixture.patient_public_id)
    every, total = _rows(identity_database, current, "all")
    assert (every, total) == ([((NOW + 2 * H + M).isoformat(), "PATIENT", True)], 1)


def test_events_without_a_determinable_identity_or_role_are_never_listed(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW)
    _event(identity_database, NOW + M, None, "PATIENT", "Patient", fixture.patient_public_id)
    _event(identity_database, NOW + 2 * M, patient.user_id, None, "Patient", fixture.patient_public_id)
    _event(identity_database, NOW + 3 * M, fixture.principal.user_id, None, "Patient", fixture.patient_public_id)
    for actor in ("own", "staff", "all"):
        assert _rows(identity_database, patient, actor) == ([], 0), actor


def test_a_document_that_moved_to_another_patient_never_shows_that_patients_reads(identity_database, tmp_path):
    """F2-2: document linked to A, relinked to B, then B's link revoked: no B event reaches A and no A event reaches B."""
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db:
        documents.download(db, author, document, acknowledge_invalidated=False)  # staff read in A's context (NOW)
    owner_a = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, owner_a.user_id, author.user_id, NOW - H)
    _event(identity_database, NOW + M, owner_a.user_id, "PATIENT", "Document", document, "DOCUMENT_DOWNLOAD")
    b_id, _ = _second_patient(identity_database, fixture.organization_id)
    owner_b = _patient(identity_database, fixture)
    _window(identity_database, b_id, owner_b.user_id, author.user_id, NOW + H)
    with identity_database.begin() as db:  # the document is moved to B (no application path does this today)
        document_id = db.scalar(select(Document.id).where(Document.public_id == document))
        db.execute(update(DocumentLink).where(DocumentLink.document_id == document_id).values(status="REVOKED"))
        db.add(DocumentLink(document_id=document_id, patient_id=b_id, status="ACTIVE"))
    _event(identity_database, NOW + 2 * H, owner_b.user_id, "PATIENT", "Document", document, "DOCUMENT_DOWNLOAD")
    _event(identity_database, NOW + 2 * H + M, author.user_id, "DOCTOR", "Document", document, "DOCUMENT_DOWNLOAD")
    with identity_database.begin() as db:  # and B's link is revoked too: no ACTIVE link remains
        db.execute(update(DocumentLink).where(DocumentLink.document_id == document_id).values(status="REVOKED"))
    for principal, own_at in ((owner_a, NOW + M), (owner_b, NOW + 2 * H)):
        downloads = [item for item in _log(identity_database, principal, "all")[0] if item["event_code"] == "DOCUMENT_DOWNLOAD"]
        assert [(item["occurred_at"], item["actor_role"], item["own"]) for item in downloads] == \
            [(own_at.isoformat(), "PATIENT", True)], principal.user_id


def test_a_document_relinked_from_b_to_a_does_not_bring_bs_history(identity_database, tmp_path):
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    b_id, _ = _second_patient(identity_database, fixture.organization_id)
    owner_a = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, owner_a.user_id, author.user_id, NOW - H)
    with identity_database.begin() as db:  # the document first belonged to B (raw DB: no application path does this)
        document_id = db.scalar(select(Document.id).where(Document.public_id == document))
        db.execute(update(DocumentLink).where(DocumentLink.document_id == document_id).values(status="REVOKED"))
        db.add(DocumentLink(document_id=document_id, patient_id=b_id, status="REVOKED"))
        db.add(DocumentLink(document_id=document_id, patient_id=fixture.patient_id, status="ACTIVE"))
    _event(identity_database, NOW - 2 * H, author.user_id, "DOCTOR", "Document", document, "DOCUMENT_DOWNLOAD")
    assert [item for item in _log(identity_database, owner_a, "all")[0] if item["event_code"] == "DOCUMENT_DOWNLOAD"] == []


def test_events_of_another_organization_are_never_listed(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW)
    org_id, _ = other_organization(identity_database, "C042-LOG")
    _, foreign_public_id = _second_patient(identity_database, org_id, "Fuori", "Perimetro")
    _event(identity_database, NOW + M, fixture.principal.user_id, "DOCTOR", "Patient", foreign_public_id)
    _event(identity_database, NOW + 2 * M, patient.user_id, "PATIENT", "Patient", foreign_public_id)
    for actor in ("own", "staff", "all"):
        assert _rows(identity_database, patient, actor) == ([], 0), actor


def test_filters_apply_before_count_and_paging_and_the_audit_is_untouched(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _patient(identity_database, fixture)
    stranger = _patient(identity_database, fixture)
    _window(identity_database, fixture.patient_id, patient.user_id, fixture.principal.user_id, NOW)
    plan = [(patient.user_id, "PATIENT"), (stranger.user_id, "PATIENT"), (fixture.principal.user_id, "RECEPTION"),
            (patient.user_id, "PATIENT"), (None, "PATIENT"), (fixture.principal.user_id, "DOCTOR"), (patient.user_id, "PATIENT")]
    for index, (actor, role) in enumerate(plan, start=1):
        _event(identity_database, NOW + index * M, actor, role, "Patient", fixture.patient_public_id)
    with identity_database() as db:
        before = [(r.id, r.event_code, r.actor_user_id, r.active_role_code, r.occurred_at) for r in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    assert [_log(identity_database, patient, actor)[1] for actor in ("own", "staff", "all")] == [3, 2, 5]
    page_two, total = _log(identity_database, patient, "all", page=2, page_size=2)
    assert total == 5 and [item["occurred_at"] for item in page_two] == [(NOW + 4 * M).isoformat(), (NOW + 3 * M).isoformat()]
    last, total = _log(identity_database, patient, "all", page=3, page_size=2)
    assert total == 5 and [item["occurred_at"] for item in last] == [(NOW + M).isoformat()]
    with identity_database() as db:
        after = [(r.id, r.event_code, r.actor_user_id, r.active_role_code, r.occurred_at) for r in db.scalars(
            select(AuditEvent).where(AuditEvent.event_code != "PRIVACY_ACCESS_LOG_READ").order_by(AuditEvent.id))]
    assert after == before


def test_http_own_flag_comes_from_the_server_under_the_runtime_role(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    user_id = create_user(identity_database, email="c042.log.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = fixture.organization_id
    _window(identity_database, fixture.patient_id, user_id, fixture.principal.user_id, NOW - H)
    _event(identity_database, NOW - M, fixture.principal.user_id, "RECEPTION", "Patient", fixture.patient_public_id)
    with TestClient(application(runtime_settings)) as client:
        assert client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": "c042.log.patient@example.com", "password": PASSWORD, "account_context": "PATIENT"}).status_code == 200
        assert client.get("/api/v2/patients/me").status_code == 200  # a real own read, written by the service
        every = client.get("/api/v2/patients/me/access-log?page=1&page_size=25&actor=all")
        assert every.status_code == 200, every.text
        assert sorted((item["actor_role"], item["own"]) for item in every.json()["items"]) == [("PATIENT", True), ("RECEPTION", False)]
        own = client.get("/api/v2/patients/me/access-log?page=1&page_size=25&actor=own").json()
        assert [(item["actor_role"], item["own"]) for item in own["items"]] == [("PATIENT", True)]
