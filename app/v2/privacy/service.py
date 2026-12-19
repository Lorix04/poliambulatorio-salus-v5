"""Purpose-aware Privacy Core commands and Patient-owned projections."""

from __future__ import annotations

from uuid import UUID

from hashlib import sha256

from sqlalchemy import and_, exists, func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from app.v2.clinical.models import Encounter
from app.v2.documents.models import Document, DocumentLink
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    PrivacyNoticeCurrentChangedError,
    ResourceNotFoundError,
)
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.reports.models import Report, ReportVersion
from app.v2.reports.service import RELEASED_VERSION_STATUSES, released_report
from app.v2.shared.http import require_if_match
from app.v2.shared.scope_denial import OutOfScope, absent, audited_denials, deny_outside_perimeter


STAFF_COLLECTION_CHANNELS = frozenset({"IN_PERSON", "PHONE"})
HISTORY_PAGE_SIZE = 25  # C04 PD-11: the consent history is paginated server-side (page size 1..100 at the API)

# C04.1 F49: the access-log filter (applied before count and paging). «staff»: accesses by every role but the patient's
# own (default in the API); «own»: the patient's own reads («Tu»); «all»: both. The internal audit is never filtered.
# C04.2 F49 (C041-F2-2): «own» is decided by identity and link window, never by the role alone (see access_log).
ACCESS_LOG_ACTORS = ("staff", "own", "all")

PATIENT_VISIBLE_ACCESS_EVENTS = frozenset(
    {"PATIENT_RECORD_READ", "DOSSIER_READ", "REPORT_READ", "DOCUMENT_DOWNLOAD"}
)


def publication_key(organization_id: int) -> int:
    payload = f"privacy.notice.publish\x1f{organization_id}".encode()
    unsigned = int.from_bytes(sha256(payload).digest()[:8], "big")
    return unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned


def lock_publication(db, organization_id: int) -> None:
    """C07 DEC-C07-16: every publication of an organization serializes on one transaction advisory lock, so the
    notice in force is compared under the lock, also for the first publication (no PUBLISHED row to lock yet)."""
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": publication_key(organization_id)})


