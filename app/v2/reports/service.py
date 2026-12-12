"""Report commands own one transaction, including synchronous audit."""
from sqlalchemy import exists, func, or_, select
from app.v2.identity.errors import ForbiddenError, InvalidStateError, PreconditionFailedError, ResourceNotFoundError
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import Report, ReportVersion
from app.v2.shared.idempotency import IdempotencyGuard
from app.v2.clinical.catalogs import check_report_type

RELEASED_VERSION_STATUSES = ("FINAL", "AMENDED")


def released_report():
    """Lotto 2 / SEC-02: a report was clinically released when at least one version was finalized or amended."""
    return exists(select(ReportVersion.id).where(ReportVersion.report_id == Report.id,
                                                 ReportVersion.status.in_(RELEASED_VERSION_STATUSES)))


class ReportService:
    def __init__(self, clock, audit, clinical_context):
        self.clock, self.audit, self.clinical = clock, audit, clinical_context
        self.outbox = None  # F12 installs the transactional product-event port.
        self.document_links = lambda db, version_id: []
        self.idempotency = IdempotencyGuard(clock)  # C05.1 FE-50

    def create(self, db, principal, *, encounter_public_id, report_type, body, request_id=None, idempotency=None):
        if not principal.has("report.manage"):
            raise ForbiddenError()
        with db.begin():
            stored = self.idempotency.claim(db, principal, idempotency, resource_type="Report")
            if stored is not None:
                # C05.1 FE-50: a replay is re-authorized like a read of the report and of its encounter (masked 404).
                context = self.clinical.resolve(db, principal, public_id=encounter_public_id, write=False)
                row = self.authorized(db, principal, stored, write=False)
                if row.encounter_id != context.encounter_id:
                    raise ResourceNotFoundError()
                return row
            context = self.clinical.resolve(db, principal, public_id=encounter_public_id, write=True)
            check_report_type(db, organization_id=context.organization_id, code=report_type)  # C05.2 ADR-048 §6 / D-15
            sequence = (db.scalar(select(func.max(Report.sequence)).where(Report.encounter_id == context.encounter_id, Report.report_type == report_type)) or 0) + 1
            now = self.clock.now()
            row = Report(organization_id=context.organization_id, encounter_id=context.encounter_id, patient_id=context.patient_id, author_practitioner_id=context.practitioner_id, report_type=report_type, sequence=sequence, status="DRAFT", version=1, created_at=now, updated_at=now)
            db.add(row); db.flush()
            version = self._version(row, principal, body, "DRAFT", 1)
            db.add(version); db.flush()
            row.current_version_id = version.id
            self._audit(db, principal, "REPORT_DRAFT_CREATED", row, request_id)
            self.idempotency.complete(db, principal, idempotency, resource_type="Report", public_id=row.public_id)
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
            if binding is None or row.status == "DRAFT" or not self._was_released(db, row):
                raise ResourceNotFoundError()  # review S-F6: a never-released report is not part of the patient record
        else:
            self.clinical.resolve(db, principal, encounter_id=row.encounter_id, write=write)
            if write and row.author_practitioner_id != self.clinical.encounters._practitioner_id(db, principal):
                raise ForbiddenError()
            # Lotto 2 / SEC-02 (ADR-038): a draft, or a report never released before being invalidated, belongs to its
            # author; a care relationship or a task assignment never opens it to another clinician.
            if not write and not self._is_author(db, principal, row) and not self._was_released(db, row):
                raise ResourceNotFoundError()
        return row

    def _is_author(self, db, principal, row):
        if principal.active_role_code != "DOCTOR":
            return False
        return row.author_practitioner_id == self.clinical.encounters._practitioner_id(db, principal)

    @staticmethod
    def _was_released(db, row):
        return db.scalar(select(ReportVersion.id).where(ReportVersion.report_id == row.id,
                                                        ReportVersion.status.in_(RELEASED_VERSION_STATUSES)).limit(1)) is not None

    def _deny(self, db, principal, target_public_id, permission_code, request_id):
        """Lotto 2 / B6: a refused sensitive read is audited (care-relationship-policy) without any clinical content."""
        with db.begin():
            self.audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                              actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                              target_type="Report", target_public_id=target_public_id, request_id=request_id,
                              metadata={"permission_code": permission_code, "reason_code": "OUT_OF_SCOPE"})

    def read(self, db, principal, public_id, *, version_no=None, request_id=None):
        if not principal.has("report.read"):
            raise ForbiddenError()
        try:
            return self._read(db, principal, public_id, version_no=version_no, request_id=request_id)
        except ResourceNotFoundError:
            self._deny(db, principal, public_id, "report.read", request_id)
            raise

    def _read(self, db, principal, public_id, *, version_no=None, request_id=None):
        with db.begin():
            row = self.authorized(db, principal, public_id)
            result = self.summary(row)
            from app.v2.clinical.models import Encounter
            encounter = db.get(Encounter, row.encounter_id)
            result["encounter_public_id"] = str(encounter.public_id)
            if principal.active_role_code == "PATIENT":
                self._patient_context(db, row, encounter, result)
            if principal.active_role_code == "PATIENT" and row.status == "ENTERED_IN_ERROR":
                result["invalidated"] = True
            else:
                query = select(ReportVersion).where(ReportVersion.report_id == row.id)
                if principal.active_role_code == "PATIENT" or not self._is_author(db, principal, row):
                    query = query.where(ReportVersion.status.in_(RELEASED_VERSION_STATUSES))  # SEC-02: drafts stay with the author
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
                query = query.join(PatientAccountLink, PatientAccountLink.patient_id == Report.patient_id).where(PatientAccountLink.user_id == principal.user_id, PatientAccountLink.status == "ACTIVE", Report.status != "DRAFT", released_report())
            elif principal.active_role_code in {"DOCTOR", "NURSE"}:
                # Lotto 2 / MB-14: the list obeys the detail predicate before count and pagination: a NURSE only through
                # a CLINICAL_RECORD task; nobody but the author sees drafts or never-released reports.
                scopes = ("CLINICAL_RECORD",) if principal.active_role_code == "NURSE" else None
                visible = self.clinical.encounters._visible_statement(db, principal, nurse_scopes=scopes).with_only_columns(Encounter.id)
                query = query.where(Report.encounter_id.in_(visible))
                if principal.active_role_code == "DOCTOR":
                    query = query.where(or_(Report.author_practitioner_id == self.clinical.encounters._practitioner_id(db, principal),
                                            released_report()))
                else:
                    query = query.where(released_report())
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
            items = [self.summary(row) for row in rows]
            if rows:
                # C05.1 CS-10 / L2-BL-01: one lookup for the whole page (no per-row reads) adds the encounter, the
                # patient identity, the author and the current version number, so drafts of different patients can be
                # told apart without opening them. Visibility was already decided by `query` above.
                from app.v2.organization.models import Patient, Practitioner, StaffMember
                details = {found.id: found for found in db.execute(
                    select(Report.id, Encounter.public_id.label("encounter_public_id"),
                           Patient.public_id.label("patient_public_id"), Patient.first_name, Patient.last_name,
                           Patient.date_of_birth, StaffMember.first_name.label("author_first_name"),
                           StaffMember.last_name.label("author_last_name"), ReportVersion.version_no)
                    .join(Encounter, Encounter.id == Report.encounter_id)
                    .join(Patient, Patient.id == Report.patient_id)
                    .join(Practitioner, Practitioner.id == Report.author_practitioner_id)
                    .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
                    .outerjoin(ReportVersion, ReportVersion.id == Report.current_version_id)
                    .where(Report.id.in_([row.id for row in rows])))}
                self_id = (self.clinical.encounters._practitioner_id(db, principal)
                           if principal.active_role_code == "DOCTOR" else None)
                for item, row in zip(items, rows):
                    found = details[row.id]
                    item["encounter_public_id"] = str(found.encounter_public_id)
                    if principal.active_role_code != "PATIENT":
                        item["patient"] = {"public_id": str(found.patient_public_id), "first_name": found.first_name,
                                           "last_name": found.last_name, "date_of_birth": found.date_of_birth.isoformat()}
                        item["author"] = {"display_name": f"{found.author_first_name} {found.author_last_name}",
                                          "is_self": self_id is not None and row.author_practitioner_id == self_id}
                        # Amendments are created released (AMENDED); only a DRAFT report has an unreleased current
                        # version, and drafts are listed to their author only (MB-14).
                        item["version_no"] = found.version_no
            if principal.active_role_code == "PATIENT" and rows:
                # C04.1 F60: the booked service's name, one lookup for the page (encounter -> appointment -> service)
                from app.v2.appointments.models import Appointment
                from app.v2.organization.models import HealthcareService
                names = dict(db.execute(select(Encounter.id, HealthcareService.name)
                                        .join(Appointment, Appointment.id == Encounter.appointment_id)
                                        .join(HealthcareService, HealthcareService.id == Appointment.healthcare_service_id)
                                        .where(Encounter.id.in_({row.encounter_id for row in rows}))).all())
                for item, row in zip(items, rows):
                    if names.get(row.encounter_id):
                        item["service_name"] = names[row.encounter_id]
            return items, total

    @staticmethod
    def _patient_context(db, row, encounter, result):
        """C04.1 F60 + F49, PATIENT branch only: the booked service's name (encounter -> appointment -> service) and the
        patient's own name and date of birth, read in the report transaction (covered by its REPORT_READ audit), so the
        report page needs no second identity read. `service_name` is omitted when the service cannot be resolved."""
        from app.v2.appointments.models import Appointment
        from app.v2.organization.models import HealthcareService, Patient
        service_name = db.scalar(select(HealthcareService.name).join(
            Appointment, Appointment.healthcare_service_id == HealthcareService.id).where(Appointment.id == encounter.appointment_id))
        if service_name:
            result["service_name"] = service_name
        patient = db.get(Patient, row.patient_id)
        result["patient"] = {"first_name": patient.first_name, "last_name": patient.last_name,
                             "date_of_birth": patient.date_of_birth.isoformat()}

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
