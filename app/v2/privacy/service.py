"""Purpose-aware Privacy Core commands and Patient-owned projections."""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import and_, func, or_, select

from app.v2.clinical.models import Encounter
from app.v2.documents.models import Document, DocumentLink
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.reports.models import Report, ReportVersion
from app.v2.reports.service import RELEASED_VERSION_STATUSES, released_report
from app.v2.shared.http import require_if_match


STAFF_COLLECTION_CHANNELS = frozenset({"IN_PERSON", "PHONE"})
HISTORY_LIMIT = 100

PATIENT_VISIBLE_ACCESS_EVENTS = frozenset(
    {"PATIENT_RECORD_READ", "DOSSIER_READ", "REPORT_READ", "DOCUMENT_DOWNLOAD"}
)


class PrivacyService:
    def __init__(self, clock, audit):
        self.clock = clock
        self.audit = audit

    @staticmethod
    def _own_patient(db, principal) -> Patient:
        if principal.active_role_code != "PATIENT":
            raise ForbiddenError()
        patient = db.scalar(
            select(Patient)
            .join(PatientAccountLink, PatientAccountLink.patient_id == Patient.id)
            .where(
                PatientAccountLink.user_id == principal.user_id,
                PatientAccountLink.status == "ACTIVE",
            )
        )
        if patient is None:
            raise ResourceNotFoundError()
        return patient

    def create_notice(self, db, principal, *, version_code, title, body, request_id=None):
        if not principal.has("privacy.notice.manage") or principal.organization_id is None:
            raise ForbiddenError()
        with db.begin():
            organization = db.get(Organization, principal.organization_id)
            if organization is None or organization.status != "ACTIVE":
                raise ResourceNotFoundError()
            row = PrivacyNoticeVersion(
                organization_id=organization.id,
                version_code=version_code,
                title=title,
                body=body,
                status="DRAFT",
                created_by=principal.user_id,
                created_at=self.clock.now(),
            )
            db.add(row)
            db.flush()
            self._audit(db, principal, "PRIVACY_NOTICE_CREATED", "PrivacyNoticeVersion", row.public_id, request_id)
        return row

    def publish_notice(self, db, principal, *, public_id, if_match, request_id=None):
        if not principal.has("privacy.notice.manage") or principal.organization_id is None:
            raise ForbiddenError()
        with db.begin():
            existing = list(db.scalars(
                select(PrivacyNoticeVersion)
                .where(
                    PrivacyNoticeVersion.organization_id == principal.organization_id,
                    PrivacyNoticeVersion.status == "PUBLISHED",
                )
                .with_for_update()
            ))
            row = db.scalar(
                select(PrivacyNoticeVersion).where(
                    PrivacyNoticeVersion.public_id == public_id,
                    PrivacyNoticeVersion.organization_id == principal.organization_id,
                ).with_for_update()
            )
            if row is None:
                raise ResourceNotFoundError()
            expected = require_if_match(if_match, "privacy-notice", row.public_id)
            if expected != row.version:
                raise PreconditionFailedError()
            if row.status != "DRAFT":
                raise InvalidStateError()
            now = self.clock.now()
            for previous in existing:
                previous.status = "RETIRED"
                previous.retired_at = now
                previous.version += 1
            row.status = "PUBLISHED"
            row.published_at = now
            row.version += 1
            self._audit(db, principal, "PRIVACY_NOTICE_PUBLISHED", "PrivacyNoticeVersion", row.public_id, request_id)
        return row

    def current_notice(self, db, principal):
        if principal.organization_id is None:
            raise ForbiddenError()
        return db.scalar(
            select(PrivacyNoticeVersion)
            .where(
                PrivacyNoticeVersion.organization_id == principal.organization_id,
                PrivacyNoticeVersion.status == "PUBLISHED",
            )
            .order_by(PrivacyNoticeVersion.published_at.desc(), PrivacyNoticeVersion.public_id.desc())
            .limit(1)
        )

    def record_consent(
        self, db, principal, *, patient_public_id, notice_public_id, purpose_code,
        decision, collection_channel, correction_of=None, reason_code=None, request_id=None,
    ):
        if not principal.has("privacy.consent.collect") or principal.organization_id is None:
            raise ForbiddenError()
        if collection_channel not in STAFF_COLLECTION_CHANNELS:
            # C03.1 F34 / review C1: PORTAL is the Patient's own channel; staff record only in person or by phone.
            raise InvalidStateError()
        with db.begin():
            patient = db.scalar(
                select(Patient).where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    Patient.status == "ACTIVE",
                ).with_for_update()
            )
            if patient is None:
                raise ResourceNotFoundError()
            notice = db.scalar(
                select(PrivacyNoticeVersion).where(
                    PrivacyNoticeVersion.public_id == notice_public_id,
                    PrivacyNoticeVersion.organization_id == principal.organization_id,
                    PrivacyNoticeVersion.status == "PUBLISHED",
                )
            )
            if notice is None:
                raise ResourceNotFoundError()
            superseded = None
            status = decision
            if correction_of is not None:
                # Consent writers already hold the patient lock. Evidence rows are append-only.
                superseded = db.scalar(
                    select(ConsentRecord).where(
                        ConsentRecord.public_id == correction_of,
                        ConsentRecord.patient_id == patient.id,
                        ConsentRecord.purpose_code == purpose_code,
                    )
                )
                if superseded is None or not reason_code:
                    raise InvalidStateError()
                status = "CORRECTED"
            row = ConsentRecord(
                patient_id=patient.id,
                privacy_notice_version_id=notice.id,
                actor_user_id=principal.user_id,
                status=status,
                decision=decision,
                purpose_code=purpose_code,
                collection_channel=collection_channel,
                reason_code=reason_code,
                supersedes_id=superseded.id if superseded else None,
                recorded_at=self.clock.now(),
            )
            db.add(row)
            db.flush()
            self._audit(db, principal, "CONSENT_RECORDED", "Patient", patient.public_id, request_id, reason_code)
        return row

    @staticmethod
    def _current_ids(records):
        """C03.1 F34 / review C3: current record per purpose. A correction takes the place of the record it corrects
        (its position is the (recorded_at, id) of the first record of its correction chain), so correcting an older
        record never overrides a newer decision. Within a chain the deepest correction wins (chain depth as the second key,
        not the clock: review SEC-C031-03), so a corrected record is never current and the input order does not matter."""
        by_id = {record.id: record for record in records}

        def position(record):
            root, depth = record, 0
            while root.supersedes_id in by_id:
                root, depth = by_id[root.supersedes_id], depth + 1
            return root.recorded_at, root.id, depth

        current = {}
        for record in records:
            best = current.get(record.purpose_code)
            if best is None or position(record) > position(by_id[best]):
                current[record.purpose_code] = record.id
        return current

    def patient_consents(self, db, principal, *, patient_public_id, request_id=None):
        """C03.1 F34: Reception read of a patient's consents (permission-matrix: Reception "raccolta e stato").
        Organization scope; current state per purpose and the newest HISTORY_LIMIT records; never the operator; one
        CONSENT_HISTORY_READ audit per read. Purposes without records are not listed (no purpose catalogue, C2)."""
        if (principal.active_role_code != "RECEPTION" or not principal.has("privacy.consent.collect")
                or principal.organization_id is None):
            raise ForbiddenError()
        with db.begin():
            patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id,
                                                      Patient.organization_id == principal.organization_id))
            if patient is None:
                raise ResourceNotFoundError()
            statement = (
                select(ConsentRecord, PrivacyNoticeVersion.version_code)
                .join(PrivacyNoticeVersion, PrivacyNoticeVersion.id == ConsentRecord.privacy_notice_version_id)
                .where(ConsentRecord.patient_id == patient.id)
            )
            records = db.execute(statement.order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())).all()
            corrected_ids = {record.supersedes_id for record, _version in records if record.supersedes_id is not None}
            current_ids = set(self._current_ids([record for record, _version in records]).values())
            self._audit(db, principal, "CONSENT_HISTORY_READ", "Patient", patient.public_id, request_id)

        def item(record, notice_version):
            return {
                "public_id": str(record.public_id),
                "notice_version": notice_version,
                "status": record.status,
                "decision": record.decision,
                "purpose_code": record.purpose_code,
                "collection_channel": record.collection_channel,
                "reason_code": record.reason_code,
                "recorded_at": record.recorded_at.isoformat(),
                "superseded": record.id in corrected_ids,
            }

        current = sorted((item(r, v) for r, v in records if r.id in current_ids), key=lambda x: x["purpose_code"])
        return {
            "current": [{k: v for k, v in entry.items() if k != "superseded"} for entry in current],
            "history": [item(r, v) for r, v in records[:HISTORY_LIMIT]],
            "history_total": len(records),
        }

    def consent_history(self, db, principal, *, page, page_size, request_id=None):
        with db.begin():
            patient = self._own_patient(db, principal)
            statement = (
                select(ConsentRecord, PrivacyNoticeVersion.version_code)
                .join(PrivacyNoticeVersion, PrivacyNoticeVersion.id == ConsentRecord.privacy_notice_version_id)
                .where(ConsentRecord.patient_id == patient.id)
            )
            rows = db.execute(
                statement.order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.public_id.desc())
                .offset((page - 1) * page_size).limit(page_size)
            ).all()
            total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
            self._audit(db, principal, "CONSENT_HISTORY_READ", "Patient", patient.public_id, request_id)
        return [
            {
                "public_id": str(record.public_id),
                "notice_version": notice_version,
                "status": record.status,
                "decision": record.decision,
                "purpose_code": record.purpose_code,
                "collection_channel": record.collection_channel,
                "reason_code": record.reason_code,
                "recorded_at": record.recorded_at.isoformat(),
            }
            for record, notice_version in rows
        ], total

    def access_log(self, db, principal, *, page, page_size, request_id=None):
        with db.begin():
            patient = self._own_patient(db, principal)
            encounter_ids = select(Encounter.public_id).where(Encounter.patient_id == patient.id)
            # review S-F6: events on never-released reports (author-private drafts) are not disclosed
            report_ids = select(Report.public_id).where(Report.patient_id == patient.id, released_report())
            document_ids = (
                select(Document.public_id)
                .join(DocumentLink, DocumentLink.document_id == Document.id)
                .outerjoin(ReportVersion, ReportVersion.id == DocumentLink.report_version_id)
                .outerjoin(Report, Report.id == ReportVersion.report_id)
                .where(
                    or_(
                        DocumentLink.patient_id == patient.id,
                        # Lotto 4 / L3-BL-C1: only attachments of a released version (FINAL/AMENDED); a draft attachment,
                        # also of a report invalidated before release, is not disclosed. Encounter-linked documents are
                        # never shown to the Patient, so their accesses are not listed either (BY DESIGN).
                        and_(Report.patient_id == patient.id, ReportVersion.status.in_(RELEASED_VERSION_STATUSES)),
                    ),
                    DocumentLink.status == "ACTIVE",
                )
            )
            # Runtime has column-level audit grants. Never load the ORM entity:
            # its private source_ip_hash/actor_session_id are intentionally denied.
            statement = select(
                AuditEvent.occurred_at,
                AuditEvent.event_code,
                AuditEvent.active_role_code,
            ).where(
                AuditEvent.event_code.in_(PATIENT_VISIBLE_ACCESS_EVENTS),
                AuditEvent.outcome == "SUCCESS",  # review S-F2: a refused attempt is not an access to the record
                or_(
                    and_(AuditEvent.target_type == "Patient", AuditEvent.target_public_id == patient.public_id),
                    and_(AuditEvent.target_type == "Encounter", AuditEvent.target_public_id.in_(encounter_ids)),
                    and_(AuditEvent.target_type == "Report", AuditEvent.target_public_id.in_(report_ids)),
                    and_(AuditEvent.target_type == "Document", AuditEvent.target_public_id.in_(document_ids)),
                ),
            )
            total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
            rows = list(db.execute(
                statement.order_by(AuditEvent.occurred_at.desc(), AuditEvent.public_id.desc())
                .offset((page - 1) * page_size).limit(page_size)
            ))
            self._audit(db, principal, "PRIVACY_ACCESS_LOG_READ", "Patient", patient.public_id, request_id)
        return [
            {
                "occurred_at": row.occurred_at.isoformat(),
                "event_code": row.event_code,
                "actor_role": row.active_role_code,
            }
            for row in rows
        ], total

    def _audit(self, db, principal, code, target_type, target_public_id, request_id, reason=None):
        self.audit.append(
            db,
            event_code=code,
            outcome="SUCCESS",
            actor_user_id=principal.user_id,
            actor_session_id=principal.session_id,
            active_role_code=principal.active_role_code,
            target_type=target_type,
            target_public_id=target_public_id,
            request_id=request_id,
            metadata={"reason_code": reason} if reason else {},
        )
