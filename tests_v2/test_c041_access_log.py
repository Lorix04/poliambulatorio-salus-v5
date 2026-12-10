"""C04.1 F49 (+F37): the Patient access log keeps the patient's own reads («Tu») and filters them server-side.

actor=staff (default: accesses by the operators), actor=own (the patient's own reads), actor=all. The filter applies
before count and paging; nothing is removed from the internal audit. F37: an access to a document stays listed after its
link to this patient is revoked, unless the document is now actively linked to another target. Synthetic data only.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.clinical.models import Encounter
from app.v2.documents.models import DocumentLink
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.service import PrivacyService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD, create_user
from tests_v2.l2_support import documents_for, role_permissions, upload_to_current_version
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_f32_projections import ORIGIN, application
from tests_v2.test_reports_documents import change, setup_report


def _privacy():
    clock = FrozenClock(NOW)
    return PrivacyService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))


def _link(factory, fixture):
    with factory.begin() as db:
        if db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.patient_id == fixture.patient_id)) is None:
            db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=fixture.principal.user_id, status="ACTIVE",
                                      created_at=NOW, created_by=fixture.principal.user_id, activated_at=NOW))
    return replace(fixture.principal, active_role_code="PATIENT",
                   permissions=role_permissions(factory, "PATIENT") | {"privacy.read.own"})


def _reads(factory, fixture, roles, actor_user_id=None):
    """One PATIENT_RECORD_READ per role on the fixture patient, as the services write them.
    C04.2 F49 adaptation: the actor can be given, because «own» now requires the signed-in account itself."""
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    with factory.begin() as db:
        public_id = db.scalar(select(Patient.public_id).where(Patient.id == fixture.patient_id))
        for role in roles:
            writer.append(db, event_code="PATIENT_RECORD_READ", outcome="SUCCESS",
                          actor_user_id=actor_user_id or fixture.principal.user_id,
                          active_role_code=role, target_type="Patient", target_public_id=public_id)


def _log(factory, patient, actor, page_size=100, page=1):
    with factory() as db:
        return _privacy().access_log(db, patient, page=page, page_size=page_size, actor=actor)


def test_the_filter_separates_operators_and_own_reads_before_count_and_paging(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = _link(identity_database, fixture)
    _reads(identity_database, fixture, ["RECEPTION", "PATIENT", "DOCTOR", "PATIENT", "PATIENT"])
    staff, staff_total = _log(identity_database, patient, "staff")
    own, own_total = _log(identity_database, patient, "own")
    every, every_total = _log(identity_database, patient, "all")
    assert (staff_total, own_total, every_total) == (2, 3, 5)
    assert {i["actor_role"] for i in staff} == {"RECEPTION", "DOCTOR"}
    assert {i["actor_role"] for i in own} == {"PATIENT"}
    page_two, total = _log(identity_database, patient, "own", page_size=2, page=2)
    assert total == 3 and len(page_two) == 1  # paging runs on the filtered statement
    # reading the log never lists itself, and nothing was removed from the internal audit
    assert all(i["event_code"] != "PRIVACY_ACCESS_LOG_READ" for i in every)
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(
            AuditEvent.event_code == "PATIENT_RECORD_READ")) == 5


def test_http_default_is_operators_and_an_unknown_filter_is_refused(identity_database, runtime_settings):
    fixture = build_scheduling_fixture(identity_database)
    user_id = create_user(identity_database, email="c041.log.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=user_id, status="ACTIVE", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW))
    from app.v2.identity.models import UserRole
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user_id)).organization_id = fixture.organization_id
    _reads(identity_database, fixture, ["RECEPTION"])
    # C04.2 F49 adaptation: the patient's own read is written with the patient account as actor (as PatientService does);
    # a PATIENT-role read by another account is no longer the patient's own (test_c042_access_log.py).
    _reads(identity_database, fixture, ["PATIENT"], actor_user_id=user_id)
    with TestClient(application(runtime_settings)) as client:
        assert client.post("/api/v2/auth/login", headers=ORIGIN, json={
            "email": "c041.log.patient@example.com", "password": PASSWORD, "account_context": "PATIENT"}).status_code == 200
        default = client.get("/api/v2/patients/me/access-log?page=1&page_size=25").json()
        assert {i["actor_role"] for i in default["items"]} == {"RECEPTION"}
        own = client.get("/api/v2/patients/me/access-log?page=1&page_size=25&actor=own").json()
        assert {i["actor_role"] for i in own["items"]} == {"PATIENT"}  # the login itself is no record read
        assert client.get("/api/v2/patients/me/access-log?actor=everyone").status_code == 422


def test_f37_a_revoked_document_link_keeps_the_access_unless_the_document_moved_elsewhere(identity_database, tmp_path):
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db:
        documents.download(db, author, document, acknowledge_invalidated=False)
    patient = _link(identity_database, fixture)
    downloads = lambda: [i for i in _log(identity_database, patient, "all")[0] if i["event_code"] == "DOCUMENT_DOWNLOAD"]
    assert len(downloads()) == 1
    with identity_database.begin() as db:
        db.execute(update(DocumentLink).values(status="REVOKED"))
    assert len(downloads()) == 1  # F37: the access the patient could know stays listed
    with identity_database.begin() as db:  # the same document now actively belongs to another target
        link = db.scalar(select(DocumentLink))
        encounter_id = db.scalar(select(Encounter.id))
        db.add(DocumentLink(document_id=link.document_id, encounter_id=encounter_id, status="ACTIVE"))
    assert downloads() == []


@pytest.mark.parametrize("actor", ["staff", "own", "all"])
def test_never_released_reports_stay_hidden_under_every_filter(identity_database, tmp_path, actor):
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    document = upload_to_current_version(identity_database, documents, author, row)
    with identity_database() as db:
        documents.download(db, author, document, acknowledge_invalidated=False)
    patient = _link(identity_database, fixture)
    assert "DOCUMENT_DOWNLOAD" not in {i["event_code"] for i in _log(identity_database, patient, actor)[0]}
