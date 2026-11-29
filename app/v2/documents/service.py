"""Upload compensation and per-request document access control."""
from sqlalchemy import select
from app.v2.documents.models import Document, DocumentLink
from app.v2.documents.storage import StoredFile, StorageError
from app.v2.identity.errors import ResourceNotFoundError, ForbiddenError, InvalidStateError, PreconditionFailedError
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import Report, ReportVersion
from app.v2.clinical.models import Encounter


class DocumentService:
    def __init__(self, clock, audit, reports, storage):
        self.clock, self.audit, self.reports, self.storage = clock, audit, reports, storage

    def target(self, db, principal, target_type, public_id, kind, *, upload=False):
        if target_type == "ReportVersion":
            version = db.scalar(select(ReportVersion).where(ReportVersion.public_id == public_id))
            report = db.get(Report, version.report_id) if version else None
            if report is None:
                raise ResourceNotFoundError()
            self.reports.authorized(db, principal, report.public_id, write=upload)
            if upload and report.status == "ENTERED_IN_ERROR":
                raise InvalidStateError()  # ADR-037: an invalidated report accepts no new documents
            if principal.active_role_code == "PATIENT" and (report.status not in {"FINAL", "AMENDED"} or version.status not in {"FINAL", "AMENDED"}):
                raise ResourceNotFoundError()
            if kind != "CLINICAL":
                raise InvalidStateError()
            return report.organization_id, {"report_version_id": version.id}
        if target_type == "Encounter":
            context = self.reports.clinical.resolve(db, principal, public_id=public_id, write=upload)
            if kind != "CLINICAL":
                raise InvalidStateError()
            return context.organization_id, {"encounter_id": context.encounter_id}
        if target_type == "Patient":
            patient = db.scalar(select(Patient).where(Patient.public_id == public_id))
            if patient is None:
                raise ResourceNotFoundError()
            if principal.active_role_code == "RECEPTION" and kind == "ADMINISTRATIVE" and patient.organization_id == principal.organization_id:
                return patient.organization_id, {"patient_id": patient.id}
            if principal.active_role_code == "PATIENT" and not upload:
                binding = db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.user_id == principal.user_id, PatientAccountLink.patient_id == patient.id, PatientAccountLink.status == "ACTIVE"))
                if binding is not None:
                    return patient.organization_id, {"patient_id": patient.id}
            raise ResourceNotFoundError()
        raise ResourceNotFoundError()

    def upload(self, db, principal, *, target_type, target_public_id, kind, category, data, filename, declared_mime, request_id=None):
        if not principal.has("document.upload") or self.storage is None:
            raise ForbiddenError()
        stored = None
        try:
            with db.begin():
                organization_id, link_values = self.target(db, principal, target_type, target_public_id, kind, upload=True)
                org = db.get(Organization, organization_id)
                stored = self.storage.store(data, filename, declared_mime, org.public_id)
                row = Document(organization_id=organization_id, uploader_user_id=principal.user_id, kind=kind, category=category, display_filename="document."+stored.extension, declared_mime=declared_mime, detected_mime=stored.mime, extension=stored.extension, byte_size=stored.size, sha256=stored.sha256, storage_key=stored.key, status="PENDING_UPLOAD", created_at=self.clock.now())
                db.add(row); db.flush()
                db.add(DocumentLink(document_id=row.id, **link_values))
                self.storage.read(stored)
                row.status = "AVAILABLE"
                self._audit(db, principal, "DOCUMENT_UPLOADED", row, request_id)
            return self.summary(row)
        except Exception:
            if stored is not None:
                self.storage.remove_owned(stored)
            raise

    def download(self, db, principal, public_id, *, request_id=None):
        if not principal.has("document.read"):
            raise ForbiddenError()
        failure = False
        with db.begin():
            row = db.scalar(select(Document).where(Document.public_id == public_id).with_for_update())
            if row is None or row.status != "AVAILABLE" or self.storage is None:
                raise ResourceNotFoundError()
            links = list(db.scalars(select(DocumentLink).where(DocumentLink.document_id == row.id, DocumentLink.status == "ACTIVE")))
            visible = False
            for link in links:
                model, pk, target_type = (Patient, link.patient_id, "Patient") if link.patient_id else ((Encounter, link.encounter_id, "Encounter") if link.encounter_id else (ReportVersion, link.report_version_id, "ReportVersion"))
                target = db.get(model, pk)
                try:
                    self.target(db, principal, target_type, target.public_id, row.kind)
                    visible = True
                    break
                except ResourceNotFoundError:
                    continue
            if not visible:
                raise ResourceNotFoundError()
            try:
                data = self.storage.read(StoredFile(row.storage_key, row.byte_size, row.sha256, row.detected_mime, row.extension))
            except StorageError:
                row.status = "QUARANTINED"; row.version += 1
                self._audit(db, principal, "DOCUMENT_INTEGRITY_FAILED", row, request_id)
                failure = True
                data = b""
            if not failure:
                self._audit(db, principal, "DOCUMENT_DOWNLOAD", row, request_id)
            result = (data, row.detected_mime, row.display_filename)
        if failure:
            raise InvalidStateError()
        return result

    def change_lifecycle(
        self,
        db,
        principal,
        *,
        public_id,
        action,
        expected_version,
        reason_code,
        request_id=None,
    ):
        """Archive metadata without deleting bytes; restore only verified bytes."""

        if not principal.has("document.lifecycle.manage"):
            raise ForbiddenError()
        with db.begin():
            row = db.scalar(select(Document).where(Document.public_id == public_id).with_for_update())
            if row is None or row.organization_id != principal.organization_id:
                raise ResourceNotFoundError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if action == "archive":
                if row.status != "AVAILABLE":
                    raise InvalidStateError()
                row.status = "ARCHIVED"
                event_code = "DOCUMENT_ARCHIVED"
            elif action == "restore":
                if row.status != "ARCHIVED" or self.storage is None:
                    raise InvalidStateError()
                stored = StoredFile(row.storage_key, row.byte_size, row.sha256, row.detected_mime, row.extension)
                try:
                    self.storage.read(stored)
                except StorageError as exc:
                    raise InvalidStateError() from exc
                row.status = "AVAILABLE"
                event_code = "DOCUMENT_RESTORED"
            else:
                raise InvalidStateError()
            row.version += 1
            self.audit.append(
                db,
                event_code=event_code,
                outcome="SUCCESS",
                actor_user_id=principal.user_id,
                actor_session_id=principal.session_id,
                active_role_code=principal.active_role_code,
                target_type="Document",
                target_public_id=row.public_id,
                request_id=request_id,
                metadata={"reason_code": reason_code},
            )
        return self.summary(row)

    @staticmethod
    def version_links(db, version_id):
        rows = db.scalars(select(Document).join(DocumentLink, DocumentLink.document_id == Document.id).where(DocumentLink.report_version_id == version_id, DocumentLink.status == "ACTIVE", Document.status == "AVAILABLE").order_by(Document.created_at, Document.public_id))
        return [DocumentService.summary(row) for row in rows]

    @staticmethod
    def summary(row):
        return {"public_id": str(row.public_id), "kind": row.kind, "category": row.category, "status": row.status, "version": row.version}

    def _audit(self, db, principal, code, row, request_id):
        self.audit.append(db, event_code=code, outcome="FAILURE" if code == "DOCUMENT_INTEGRITY_FAILED" else "SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="Document", target_public_id=row.public_id, request_id=request_id, metadata={})
