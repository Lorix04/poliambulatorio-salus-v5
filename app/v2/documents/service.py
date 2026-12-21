"""Upload compensation and per-request document access control."""
from sqlalchemy import select
from app.v2.documents.models import Document, DocumentLink
from app.v2.documents.storage import StoredFile, StorageError
from app.v2.identity.errors import DocumentSourceInvalidatedError, ResourceNotFoundError, ForbiddenError, InvalidStateError, PreconditionFailedError
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import Report, ReportVersion
from app.v2.clinical.models import Encounter
from app.v2.shared.idempotency import IdempotencyGuard
from app.v2.shared.scope_denial import OutOfScope, audited_denials, deny_outside_perimeter, replayed_result


class DocumentService:
    def __init__(self, clock, audit, reports, storage):
        self.clock, self.audit, self.reports, self.storage = clock, audit, reports, storage
        self.idempotency = IdempotencyGuard(clock)  # C05.1 FE-50

    def target(self, db, principal, target_type, public_id, kind, *, upload=False):
        if target_type == "ReportVersion":
            version = db.scalar(select(ReportVersion).where(ReportVersion.public_id == public_id))
            report = db.get(Report, version.report_id) if version else None
            if report is None:
                raise OutOfScope()
            self.reports.authorized(db, principal, report.public_id, write=upload)
            if upload and report.status == "ENTERED_IN_ERROR":
                raise InvalidStateError()  # ADR-037: an invalidated report accepts no new documents
            if principal.active_role_code == "PATIENT" and (report.status not in {"FINAL", "AMENDED"} or version.status not in {"FINAL", "AMENDED"}):
                raise OutOfScope()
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
                raise OutOfScope()
            if principal.active_role_code == "RECEPTION" and kind == "ADMINISTRATIVE" and patient.organization_id == principal.organization_id:
                return patient.organization_id, {"patient_id": patient.id}
            if principal.active_role_code == "PATIENT" and not upload:
                binding = db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.user_id == principal.user_id, PatientAccountLink.patient_id == patient.id, PatientAccountLink.status == "ACTIVE"))
                if binding is not None:
                    return patient.organization_id, {"patient_id": patient.id}
            raise OutOfScope()
        raise ResourceNotFoundError()

    def upload(self, db, principal, *, target_type, target_public_id, kind, category, data, filename, declared_mime, request_id=None, idempotency=None):
        if not principal.has("document.upload") or self.storage is None:
            raise ForbiddenError()
        stored = None
        try:
            with audited_denials(self.audit, db, principal, permission_code="document.upload", target_type=target_type,
                                 target_public_id=target_public_id, request_id=request_id), db.begin():
                # C05.1 FE-50: the key is claimed before any byte is stored, so a replay never writes a second file.
                replay = self.idempotency.claim(db, principal, idempotency, resource_type="Document")
                if replay is not None:
                    return self._replayed_upload(db, principal, replay, target_type, target_public_id, kind)
                organization_id, link_values = self.target(db, principal, target_type, target_public_id, kind, upload=True)
                org = db.get(Organization, organization_id)
                stored = self.storage.store(data, filename, declared_mime, org.public_id)
                row = Document(organization_id=organization_id, uploader_user_id=principal.user_id, kind=kind, category=category, display_filename="document."+stored.extension, declared_mime=declared_mime, detected_mime=stored.mime, extension=stored.extension, byte_size=stored.size, sha256=stored.sha256, storage_key=stored.key, status="PENDING_UPLOAD", created_at=self.clock.now())
                db.add(row); db.flush()
                db.add(DocumentLink(document_id=row.id, **link_values))
                self.storage.read(stored)
                row.status = "AVAILABLE"
                self._audit(db, principal, "DOCUMENT_UPLOADED", row, request_id)
                self.idempotency.complete(db, principal, idempotency, resource_type="Document", public_id=row.public_id)
            return self.summary(row)
        except Exception:
            if stored is not None:
                self.storage.remove_owned(stored)
            raise

    def _replayed_upload(self, db, principal, public_id, target_type, target_public_id, kind):
        """C05.1 FE-50: re-authorized like a read of the target; the document must still be linked to it (masked 404)."""
        with replayed_result():
            _organization_id, link_values = self.target(db, principal, target_type, target_public_id, kind)
        row = db.scalar(select(Document).where(Document.public_id == public_id))
        link = None if row is None else db.scalar(select(DocumentLink.id).where(
            DocumentLink.document_id == row.id, DocumentLink.status == "ACTIVE",
            *(getattr(DocumentLink, name) == value for name, value in link_values.items())))
        if link is None or row.status != "AVAILABLE":
            raise ResourceNotFoundError()
        return self.summary(row)

    def download(self, db, principal, public_id, *, request_id=None, acknowledge_invalidated=False):
        if not principal.has("document.read"):
            raise ForbiddenError()
        # Lotto 2 / B6: a refused sensitive read is audited, no clinical content
        with audited_denials(self.audit, db, principal, permission_code="document.read", target_type="Document",
                             target_public_id=public_id, request_id=request_id):
            return self._download(db, principal, public_id, request_id=request_id, acknowledge_invalidated=acknowledge_invalidated)

    def _invalidated_source(self, db, links):
        """Lotto 2 / MB-15: lock (FOR SHARE) the reports behind the document's ReportVersion links and tell whether one is
        ENTERED_IN_ERROR. A concurrent invalidation (FOR UPDATE on the report) waits for this transaction, so the
        decision and the bytes served belong to one consistent state."""
        invalidated = False
        # Lotto 4 / L2-BL-05: an attachment linked directly to an Encounter follows the same rule: the encounter is locked
        # FOR SHARE, so a concurrent encounter invalidation (FOR UPDATE) waits. A document has exactly one target
        # (ck_document_links_one_target + one ACTIVE link), so at most one of the two branches below takes a lock.
        encounter_ids = [link.encounter_id for link in links if link.encounter_id]
        if encounter_ids:
            encounter_statuses = db.scalars(select(Encounter.status).where(Encounter.id.in_(encounter_ids)).order_by(Encounter.id).with_for_update(read=True))
            invalidated = any(status == "ENTERED_IN_ERROR" for status in encounter_statuses)
        version_ids = [link.report_version_id for link in links if link.report_version_id]
        if version_ids:
            report_ids = select(ReportVersion.report_id).where(ReportVersion.id.in_(version_ids))
            statuses = db.scalars(select(Report.status).where(Report.id.in_(report_ids)).order_by(Report.id).with_for_update(read=True))
            invalidated = any(status == "ENTERED_IN_ERROR" for status in statuses) or invalidated
        return invalidated

    def _download(self, db, principal, public_id, *, request_id=None, acknowledge_invalidated=False):
        if principal.active_role_code == "PATIENT":
            acknowledge_invalidated = False  # review S-F3: the historical consultation is a clinician-only act
        failure = False
        refused = False
        with db.begin():
            row = db.scalar(select(Document).where(Document.public_id == public_id).with_for_update())
            if row is None or row.status != "AVAILABLE" or self.storage is None:
                raise OutOfScope()
            links = list(db.scalars(select(DocumentLink).where(DocumentLink.document_id == row.id, DocumentLink.status == "ACTIVE")))
            # review S-F3: lock the linked reports (FOR SHARE) BEFORE deciding visibility, so authorization, the invalidation
            # status and the bytes served all belong to the same state (a concurrent invalidation waits).
            invalidated = self._invalidated_source(db, links)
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
                raise OutOfScope()
            if invalidated and not acknowledge_invalidated:
                # ordinary open of an attachment whose report is now ENTERED_IN_ERROR (e.g. a stale page): refused
                self._audit(db, principal, "DOCUMENT_DOWNLOAD", row, request_id, outcome="DENIED", reason="SOURCE_INVALIDATED")
                refused = True
                data = b""
            else:
                try:
                    data = self.storage.read(StoredFile(row.storage_key, row.byte_size, row.sha256, row.detected_mime, row.extension))
                except StorageError:
                    row.status = "QUARANTINED"; row.version += 1
                    self._audit(db, principal, "DOCUMENT_INTEGRITY_FAILED", row, request_id)
                    failure = True
                    data = b""
                if not failure:
                    self._audit(db, principal, "DOCUMENT_DOWNLOAD", row, request_id,
                                reason="HISTORICAL_ACKNOWLEDGED" if invalidated else None)
            result = (data, row.detected_mime, row.display_filename)
        if refused:
            raise DocumentSourceInvalidatedError()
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
        if principal.location_id is not None:
            # C07 DEC-C07-12 / DEC-C07-01: documents and patients carry no site, so no document lies inside the perimeter
            # of a site-bound Health Manager: the lifecycle is refused and audited.
            deny_outside_perimeter(self.audit, db, principal, permission_code="document.lifecycle.manage",
                                   target_type="Document", target_public_id=public_id, request_id=request_id)
        with audited_denials(self.audit, db, principal, permission_code="document.lifecycle.manage", target_type="Document",
                             target_public_id=public_id, request_id=request_id), db.begin():
            row = db.scalar(select(Document).where(Document.public_id == public_id).with_for_update())
            if row is None or row.organization_id != principal.organization_id:
                raise OutOfScope()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if action == "archive":
                if row.status != "AVAILABLE":
                    raise InvalidStateError()
                # C07 DEC-C07-12: the Health Manager lifecycle is administrative. A clinical document (kind CLINICAL) or a
                # document with an ACTIVE link to an encounter or a report version (FINAL/AMENDED attachments included)
                # is never archived by it; clinical invalidation stays a clinical workflow.
                clinical_link = db.scalar(select(DocumentLink.id).where(
                    DocumentLink.document_id == row.id, DocumentLink.status == "ACTIVE",
                    (DocumentLink.encounter_id.is_not(None)) | (DocumentLink.report_version_id.is_not(None))).limit(1))
                if row.kind == "CLINICAL" or clinical_link is not None:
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
        # C04 D6: display metadata only (the stored name is always the generic document.<ext>); never storage key or hash.
        # C11 D-FIG-54: the upload time tells two attachments apart in the Doctor and Patient lists.
        return {"public_id": str(row.public_id), "kind": row.kind, "category": row.category, "status": row.status, "version": row.version,
                "file_name": row.display_filename, "mime_type": row.detected_mime, "size_bytes": row.byte_size,
                "created_at": row.created_at.isoformat() if row.created_at else None}

    def _audit(self, db, principal, code, row, request_id, *, outcome=None, reason=None):
        outcome = outcome or ("FAILURE" if code == "DOCUMENT_INTEGRITY_FAILED" else "SUCCESS")
        self.audit.append(db, event_code=code, outcome=outcome, actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="Document", target_public_id=row.public_id, request_id=request_id, metadata={"reason_code": reason} if reason else {})
