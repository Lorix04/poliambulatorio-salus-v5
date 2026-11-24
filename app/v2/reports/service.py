"""Report commands own one transaction, including synchronous audit."""
from sqlalchemy import func, select
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import Report, ReportVersion


class ReportService:
    def __init__(self, clock, audit, clinical_context):
        self.clock, self.audit, self.clinical = clock, audit, clinical_context
        self.outbox = None  # F12 installs the transactional product-event port.
        self.document_links = lambda db, version_id: []

    def create(self, db, principal, *, encounter_public_id, report_type, body, request_id=None):
        if not principal.has("report.manage"):
            raise ForbiddenError()
        with db.begin():
            context = self.clinical.resolve(db, principal, public_id=encounter_public_id, write=True)
            sequence = (db.scalar(select(func.max(Report.sequence)).where(Report.encounter_id == context.encounter_id, Report.report_type == report_type)) or 0) + 1
            now = self.clock.now()
            row = Report(organization_id=context.organization_id, encounter_id=context.encounter_id, patient_id=context.patient_id, author_practitioner_id=context.practitioner_id, report_type=report_type, sequence=sequence, status="DRAFT", version=1, created_at=now, updated_at=now)
            db.add(row); db.flush()
            version = self._version(row, principal, body, "DRAFT", 1)
            db.add(version); db.flush()
            row.current_version_id = version.id
            self._audit(db, principal, "REPORT_DRAFT_CREATED", row, request_id)
        return row

    def mutate(self, db, principal, *, public_id, expected_version, action, body=None, reason_code=None, base_version=None, request_id=None):
        with db.begin():
            row = self.authorized(db, principal, public_id, write=True)
            if not principal.has("report.manage"):
                raise ForbiddenError()
            if row.version != expected_version:
                raise PreconditionFailedError()
            current = db.get(ReportVersion, row.current_version_id)
            if action == "draft":
                if row.status != "DRAFT":
                    raise InvalidStateError()
                current.body = body
                current.recorded_at = self.clock.now()
                code = "REPORT_DRAFT_UPDATED"
            elif action == "finalize":
                if row.status != "DRAFT" or not current.body.strip():
                    raise InvalidStateError()
                current.status = "FINAL"
                current.activity = "FINALIZE"
                current.finalized_at = self.clock.now()
                current.occurred_at = current.recorded_at = self.clock.now()
                row.status = "FINAL"
                code = "REPORT_FINALIZED"
            elif action == "amendments":
                if row.status not in {"FINAL", "AMENDED"} or not reason_code or not body or not body.strip() or base_version != current.version_no:
                    raise InvalidStateError()
                replacement = self._version(row, principal, body, "AMENDED", current.version_no + 1, current.id, reason_code)
                db.add(replacement); db.flush()
                row.current_version_id = replacement.id
                row.status = "AMENDED"
                code = "REPORT_AMENDED"
            elif action == "entered-in-error":
                if row.status == "ENTERED_IN_ERROR" or not reason_code:
                    raise InvalidStateError()
                row.status = "ENTERED_IN_ERROR"
                row.error_reason_code = reason_code
                code = "REPORT_ENTERED_IN_ERROR"
            else:
                raise InvalidStateError()
            row.version += 1
            row.updated_at = self.clock.now()
            self._audit(db, principal, code, row, request_id, reason_code)
            if self.outbox is not None and code in {"REPORT_FINALIZED", "REPORT_AMENDED"}:
                self.outbox.report_event(db, row, code, request_id=request_id)
        return row

    def authorized(self, db, principal, public_id, *, write=False):
        query = select(Report).where(Report.public_id == public_id)
        row = db.scalar(query.with_for_update() if write else query)
        if row is None:
            raise ResourceNotFoundError()
        if principal.active_role_code == "PATIENT" and not write:
            binding = db.scalar(select(PatientAccountLink.id).where(PatientAccountLink.user_id == principal.user_id, PatientAccountLink.patient_id == row.patient_id, PatientAccountLink.status == "ACTIVE"))
            if binding is None or row.status == "DRAFT":
                raise ResourceNotFoundError()
        else:
            self.clinical.resolve(db, principal, encounter_id=row.encounter_id, write=write)
            if write and row.author_practitioner_id != self.clinical.encounters._practitioner_id(db, principal):
                raise ForbiddenError()
        return row

    def read(self, db, principal, public_id, *, version_no=None, request_id=None):
        if not principal.has("report.read"):
            raise ForbiddenError()
        with db.begin():
            row = self.authorized(db, principal, public_id)
            result = self.summary(row)
            from app.v2.clinical.models import Encounter
            encounter = db.get(Encounter, row.encounter_id)
            result["encounter_public_id"] = str(encounter.public_id)
            if principal.active_role_code == "PATIENT" and row.status == "ENTERED_IN_ERROR":
                result["invalidated"] = True
            else:
                query = select(ReportVersion).where(ReportVersion.report_id == row.id)
                if principal.active_role_code == "PATIENT":
                    query = query.where(ReportVersion.status.in_(("FINAL", "AMENDED")))
                if version_no is not None:
                    query = query.where(ReportVersion.version_no == version_no)
                versions = list(db.scalars(query.order_by(ReportVersion.version_no)))
                if version_no is not None and not versions:
                    raise ResourceNotFoundError()
                result["versions"] = [{**self.version_dict(v), "documents": self.document_links(db, v.id)} for v in versions]
            self._audit(db, principal, "REPORT_READ", row, request_id)
        return result

    def list(self, db, principal, *, page=1, page_size=25, encounter_public_id=None, status=None):
        # A bounded page is selected from a resource-authorized query; no bodies.
        from app.v2.clinical.models import Encounter
        if not principal.has("report.read"):
            raise ForbiddenError()
        with db.begin():
            query = select(Report)
            if principal.active_role_code == "PATIENT":
                query = query.join(PatientAccountLink, PatientAccountLink.patient_id == Report.patient_id).where(PatientAccountLink.user_id == principal.user_id, PatientAccountLink.status == "ACTIVE", Report.status != "DRAFT")
            elif principal.active_role_code in {"DOCTOR", "NURSE"}:
                visible = self.clinical.encounters._visible_statement(db, principal).with_only_columns(Encounter.id)
                query = query.where(Report.encounter_id.in_(visible))
            else:
                raise ForbiddenError()
            if encounter_public_id is not None:
                query = query.join(Encounter, Encounter.id == Report.encounter_id).where(
                    Encounter.public_id == encounter_public_id
                )
            if status is not None:
                query = query.where(Report.status == status)
            total = db.scalar(select(func.count()).select_from(query.subquery()))
            rows = list(db.scalars(query.order_by(Report.created_at.desc(), Report.public_id).offset((page-1)*page_size).limit(page_size)))
            return [{**self.summary(row), "encounter_public_id": str(db.get(Encounter, row.encounter_id).public_id)} for row in rows], total

    @staticmethod
    def summary(row):
        return {"public_id": str(row.public_id), "report_type": row.report_type, "status": row.status, "version": row.version, "created_at": row.created_at.isoformat()}

    @staticmethod
    def version_dict(row):
        return {"public_id": str(row.public_id), "version_no": row.version_no, "status": row.status, "body": row.body, "provenance": {"activity": row.activity, "role": row.agent_role, "occurred_at": row.occurred_at.isoformat(), "recorded_at": row.recorded_at.isoformat(), "reason_code": row.reason_code}}

    def _version(self, report, principal, body, status, number, source=None, reason=None):
        now = self.clock.now()
        return ReportVersion(report_id=report.id, version_no=number, status=status, body=body, author_practitioner_id=report.author_practitioner_id, agent_user_id=principal.user_id, agent_role=principal.active_role_code, activity="AMEND" if source else "CREATE", based_on_id=source, reason_code=reason, occurred_at=now, recorded_at=now, finalized_at=now if status == "AMENDED" else None)

    def _audit(self, db, principal, code, row, request_id, reason=None):
        self.audit.append(db, event_code=code, outcome="SUCCESS", actor_user_id=principal.user_id, actor_session_id=principal.session_id, active_role_code=principal.active_role_code, target_type="Report", target_public_id=row.public_id, request_id=request_id, metadata={"reason_code": reason} if reason else {})