def put_in_force(db, row: PrivacyNoticeVersion, *, now, expected_current: UUID | None) -> None:
    """The only way a DRAFT becomes the notice in force, inside the transaction of the caller: the API and, since C08 (N9), the
    demo generator and the V1 importer. The notice in force must be the one the caller expects (None = none published):
    otherwise nothing changes. Authorization, version check and audit belong to the caller."""
    lock_publication(db, row.organization_id)
    existing = list(db.scalars(
        select(PrivacyNoticeVersion)
        .where(PrivacyNoticeVersion.organization_id == row.organization_id, PrivacyNoticeVersion.status == "PUBLISHED")
        .with_for_update()
    ))
    # DEC-C07-16: the operator confirmed against a specific notice in force. If it changed since, re-read and confirm again.
    # No last-writer-wins.
    if {item.public_id for item in existing} != ({expected_current} if expected_current is not None else set()):
        raise PrivacyNoticeCurrentChangedError()
    for previous in existing:
        previous.status = "RETIRED"
        previous.retired_at = now
        previous.version += 1
    # RV-C07-07 F1: the unique index on PUBLISHED is not deferrable and one flush orders UPDATEs by primary key,
    # so an older draft (lower id) would be written PUBLISHED before the notice in force is RETIRED.
    db.flush()
    row.status = "PUBLISHED"
    row.published_at = now
    row.version += 1
    db.flush()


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

    def publish_notice(self, db, principal, *, public_id, if_match, expected_current_public_id: UUID | None, request_id=None):
        if not principal.has("privacy.notice.manage") or principal.organization_id is None:
            raise ForbiddenError()
        if principal.location_id is not None:
            # C07 DEC-C07-01: the notice applies to the whole organization; a site-bound Health Manager cannot publish it.
            deny_outside_perimeter(self.audit, db, principal, permission_code="privacy.notice.manage",
                                   target_type="PrivacyNoticeVersion", target_public_id=public_id, request_id=request_id)
        try:
            with audited_denials(self.audit, db, principal, permission_code="privacy.notice.manage", target_type="PrivacyNoticeVersion",
                                 target_public_id=public_id, request_id=request_id), db.begin():
                lock_publication(db, principal.organization_id)
                row = db.scalar(
                    select(PrivacyNoticeVersion).where(
                        PrivacyNoticeVersion.public_id == public_id,
                        PrivacyNoticeVersion.organization_id == principal.organization_id,
                    ).with_for_update()
                )
                if row is None:
                    raise OutOfScope()
                expected = require_if_match(if_match, "privacy-notice", row.public_id)
                if expected != row.version:
                    raise PreconditionFailedError()
                if row.status != "DRAFT":
                    raise InvalidStateError()
                put_in_force(db, row, now=self.clock.now(), expected_current=expected_current_public_id)
                self._audit(db, principal, "PRIVACY_NOTICE_PUBLISHED", "PrivacyNoticeVersion", row.public_id, request_id)
        except IntegrityError as error:
            # Backstop: the partial unique index refused a second PUBLISHED notice. Mapped here, for this constraint only;
            # the global IntegrityError handler (app/v2/main.py) is unchanged. No SQL, parameters or values are logged.
            constraint = getattr(getattr(getattr(error, "orig", None), "diag", None), "constraint_name", None)
            if constraint == "uq_privacy_notice_one_published":
                raise PrivacyNoticeCurrentChangedError() from None
            raise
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
        with audited_denials(self.audit, db, principal, permission_code="privacy.consent.collect", target_type="Patient",
                             target_public_id=patient_public_id, request_id=request_id), db.begin():
            patient = db.scalar(
                select(Patient).where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                    Patient.status == "ACTIVE",
                ).with_for_update()
            )
            if patient is None:
                raise absent(db, Patient, patient_public_id, principal.organization_id)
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

    @classmethod
    def _consent_state(cls, db, patient_id):
        """C04 D9: (current ids, corrected ids) computed over every record of the patient, never over one page.
        Only the columns the rule needs are read."""
        rows = db.execute(
            select(ConsentRecord.id, ConsentRecord.purpose_code, ConsentRecord.supersedes_id, ConsentRecord.recorded_at)
            .where(ConsentRecord.patient_id == patient_id)
        ).all()
        corrected = {row.supersedes_id for row in rows if row.supersedes_id is not None}
        return set(cls._current_ids(rows).values()), corrected

    def patient_consents(self, db, principal, *, patient_public_id, history_page=1, history_page_size=HISTORY_PAGE_SIZE,
                         request_id=None):
        """C03.1 F34: Reception read of a patient's consents (permission-matrix: Reception "raccolta e stato").
        Organization scope; current state per purpose over every record; history paginated server-side (C04 PD-11,
        newest first, total counted on the same statement); never the operator; one CONSENT_HISTORY_READ audit per read.
        Purposes without records are not listed (no purpose catalogue, C2)."""
        if (principal.active_role_code != "RECEPTION" or not principal.has("privacy.consent.collect")
                or principal.organization_id is None):
            raise ForbiddenError()
        with audited_denials(self.audit, db, principal, permission_code="privacy.consent.collect", target_type="Patient",
                             target_public_id=patient_public_id, request_id=request_id), db.begin():
            patient = db.scalar(select(Patient).where(Patient.public_id == patient_public_id,
                                                      Patient.organization_id == principal.organization_id))
            if patient is None:
                raise OutOfScope()
            statement = (
                select(ConsentRecord, PrivacyNoticeVersion.version_code)
                .join(PrivacyNoticeVersion, PrivacyNoticeVersion.id == ConsentRecord.privacy_notice_version_id)
                .where(ConsentRecord.patient_id == patient.id)
            )
            current_ids, corrected_ids = self._consent_state(db, patient.id)
            current_rows = db.execute(statement.where(ConsentRecord.id.in_(current_ids))).all() if current_ids else []
            history_rows = db.execute(
                statement.order_by(ConsentRecord.recorded_at.desc(), ConsentRecord.id.desc())
                .offset((history_page - 1) * history_page_size).limit(history_page_size)
            ).all()
            history_total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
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

        current = sorted((item(r, v) for r, v in current_rows), key=lambda x: x["purpose_code"])
        return {
            "current": [{k: v for k, v in entry.items() if k != "superseded"} for entry in current],
            "history": [item(r, v) for r, v in history_rows],
            "history_total": history_total,
            "history_page": history_page,
            "history_page_size": history_page_size,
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
            # C04 D9 (C031-BL-P2): state of each row from the whole history, so a page never shows a replaced or
            # corrected decision as the active one
            current_ids, corrected_ids = self._consent_state(db, patient.id)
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
                "current": record.id in current_ids,
                "superseded": record.id in corrected_ids,
            }
            for record, notice_version in rows
        ], total

    def access_log(self, db, principal, *, page, page_size, request_id=None, actor="all"):
        if actor not in ACCESS_LOG_ACTORS:
            raise ValueError("unknown access-log actor filter")
        with db.begin():
            patient = self._own_patient(db, principal)
            encounter_ids = select(Encounter.public_id).where(Encounter.patient_id == patient.id)
            # review S-F6: events on never-released reports (author-private drafts) are not disclosed
            report_ids = select(Report.public_id).where(Report.patient_id == patient.id, released_report())
            perimeter = or_(
                DocumentLink.patient_id == patient.id,
                # Lotto 4 / L3-BL-C1: only attachments of a released version (FINAL/AMENDED); a draft attachment,
                # also of a report invalidated before release, is not disclosed. Encounter-linked documents are
                # never shown to the Patient, so their accesses are not listed either (BY DESIGN).
                and_(Report.patient_id == patient.id, ReportVersion.status.in_(RELEASED_VERSION_STATUSES)),
            )
            linked_documents = (
                select(Document.public_id)
                .join(DocumentLink, DocumentLink.document_id == Document.id)
                .outerjoin(ReportVersion, ReportVersion.id == DocumentLink.report_version_id)
                .outerjoin(Report, Report.id == ReportVersion.report_id)
            )
            # C04.2 F49 (C041-F2-2): document links keep no history (no timestamps), so the patient a document belonged
            # to when it was read cannot be known. A document that ever had a link outside this patient is ambiguous:
            # the operators' accesses to it are not listed (fail-closed). The patient's own reads stay (identity below).
            any_link, any_version, any_report, any_encounter = (
                aliased(DocumentLink), aliased(ReportVersion), aliased(Report), aliased(Encounter))
            foreign_link = exists(
                select(any_link.id)
                .outerjoin(any_version, any_version.id == any_link.report_version_id)
                .outerjoin(any_report, any_report.id == any_version.report_id)
                .outerjoin(any_encounter, any_encounter.id == any_link.encounter_id)
                .where(
                    any_link.document_id == Document.id,
                    func.coalesce(any_link.patient_id, any_report.patient_id, any_encounter.patient_id)
                    .is_distinct_from(patient.id),
                )
            )
            other_link = aliased(DocumentLink)
            staff_documents = linked_documents.where(
                perimeter,
                # C04.1 F37: a revoked link keeps the accesses the patient could know, unless the document is now
                # actively linked to another target (its later accesses would concern that target).
                or_(
                    DocumentLink.status == "ACTIVE",
                    ~exists(select(other_link.id).where(
                        other_link.document_id == DocumentLink.document_id, other_link.status == "ACTIVE",
                        other_link.id != DocumentLink.id,
                    )),
                ),
                ~foreign_link,
            )
            own_documents = linked_documents.where(perimeter)
            # C04.2 F49 (C041-F2-2): «Tu» is the signed-in account itself (actor_user_id), acting as PATIENT, inside one
            # of its link windows to THIS patient (activated_at <= occurred_at < revoked_at). Never the role alone, the
            # e-mail, the name or the current link: another account, a previous account of the same patient, a read
            # between two windows or an event without actor is not the patient's own.
            window = aliased(PatientAccountLink)
            is_own = and_(
                AuditEvent.actor_user_id == principal.user_id,
                AuditEvent.active_role_code == "PATIENT",
                exists(select(window.id).where(
                    window.patient_id == patient.id,
                    window.user_id == principal.user_id,
                    window.activated_at.is_not(None),
                    window.activated_at <= AuditEvent.occurred_at,
                    or_(window.revoked_at.is_(None), AuditEvent.occurred_at < window.revoked_at),
                )),
            )
            # an event without a role is ambiguous and never listed; a PATIENT-role event that is not own never is either
            is_staff = and_(AuditEvent.active_role_code.is_not(None), AuditEvent.active_role_code != "PATIENT")
            records = or_(
                and_(AuditEvent.target_type == "Patient", AuditEvent.target_public_id == patient.public_id),
                and_(AuditEvent.target_type == "Encounter", AuditEvent.target_public_id.in_(encounter_ids)),
                and_(AuditEvent.target_type == "Report", AuditEvent.target_public_id.in_(report_ids)),
            )
            own_part = and_(is_own, or_(
                records, and_(AuditEvent.target_type == "Document", AuditEvent.target_public_id.in_(own_documents))))
            staff_part = and_(is_staff, or_(
                records, and_(AuditEvent.target_type == "Document", AuditEvent.target_public_id.in_(staff_documents))))
            listed = {"own": own_part, "staff": staff_part, "all": or_(own_part, staff_part)}[actor]
            # Runtime has column-level audit grants. Never load the ORM entity:
            # its private source_ip_hash/actor_session_id are intentionally denied.
            statement = select(
                AuditEvent.occurred_at,
                AuditEvent.event_code,
                AuditEvent.active_role_code,
                is_own.label("own"),
            ).where(
                AuditEvent.event_code.in_(PATIENT_VISIBLE_ACCESS_EVENTS),
                AuditEvent.outcome == "SUCCESS",  # review S-F2: a refused attempt is not an access to the record
                listed,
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
                "own": bool(row.own),  # C04.2 F49: «Tu» is decided by the server, by identity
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
