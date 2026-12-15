"""Real PostgreSQL report races, immutable history and private byte storage."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID, uuid4
import tempfile
import pytest
from sqlalchemy import select, text, func
from sqlalchemy.exc import DBAPIError
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.reports.models import Report, ReportVersion
from app.v2.reports.service import ReportService
from app.v2.documents.service import DocumentService
from app.v2.documents.models import Document
from app.v2.documents.storage import PrivateDocumentStorage, StorageError
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from tests_v2.test_encounters import checked_in

PDF = b'%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF'


def test_document_openapi_requires_a_binary_multipart_file(runtime_settings):
    from tests_v2.test_api_maturity import app

    schema = app(runtime_settings).openapi()
    request_body = schema["paths"]["/api/v2/documents"]["post"]["requestBody"]
    assert request_body["required"] is True
    assert set(request_body["content"]) == {"multipart/form-data"}
    ref = request_body["content"]["multipart/form-data"]["schema"]["$ref"]
    assert ref.startswith("#/components/schemas/")
    multipart = schema["components"]["schemas"][ref.rsplit("/", 1)[1]]
    assert set(multipart["required"]) == {"target_type", "target_public_id", "kind", "file"}
    assert multipart["properties"]["file"] == {
        "type": "string", "format": "binary", "title": "File",
    }


def setup_report(factory):
    fixture, doctor, appointments, relationships, encounters, appointment, encounter = checked_in(factory)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read", "document.upload", "document.read"})
    with factory() as db:
        encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)
    service = ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, relationships))
    with factory() as db:
        row = service.create(db, doctor, encounter_public_id=encounter.public_id, report_type="CLINICAL", body="Synthetic clinical result", request_id=None)
    return fixture, doctor, service, row

def change(factory, service, principal, row, action, **kwargs):
    with factory() as db:
        return service.mutate(db, principal, public_id=row.public_id, expected_version=row.version, action=action, **kwargs)

def test_report_lifecycle_provenance_and_db_immutability(identity_database):
    _, doctor, service, row = setup_report(identity_database)
    row = change(identity_database, service, doctor, row, "finalize")
    with identity_database() as db:
        version = db.get(ReportVersion, row.current_version_id)
        original = (version.id, version.body, version.recorded_at)
    for operation in ("UPDATE report_versions SET body='tampered' WHERE id=:id", "DELETE FROM report_versions WHERE id=:id"):
        with identity_database.begin() as db, pytest.raises(DBAPIError):
            db.execute(text(operation), {"id": original[0]})
    row = change(identity_database, service, doctor, row, "amendments", body="Corrected result", reason_code="CORRECTION", base_version=1)
    with identity_database() as db:
        versions = list(db.scalars(select(ReportVersion).order_by(ReportVersion.version_no)))
        assert len(versions) == 2
        assert (versions[0].id, versions[0].body, versions[0].recorded_at) == original
        assert versions[1].based_on_id == original[0]
        assert versions[1].activity == "AMEND"
        assert versions[1].agent_user_id == doctor.user_id
    row = change(identity_database, service, doctor, row, "entered-in-error", reason_code="WRONG_REPORT")
    assert row.status == "ENTERED_IN_ERROR"
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ReportVersion)) == 2

@pytest.mark.parametrize("action", ["draft", "finalize", "amendments"])
def test_report_concurrent_edits_have_one_winner(identity_database, action):
    _, doctor, service, row = setup_report(identity_database)
    kwargs = {"body": "Changed"} if action == "draft" else {}
    if action == "amendments":
        row = change(identity_database, service, doctor, row, "finalize")
        kwargs = {"body": "Correction", "reason_code": "CORRECTION", "base_version": 1}
    def attempt(_):
        try:
            change(identity_database, service, doctor, row, action, **kwargs)
            return True
        except PreconditionFailedError:
            return False
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, range(2))) == 1

@pytest.mark.parametrize("role", ["PATIENT", "NURSE", "RECEPTION", "SYSADMIN", "AUDITOR", "HEALTH_MANAGER"])
def test_report_body_denies_unrelated_roles(identity_database, role):
    _, doctor, service, row = setup_report(identity_database)
    outsider = replace(doctor, active_role_code=role)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        service.read(db, outsider, row.public_id)

def test_report_cross_org_and_audit_rollback(identity_database, monkeypatch):
    _, doctor, service, row = setup_report(identity_database)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        service.read(db, replace(doctor, organization_id=999999), row.public_id)
    def fail(*args, **kwargs): raise RuntimeError("audit unavailable")
    monkeypatch.setattr(service.audit, "append", fail)
    with pytest.raises(RuntimeError): change(identity_database, service, doctor, row, "finalize")
    with identity_database() as db:
        assert db.get(Report, row.id).status == "DRAFT"
        assert db.get(ReportVersion, row.current_version_id).status == "DRAFT"

def test_storage_private_paths_hash_tamper_and_collision(tmp_path):
    storage = PrivateDocumentStorage(tmp_path, "test")
    stored = storage.store(PDF, "clinical.pdf", "application/pdf", uuid4())
    duplicate = storage.store(PDF, "clinical.pdf", "application/pdf", uuid4())
    changed = storage.store(
        PDF.replace(b"%%EOF", b"% changed\n%%EOF"),
        "clinical.pdf",
        "application/pdf",
        uuid4(),
    )
    assert duplicate.sha256 == stored.sha256
    assert changed.sha256 != stored.sha256
    assert storage.read(stored) == PDF
    assert storage.probe()
    assert not storage.path(stored.key).is_relative_to(Path.cwd())
    storage.path(stored.key).write_bytes(b"tampered")
    with pytest.raises(StorageError): storage.read(stored)
    with pytest.raises(StorageError): storage.remove_owned(stored)
    assert storage.path(stored.key).read_bytes() == b"tampered"
    with pytest.raises(StorageError): storage.path("../../frontend/document.pdf")
    with pytest.raises(StorageError): PrivateDocumentStorage(Path.cwd()/"frontend", "test")

@pytest.mark.parametrize("data,name,mime", [(b"", "file.pdf", "application/pdf"), (PDF, "../a.pdf", "application/pdf"), (PDF, "x.png", "image/png"), (PDF+b"<script>", "x.pdf", "application/pdf"), (b"x"*(10485760+1), "x.pdf", "application/pdf")], ids=["empty", "traversal", "spoof", "polyglot", "oversize"])
def test_document_format_rejection(tmp_path, data, name, mime):
    storage = PrivateDocumentStorage(tmp_path, "test")
    with pytest.raises(StorageError): storage.store(data, name, mime, uuid4())

def test_document_upload_download_tamper_quarantine(identity_database, tmp_path):
    _, doctor, reports, row = setup_report(identity_database)
    row = change(identity_database, reports, doctor, row, "finalize")
    with identity_database() as db:
        version_public_id = db.get(ReportVersion, row.current_version_id).public_id
    storage = PrivateDocumentStorage(tmp_path, "test")
    documents = DocumentService(reports.clock, reports.audit, reports, storage)
    with identity_database() as db:
        result = documents.upload(db, doctor, target_type="ReportVersion", target_public_id=version_public_id, kind="CLINICAL", category=None, data=PDF, filename="report.pdf", declared_mime="application/pdf")
    from uuid import UUID
    public_id = UUID(result["public_id"])
    with identity_database() as db:
        assert documents.download(db, doctor, public_id)[0] == PDF
    with identity_database() as db:
        document = db.scalar(select(Document).where(Document.public_id == public_id))
        storage.path(document.storage_key).write_bytes(b"bad")
    with identity_database() as db, pytest.raises(InvalidStateError): documents.download(db, doctor, public_id)
    with identity_database() as db:
        assert db.get(Document, document.id).status == "QUARANTINED"

def test_document_permission_and_kind_policy(identity_database, tmp_path):
    fixture, _doctor, reports, _row = setup_report(identity_database)
    storage = PrivateDocumentStorage(tmp_path, "test")
    documents = DocumentService(reports.clock, reports.audit, reports, storage)
    reception = replace(
        fixture.principal,
        permissions=fixture.principal.permissions | {"document.upload", "document.read"},
    )
    with identity_database() as db:
        result = documents.upload(
            db,
            reception,
            target_type="Patient",
            target_public_id=fixture.patient_public_id,
            kind="ADMINISTRATIVE",
            category="CONSENT",
            data=PDF,
            filename="consent.pdf",
            declared_mime="application/pdf",
        )
    from uuid import UUID
    with identity_database() as db:
        assert documents.download(db, reception, UUID(result["public_id"]))[0] == PDF
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.upload(
            db,
            reception,
            target_type="Patient",
            target_public_id=fixture.patient_public_id,
            kind="CLINICAL",
            category=None,
            data=PDF,
            filename="clinical.pdf",
            declared_mime="application/pdf",
        )
    with identity_database() as db, pytest.raises(ForbiddenError):
        documents.download(
            db,
            replace(reception, permissions=frozenset()),
            UUID(result["public_id"]),
        )

def test_document_commit_failure_cleans_only_owned_bytes(identity_database, tmp_path, monkeypatch):
    _, doctor, reports, row = setup_report(identity_database)
    with identity_database() as db: version_id = db.get(ReportVersion, row.current_version_id).public_id
    storage = PrivateDocumentStorage(tmp_path, "test")
    documents = DocumentService(reports.clock, reports.audit, reports, storage)
    sentinel = tmp_path/"sentinel"; sentinel.write_bytes(b"preserve")
    monkeypatch.setattr(documents.audit, "append", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("audit failure")))
    with identity_database() as db, pytest.raises(RuntimeError):
        documents.upload(db, doctor, target_type="ReportVersion", target_public_id=version_id, kind="CLINICAL", category=None, data=PDF, filename="a.pdf", declared_mime="application/pdf")
    assert sentinel.read_bytes() == b"preserve"
    assert list(tmp_path.rglob("*.pdf")) == []

def test_document_archive_preserves_bytes_and_restore_verifies_hash(identity_database, tmp_path):
    # C07 DEC-C07-12 (adapted): the Health Manager may no longer archive a FINAL report attachment (refusal pinned in
    # test_c07_document_lifecycle.py); the archive/restore invariants are kept on an ADMINISTRATIVE patient document,
    # archived by an organization-wide manager and read back by the uploader (Reception).
    fixture, _doctor, reports, _row = setup_report(identity_database)
    storage = PrivateDocumentStorage(tmp_path, "test")
    documents = DocumentService(reports.clock, reports.audit, reports, storage)
    reader = replace(fixture.principal, permissions=fixture.principal.permissions | {"document.upload", "document.read"})
    with identity_database() as db:
        uploaded = documents.upload(
            db, reader, target_type="Patient", target_public_id=fixture.patient_public_id,
            kind="ADMINISTRATIVE", category="CONSENT", data=PDF, filename="archive.pdf",
            declared_mime="application/pdf",
        )
    public_id = UUID(uploaded["public_id"])
    manager = replace(
        fixture.principal,
        active_role_code="HEALTH_MANAGER",
        location_id=None,
        permissions=fixture.principal.permissions | {"document.lifecycle.manage"},
    )
    with identity_database() as db:
        archived = documents.change_lifecycle(
            db, manager, public_id=public_id, action="archive", expected_version=1,
            reason_code="RETENTION_POLICY", request_id=None,
        )
        row = db.scalar(select(Document).where(Document.public_id == public_id))
        stored_path = storage.path(row.storage_key)
        assert archived["status"] == "ARCHIVED" and stored_path.read_bytes() == PDF
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        documents.download(db, reader, public_id)
    with identity_database() as db:
        restored = documents.change_lifecycle(
            db, manager, public_id=public_id, action="restore", expected_version=2,
            reason_code="ARCHIVE_REVERSED", request_id=None,
        )
        assert restored["status"] == "AVAILABLE"
    with identity_database() as db:
        assert documents.download(db, reader, public_id)[0] == PDF

def test_report_api_etag_patient_visibility_and_document_headers(identity_database, runtime_settings):
    from fastapi.testclient import TestClient
    from tests_v2.test_patient_portal import _app, _login, ORIGIN
    from app.v2.identity.delivery import InMemoryIdentityDelivery
    from tests_v2.identity_support import create_user, NOW
    from app.v2.patients.models import PatientAccountLink
    from app.v2.organization.models import Patient
    fixture, doctor, service, row = setup_report(identity_database)
    user_id = create_user(identity_database, email="report.patient@example.com")
    other_user_id = create_user(identity_database, email="other.report.patient@example.com")
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id,user_id=user_id,status="ACTIVE",created_at=NOW,created_by=doctor.user_id,activated_at=NOW))
        other = Patient(
            organization_id=fixture.organization_id,
            first_name="Other",
            last_name="Patient",
            date_of_birth=date(1990, 1, 1),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(other); db.flush()
        db.add(PatientAccountLink(patient_id=other.id,user_id=other_user_id,status="ACTIVE",created_at=NOW,created_by=doctor.user_id,activated_at=NOW))
    application = _app(runtime_settings, InMemoryIdentityDelivery(), service.clock)
    with TestClient(application) as patient:
        _login(patient,"report.patient@example.com")
        assert patient.get(f"/api/v2/reports/{row.public_id}").status_code == 404
    with TestClient(application) as client:
        context = _login(client,"doctor.encounter@example.com")
        headers = {**ORIGIN,"X-CSRF-Token":context["csrf_token"]}
        path=f"/api/v2/reports/{row.public_id}"
        detail=client.get(path); assert detail.status_code==200
        for etag, expected in [(None,428),('bad',412),('"report:wrong:1"',412)]:
            response=client.patch(path+"/draft",headers={**headers,**({"If-Match":etag} if etag else {})},json={"body":"change"})
            assert response.status_code==expected
        final=client.post(path+"/finalize",headers={**headers,"If-Match":detail.headers["etag"]})
        assert final.status_code==200,final.text
        assert client.post(path+"/finalize",headers={**headers,"If-Match":detail.headers["etag"]}).status_code==412
        version_id=client.get(path).json()["data"]["versions"][0]["public_id"]
        fields = {"target_type": "ReportVersion", "target_public_id": version_id, "kind": "CLINICAL"}
        missing = client.post("/api/v2/documents", headers=headers, files={
            name: (None, value) for name, value in fields.items()
        })
        assert missing.request.headers["content-type"].startswith("multipart/form-data; boundary=")
        assert missing.status_code == 422
        assert client.post("/api/v2/documents", headers=headers, json=fields).status_code == 422
        assert client.post(
            "/api/v2/documents", headers=headers, data=fields,
            files={"file": ("report.pdf", b"synthetic text", "application/pdf")},
        ).status_code == 415
        files = {"file": ("report.pdf", PDF, "application/pdf")}
        upload = client.post("/api/v2/documents", headers=headers, data=fields, files=files)
        assert upload.status_code==201,upload.text
        doc_id=upload.json()["data"]["public_id"]
    with TestClient(application) as other_patient:
        _login(other_patient,"other.report.patient@example.com")
        assert other_patient.get(path).status_code==404
        assert other_patient.get(f"/api/v2/documents/{doc_id}/content").status_code==404
    with TestClient(application) as patient:
        context = _login(patient, "report.patient@example.com")
        headers = {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}
        assert patient.post("/api/v2/documents", headers=headers, data=fields, files=files).status_code == 403
        detail=patient.get(path);assert detail.status_code==200
        content=patient.get(f"/api/v2/documents/{doc_id}/content")
        assert content.status_code==200 and content.content==PDF
        assert content.headers["x-content-type-options"]=="nosniff"
        assert "no-store" in content.headers["cache-control"]
        assert "attachment" in content.headers["content-disposition"]
        with identity_database.begin() as db:
            link=db.scalar(select(PatientAccountLink).where(PatientAccountLink.user_id==user_id));link.status="REVOKED";link.revoked_at=NOW
        # C04.1 F34 (ADR-003, IDN-INV-01): the revoked link now ends the live session itself (401), not only the data
        # reads (previously 404). Neither the report nor its document is reachable afterwards.
        assert patient.get(path).status_code==401
        assert patient.get(f"/api/v2/documents/{doc_id}/content").status_code==401

def test_report_draft_queue_filters_before_pagination(identity_database):
    _, doctor, service, draft = setup_report(identity_database)
    with identity_database.begin() as db:
        for index in range(1, 28):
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
        recent, total = service.list(db, doctor, page_size=25)
        assert total == 28 and all(row["status"] == "FINAL" for row in recent)
        rows, total = service.list(db, doctor, page_size=1, status="DRAFT")
        assert total == 1 and [row["public_id"] for row in rows] == [str(draft.public_id)]
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        service.list(db, replace(doctor, organization_id=999999), page_size=1, status="DRAFT")
