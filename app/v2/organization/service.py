"""Transactional application service for Phase 4 master data."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    PreconditionFailedError,
    ResourceNotFoundError,
)
from app.v2.governance.membership import Moment, practitioner_scope, require_pertinent, staff_scope
from app.v2.identity.models import Invitation, Role, User, UserRole
from app.v2.identity.security import normalize_email
from app.v2.organization.models import (
    ClinicalCode, HealthcareService, Location, Organization, Patient, Practitioner,
    PractitionerRole, PractitionerService, ProfessionalCredential, Room, Specialty,
    StaffMember,
)
from app.v2.patients.models import PatientAccountLink
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.clock import Clock
from app.v2.shared.lock_wait import bounded_lock_waits
from app.v2.shared.scope_denial import OutOfScope, OutsidePerimeter, SiteScopeDenied, absent, audited_denials, deny_outside_perimeter, require_site_scope

UNSET = object()  # sentinel: field not supplied in a partial update (BE-02)


class OrganizationService:
    def __init__(
        self,
        clock: Clock,
        audit_writer: AuditWriter,
        lock_manager: SchedulingLockManager | None = None,
        *,
        organization_timezone: str = "Europe/Rome",
    ) -> None:
        self.clock = clock
        self.organization_timezone = organization_timezone
        self.audit = audit_writer
        self.locks = lock_manager or SchedulingLockManager()

    @staticmethod
    def _scope(principal: Principal, organization_id: int, location_id: int | None = None) -> None:
        if principal.organization_id != organization_id:
            raise ForbiddenError()
        if (
            principal.location_id is not None
            and location_id is not None
            and location_id != principal.location_id
        ):
            raise ForbiddenError()

    def _refusals(self, db, principal, permission_code, target_type, target_public_id, request_id):
        return audited_denials(self.audit, db, principal, permission_code=permission_code, target_type=target_type,
                               target_public_id=target_public_id, request_id=request_id)

    @staticmethod
    def _own_organization(db, principal, public_id: UUID) -> Organization:
        """C09 (permission-matrix.md, Matrice 403/404): an unknown organization and another one are the same audited 404."""
        row = db.scalar(select(Organization).where(Organization.public_id == public_id))
        if row is None or row.id != principal.organization_id:
            raise OutOfScope(target=("Organization", public_id))
        if row.status != "ACTIVE":
            raise ResourceNotFoundError()
        return row

    @staticmethod
    def _site_of_command(db, principal, public_id: UUID) -> Location:
        """The site named by an administrative write. A site-bound principal naming anything but its own site gets the same
        403 whether it exists or not; an organization-wide one gets the same 404 for an unknown and a foreign site."""
        target = ("Location", public_id)
        row = db.scalar(select(Location).where(Location.public_id == public_id, Location.organization_id == principal.organization_id))
        if principal.location_id is not None and (row is None or row.id != principal.location_id):
            raise SiteScopeDenied(target=target)
        if row is None:
            raise OutOfScope(target=target)
        return row

    def _audit(
        self, db: DbSession, principal: Principal, code: str, target_type: str,
        public_id: UUID, request_id: str | None,
    ) -> None:
        self.audit.append(
            db, event_code=code, outcome="SUCCESS",
            actor_user_id=principal.user_id, actor_session_id=principal.session_id,
            active_role_code=principal.active_role_code, target_type=target_type,
            target_public_id=public_id, request_id=request_id,
        )

    @staticmethod
    def _page(db: DbSession, statement, order_by: tuple, page: int, page_size: int):
        total = db.scalar(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ) or 0
        rows = db.scalars(
            statement.order_by(*order_by)
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(rows), total

    def resolve_account_scope(
        self,
        db: DbSession,
        principal: Principal,
        *,
        organization_public_id: UUID,
        location_public_id: UUID | None,
        request_id: str | None = None,
    ) -> tuple[int, int | None]:
        with audited_denials(self.audit, db, principal, permission_code="staff.manage", target_type="Location",
                             target_public_id=location_public_id, request_id=request_id), db.begin():
            organization_query = select(Organization).where(
                Organization.public_id == organization_public_id,
                Organization.status == "ACTIVE",
            )
            if principal.organization_id is not None:
                organization_query = organization_query.where(
                    Organization.id == principal.organization_id
                )
            elif not principal.has("identity.user.manage"):
                raise ForbiddenError()
            organization = db.scalar(organization_query)
            if organization is None:
                if principal.organization_id is not None:
                    self._own_organization(db, principal, organization_public_id)   # unknown or foreign: audited 404
                raise ResourceNotFoundError()
            location_id = None
            if principal.location_id is not None and location_public_id is None:
                raise SiteScopeDenied()
            if location_public_id is not None:
                location = db.scalar(
                    select(Location).where(
                        Location.public_id == location_public_id,
                        Location.organization_id == organization.id,
                        Location.status == "ACTIVE",
                    )
                )
                if location is None or (
                    principal.location_id is not None
                    and location.id != principal.location_id
                ):
                    raise self._absent_site(db, principal, location_public_id)
                location_id = location.id
        return organization.id, location_id

    @staticmethod
    def _absent_site(db, principal, public_id: UUID) -> ResourceNotFoundError:
        # A principal without organization (SysAdmin) has no perimeter to leave: an unknown site is only unknown.
        if principal.organization_id is None:
            return ResourceNotFoundError()
        if principal.location_id is None:
            return absent(db, Location, public_id, principal.organization_id)
        own = db.scalar(select(Location.id).where(Location.public_id == public_id, Location.id == principal.location_id))      # inactive: a state
        return ResourceNotFoundError() if own is not None else OutsidePerimeter(target=("Location", public_id))

    @staticmethod
    def list_organizations(db: DbSession, principal: Principal, page: int, page_size: int):
        return OrganizationService._page(
            db,
            select(Organization).where(Organization.id == principal.organization_id),
            (Organization.code, Organization.public_id),
            page,
            page_size,
        )

    @staticmethod
    def list_locations(db: DbSession, principal: Principal, page: int, page_size: int):
        statement = select(Location).where(
            Location.organization_id == principal.organization_id,
            Location.status == "ACTIVE",
        )
        if principal.site_scope is not None:
            statement = statement.where(Location.id == principal.site_scope)
        return OrganizationService._page(
            db, statement, (Location.code, Location.public_id), page, page_size
        )

    @staticmethod
    def list_rooms(db: DbSession, principal: Principal, page: int, page_size: int):
        if principal.active_role_code == "PATIENT":
            raise ForbiddenError()  # C04.1 F07: rooms are a staff catalogue; the server assigns the Patient's room
        statement = (
            select(Room)
            .join(Location, Location.id == Room.location_id)
            .where(
                Location.organization_id == principal.organization_id,
                Room.status == "ACTIVE",
            )
        )
        if principal.location_id is not None:
            statement = statement.where(Room.location_id == principal.location_id)
        return OrganizationService._page(
            db, statement, (Room.code, Room.public_id), page, page_size
        )

    @staticmethod
    def list_specialties(db: DbSession, page: int, page_size: int):
        return OrganizationService._page(
            db,
            select(Specialty).where(Specialty.status == "ACTIVE"),
            (Specialty.name, Specialty.public_id),
            page,
            page_size,
        )

    @staticmethod
    def list_clinical_codes(db: DbSession, principal: Principal, page: int, page_size: int):
        if principal.active_role_code == "PATIENT":
            raise ForbiddenError()  # C04.1 F07: clinical codes are a staff catalogue
        return OrganizationService._page(
            db,
            select(ClinicalCode).where(
                ClinicalCode.status == "ACTIVE",
                ClinicalCode.organization_id.is_(None)
                | (ClinicalCode.organization_id == principal.organization_id),
            ),
            (ClinicalCode.system, ClinicalCode.code, ClinicalCode.version_label),
            page,
            page_size,
        )

    @staticmethod
    def definition_units(db: DbSession, principal: Principal, codes) -> dict[int, list[str]]:
        """C11-QA Q-19: units accepted by the ACTIVE observation definition of the principal's organization, per code id
        (ADR-048 §6: the client must send one of them, exact code). Other organizations' and INACTIVE definitions: nothing."""
        from app.v2.clinical.models import ObservationDefinition, ObservationDefinitionUnit

        code_ids = [row.id for row in codes]
        if principal.organization_id is None or not code_ids:
            return {}
        rows = db.execute(
            select(ObservationDefinition.clinical_code_id, ObservationDefinitionUnit.unit_code)
            .join(ObservationDefinitionUnit, ObservationDefinitionUnit.definition_id == ObservationDefinition.id)
            .where(ObservationDefinition.organization_id == principal.organization_id,
                   ObservationDefinition.status == "ACTIVE",
                   ObservationDefinition.clinical_code_id.in_(code_ids))
        )
        units: dict[int, list[str]] = {}
        for code_id, unit in rows:
            units.setdefault(code_id, []).append(unit)
        return {code_id: sorted(values) for code_id, values in units.items()}  # code-point order, collation-independent

    def _moment(self) -> Moment:
        return Moment.at(self.clock.now(), self.organization_timezone)

    def list_staff(self, db: DbSession, principal: Principal, page: int, page_size: int, *, archived: bool = False):
        return self._page(
            db,
            select(StaffMember).where(*staff_scope(principal, self._moment(), archived=archived)),
            (StaffMember.last_name, StaffMember.first_name, StaffMember.public_id),
            page,
            page_size,
        )

    @staticmethod
    def list_services(db: DbSession, principal: Principal, page: int, page_size: int):
        return OrganizationService._page(
            db,
            select(HealthcareService).where(
                HealthcareService.organization_id == principal.organization_id,
                HealthcareService.status == "ACTIVE",
            ),
            (HealthcareService.code, HealthcareService.public_id),
            page,
            page_size,
        )

    @staticmethod
    def read_service(
        db: DbSession, principal: Principal, service_public_id: UUID
    ) -> HealthcareService:
        statement = select(HealthcareService).where(
            HealthcareService.public_id == service_public_id,
            HealthcareService.organization_id == principal.organization_id,
        )
        if principal.active_role_code == "PATIENT":
            # C04.1 F28: a non-ACTIVE service is never part of the Patient's bookable catalogue
            statement = statement.where(HealthcareService.status == "ACTIVE")
        row = db.scalar(statement)
        if row is None:
            raise ResourceNotFoundError()
        return row

    def list_practitioners(
        self,
        db: DbSession,
        principal: Principal,
        *,
        organization_timezone: str,
        page: int,
        page_size: int,
    ) -> tuple[list[tuple[Practitioner, StaffMember]], int]:
        now = self.clock.now()
        today = now.astimezone(ZoneInfo(organization_timezone)).date()
        credential_exists = exists().where(
            ProfessionalCredential.practitioner_id == Practitioner.id,
            ProfessionalCredential.status == "VALID",
            ProfessionalCredential.verified_at.is_not(None),
            ProfessionalCredential.valid_from <= today,
            ProfessionalCredential.valid_until >= today,
        )
        service_exists = exists().where(
            PractitionerService.practitioner_id == Practitioner.id,
            PractitionerService.status == "ACTIVE",
            PractitionerService.healthcare_service_id.in_(
                select(HealthcareService.id).where(
                    HealthcareService.organization_id == principal.organization_id,
                    HealthcareService.status == "ACTIVE",
                )
            ),
            PractitionerService.valid_from.is_(None)
            | (PractitionerService.valid_from <= now),
            PractitionerService.valid_until.is_(None)
            | (now < PractitionerService.valid_until),
        )
        if principal.site_scope is not None:
            service_exists = service_exists.where(
                PractitionerService.location_id.is_(None)
                | (PractitionerService.location_id == principal.site_scope)
            )
        statement = (
            select(Practitioner, StaffMember)
                .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
                .where(
                    StaffMember.organization_id == principal.organization_id,
                    Practitioner.status == "ACTIVE",
                    StaffMember.status == "ACTIVE",
                    credential_exists,
                    service_exists,
                )
        )
        if principal.active_role_code in ("HEALTH_MANAGER", "AUDITOR") and principal.location_id is not None:
            # C08 Q04 / C09.1 Q02: the directory read by a site manager or a site auditor; Reception, Doctor and Patient keep
            # the booking contract.
            statement = statement.where(*practitioner_scope(principal, Moment.at(now, organization_timezone)))
        total = db.scalar(
            select(func.count()).select_from(statement.order_by(None).subquery())
        ) or 0
        rows = db.execute(
            statement.order_by(
                StaffMember.last_name, StaffMember.first_name, Practitioner.public_id
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).tuples()
        return list(rows), total

    @staticmethod
    def list_patients(
        db: DbSession,
        principal: Principal,
        page: int,
        page_size: int,
        query: str | None = None,
        *,
        status: str | None = None,
        sort: str = "name",
    ):
        statement = select(Patient).where(
            Patient.organization_id == principal.organization_id,
            Patient.status != "ARCHIVED",
        )
        if status is not None:
            statement = statement.where(Patient.status == status)
        if query and (needle := " ".join(query.split())):
            name = func.regexp_replace(func.concat(Patient.first_name, " ", Patient.last_name), r"\s+", " ", "g")
            reversed_name = func.regexp_replace(func.concat(Patient.last_name, " ", Patient.first_name), r"\s+", " ", "g")
            statement = statement.where(or_(
                Patient.first_name.icontains(needle, autoescape=True),
                Patient.last_name.icontains(needle, autoescape=True),
                name.icontains(needle, autoescape=True),
                reversed_name.icontains(needle, autoescape=True),
                Patient.email.icontains(needle, autoescape=True),
                Patient.phone.icontains(needle, autoescape=True),
                Patient.normalized_fiscal_code.contains(needle.replace(" ", "").upper(), autoescape=True),
            ))
        name_order = (Patient.last_name, Patient.first_name, Patient.public_id)
        order = (Patient.date_of_birth, *name_order) if sort == "dob" else name_order
        return OrganizationService._page(db, statement, order, page, page_size)

    def read_patient(
        self,
        db: DbSession,
        principal: Principal,
        *,
        patient_public_id: UUID,
        request_id: str | None,
    ) -> Patient:
        with self._refusals(db, principal, "patient.read.demographics", "Patient", patient_public_id, request_id), db.begin():
            row = db.scalar(
                select(Patient).where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                )
            )
            if row is None:
                raise OutOfScope()
            self._audit(
                db,
                principal,
                "PATIENT_RECORD_READ",
                "Patient",
                row.public_id,
                request_id,
            )
        return row

    def create_organization(self, db: DbSession, principal: Principal, *, code: str, name: str, request_id: str | None) -> Organization:
        now = self.clock.now()
        with db.begin():
            if db.scalar(select(Organization.id).limit(1)) is not None:
                raise InvalidStateError()
            if principal.organization_id is not None:
                raise InvalidStateError()
            row = Organization(code=code.strip().upper(), name=name.strip(), status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush()
            active_link = db.get(UserRole, principal.active_user_role_id, with_for_update=True)
            if active_link is None:
                raise InvalidStateError()
            active_link.organization_id = row.id
            self._audit(db, principal, "ORGANIZATION_CREATED", "Organization", row.public_id, request_id)
        return row

    def create_location(self, db: DbSession, principal: Principal, *, organization_public_id: UUID, code: str, name: str, address: str | None, request_id: str | None) -> Location:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="organization.manage", target_type="Organization",
                                   target_public_id=organization_public_id, request_id=request_id)
        now = self.clock.now()
        with self._refusals(db, principal, "organization.manage", "Organization", organization_public_id, request_id), db.begin():
            organization = self._own_organization(db, principal, organization_public_id)
            row = Location(organization_id=organization.id, code=code.strip().upper(), name=name.strip(), address=address, status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "LOCATION_CREATED", "Location", row.public_id, request_id)
        return row

    def create_room(self, db: DbSession, principal: Principal, *, location_public_id: UUID, code: str, name: str, room_type: str, capacity: int, request_id: str | None) -> Room:
        now = self.clock.now()
        with self._refusals(db, principal, "organization.manage", "Location", location_public_id, request_id), db.begin():
            location = self._site_of_command(db, principal, location_public_id)
            if location.status != "ACTIVE": raise ResourceNotFoundError()
            row = Room(location_id=location.id, code=code.strip().upper(), name=name.strip(), room_type=room_type.strip().upper(), capacity=capacity, status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "ROOM_CREATED", "Room", row.public_id, request_id)
        return row

    def create_specialty(self, db: DbSession, principal: Principal, *, code: str, name: str, description: str | None, request_id: str | None) -> Specialty:
        # C07 DEC-C07-01: specialties are a global catalogue (no organization); no existing grant authorizes a Health
        # Manager, organization-wide included, to change it. Unavailable until a contract exists (C08 backlog).
        deny_outside_perimeter(self.audit, db, principal, permission_code="catalog.manage", target_type="Specialty",
                               target_public_id=None, request_id=request_id)
        now = self.clock.now()
        with db.begin():
            row = Specialty(code=code.strip().upper(), normalized_name=name.strip().casefold(), name=name.strip(), description=description, status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "SPECIALTY_CREATED", "Specialty", row.public_id, request_id)
        return row

    def create_service(self, db: DbSession, principal: Principal, *, organization_public_id: UUID, specialty_public_id: UUID, code: str, name: str, duration_minutes: int, buffer_before_minutes: int, buffer_after_minutes: int, required_room_type: str | None, price_amount: Decimal | None, request_id: str | None) -> HealthcareService:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="catalog.manage", target_type="Organization",
                                   target_public_id=organization_public_id, request_id=request_id)
        now = self.clock.now()
        with self._refusals(db, principal, "catalog.manage", "Organization", organization_public_id, request_id), db.begin():
            organization = self._own_organization(db, principal, organization_public_id)
            specialty = db.scalar(select(Specialty).where(Specialty.public_id == specialty_public_id, Specialty.status == "ACTIVE"))
            if specialty is None: raise ResourceNotFoundError()
            row = HealthcareService(
                organization_id=organization.id, specialty_id=specialty.id,
                code=code.strip().upper(), name=name.strip(), duration_minutes=duration_minutes,
                buffer_before_minutes=buffer_before_minutes, buffer_after_minutes=buffer_after_minutes,
                required_room_type=required_room_type.strip().upper() if required_room_type else None,
                price_amount=price_amount, price_currency="EUR", status="DRAFT",
                created_at=now, updated_at=now,
            )
            db.add(row); db.flush(); self._audit(db, principal, "HEALTHCARE_SERVICE_CREATED", "HealthcareService", row.public_id, request_id)
        return row

    def create_patient(self, db: DbSession, principal: Principal, *, organization_public_id: UUID | None, first_name: str, last_name: str, date_of_birth: date, fiscal_code: str | None, email: str | None, phone: str | None, address: str | None, request_id: str | None) -> Patient:
        now = self.clock.now()
        with self._refusals(db, principal, "patient.create", "Organization", organization_public_id, request_id), db.begin():
            if principal.organization_id is None:
                raise ForbiddenError()
            organization = db.get(Organization, principal.organization_id)
            if organization_public_id is not None and (
                organization is None or organization.public_id != organization_public_id
            ):
                raise SiteScopeDenied()
            if organization is None or organization.status != "ACTIVE": raise ResourceNotFoundError()
            self._scope(principal, organization.id)
            row = Patient(
                organization_id=organization.id,
                normalized_fiscal_code="".join(fiscal_code.split()).upper() if fiscal_code else None,
                first_name=first_name.strip(), last_name=last_name.strip(), date_of_birth=date_of_birth,
                email=email, phone=phone, address=address, status="ACTIVE", created_at=now, updated_at=now,
            )
            db.add(row); db.flush(); self._audit(db, principal, "PATIENT_CREATED", "Patient", row.public_id, request_id)
        return row

    def update_patient(
        self,
        db: DbSession,
        principal: Principal,
        *,
        patient_public_id: UUID,
        email: object = UNSET,
        phone: object = UNSET,
        address: object = UNSET,
        expected_version: int,
        request_id: str | None,
    ) -> Patient:
        now = self.clock.now()
        with self._refusals(db, principal, "patient.update", "Patient", patient_public_id, request_id), db.begin():
            row = db.scalar(
                select(Patient)
                .where(
                    Patient.public_id == patient_public_id,
                    Patient.organization_id == principal.organization_id,
                )
                .with_for_update()
            )
            if row is None:
                raise OutOfScope()
            if row.version != expected_version:
                raise PreconditionFailedError()
            if row.status != "ACTIVE":
                raise InvalidStateError()
            if email is UNSET and phone is UNSET and address is UNSET:
                return row  # empty PATCH: no change, no version bump, no audit
            mailbox_before = self._mailbox(row.email)
            # BE-02: PATCH semantics - only supplied fields change; a blank value clears the field.
            for field, value in (("email", email), ("phone", phone), ("address", address)):
                if value is not UNSET:
                    setattr(row, field, None if isinstance(value, str) and not value.strip() else value)
            row.version += 1
            row.updated_at = now
            self._audit(db, principal, "PATIENT_UPDATED", "Patient", row.public_id, request_id)
            if self._mailbox(row.email) != mailbox_before:
                self._withdraw_first_time_invitation(db, principal, row.id, now, request_id)
        return row

    @staticmethod
    def _mailbox(value: str | None) -> str | None:
        if not value:
            return None
        try:
            return normalize_email(value).lookup_key
        except ValueError:
            return value.strip().lower()

    def _withdraw_first_time_invitation(self, db: DbSession, principal: Principal, patient_id: int, now: datetime,
                                        request_id: str | None) -> None:
        """C04.3 SEC-C043-01: a first-time invitation belongs to the mailbox it was sent to. When the registered e-mail
        changes, the pending first-time invitation is withdrawn as "Ritira invito" does (link and ISSUED tokens REVOKED,
        audit PATIENT_ACCOUNT_LINK_REVOKED, reason PATIENT_EMAIL_CHANGED); Reception invites the new address. A pending
        relink (the link already names the previous account) is left alone: its redemption refuses a different e-mail.
        Lock order patient (held by the caller) -> invitations -> link, as the invitation and the activation; the unlocked
        read of the link is stable under the patient lock (every move to ACTIVE takes the patient lock first)."""
        pending = db.scalar(select(PatientAccountLink.id).where(
            PatientAccountLink.patient_id == patient_id, PatientAccountLink.status == "PENDING",
            PatientAccountLink.user_id.is_(None)))
        if pending is None:
            return
        db.execute(select(Invitation.id).where(Invitation.patient_account_link_id == pending, Invitation.status == "ISSUED")
                   .order_by(Invitation.id).with_for_update()).all()
        link = db.get(PatientAccountLink, pending, with_for_update=True, populate_existing=True)
        if link is None or link.status != "PENDING" or link.user_id is not None:
            return
        db.execute(update(Invitation).where(Invitation.patient_account_link_id == link.id, Invitation.status == "ISSUED")
                   .values(status="REVOKED", revoked_at=now))
        link.status, link.revoked_at, link.revoked_by = "REVOKED", now, principal.user_id
        self.audit.append(
            db, event_code="PATIENT_ACCOUNT_LINK_REVOKED", outcome="SUCCESS",
            actor_user_id=principal.user_id, actor_session_id=principal.session_id,
            active_role_code=principal.active_role_code, target_type="PatientAccountLink",
            target_public_id=link.public_id, request_id=request_id, metadata={"reason_code": "PATIENT_EMAIL_CHANGED"},
        )

    def create_staff(self, db: DbSession, principal: Principal, *, organization_public_id: UUID, user_public_id: UUID | None, role_code: str | None, employee_code: str, first_name: str, last_name: str, email: str, location_public_id: UUID | None, request_id: str | None) -> StaffMember:
        now = self.clock.now()
        allowed_staff_roles = {"RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR"}
        if role_code is not None and role_code not in allowed_staff_roles:
            raise InvalidStateError()
        if (user_public_id is None) != (role_code is None):
            raise InvalidStateError()
        with audited_denials(self.audit, db, principal, permission_code="staff.manage", target_type="Location",
                             target_public_id=location_public_id, request_id=request_id), db.begin():
            organization = self._own_organization(db, principal, organization_public_id)
            location = None
            if location_public_id:
                location = self._site_of_command(db, principal, location_public_id)
                if location.status != "ACTIVE": raise ResourceNotFoundError()
            require_site_scope(principal, location.id if location else None)
            # C09.1 decision C09-Q09: only an account whose current role belongs to this organization can be linked. An unknown
            # account and an account of another organization are the same audited 404, so the answer never reveals that an
            # account exists elsewhere; the row of a foreign account is never locked.
            user = db.scalar(select(User).join(UserRole, (UserRole.user_id == User.id) & UserRole.is_current.is_(True)
                                               & (UserRole.organization_id == organization.id))
                             .where(User.public_id == user_public_id).with_for_update(of=User)) if user_public_id else None
            if user_public_id and user is None: raise OutOfScope(target=("User", user_public_id))
            row = StaffMember(
                organization_id=organization.id, user_id=user.id if user else None,
                employee_code=employee_code.strip().upper(), first_name=first_name.strip(),
                last_name=last_name.strip(), email=email.strip(), status="ACTIVE",
                created_at=now, updated_at=now,
            )
            db.add(row)
            if user and role_code:
                role = db.scalar(select(Role).where(Role.code == role_code, Role.active.is_(True)))
                if role is None: raise ResourceNotFoundError()
                link = db.scalar(select(UserRole).where(UserRole.user_id == user.id, UserRole.is_current.is_(True)).with_for_update())
                if (link is None or not link.active or link.role_id != role.id
                    or link.organization_id != organization.id
                    or link.location_id != (location.id if location else None)
                    or (link.valid_from is not None and link.valid_from > now)
                    or (link.valid_until is not None and link.valid_until <= now)):
                    raise InvalidStateError()
            db.flush(); self._audit(db, principal, "STAFF_MEMBER_CREATED", "StaffMember", row.public_id, request_id)
        return row

    def create_practitioner(self, db: DbSession, principal: Principal, *, staff_public_id: UUID, registration_scheme: str, registration_number: str, request_id: str | None) -> Practitioner:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="staff.manage", target_type="StaffMember",
                                   target_public_id=staff_public_id, request_id=request_id)
        now = self.clock.now()
        with self._refusals(db, principal, "staff.manage", "StaffMember", staff_public_id, request_id), bounded_lock_waits(db), db.begin():
            # R01-B: FOR SHARE, so a deactivation of this StaffMember either waits for the new practitioner (and then applies the
            # rules of a linked StaffMember) or is seen here (404).
            # R01-BL-04: a StaffMember of another organization is the same 404, and its row is never locked.
            staff = db.scalar(select(StaffMember).where(StaffMember.public_id == staff_public_id, StaffMember.status == "ACTIVE",
                                                        StaffMember.organization_id == principal.organization_id).with_for_update(read=True))
            if staff is None: raise absent(db, StaffMember, staff_public_id, principal.organization_id)
            row = Practitioner(staff_member_id=staff.id, registration_scheme=registration_scheme.strip().upper(), registration_number=registration_number.strip(), status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "PRACTITIONER_CREATED", "Practitioner", row.public_id, request_id)
        return row

    def create_practitioner_role(
        self, db: DbSession, principal: Principal, *, practitioner_public_id: UUID,
        code: str, specialty_public_id: UUID | None, location_public_id: UUID | None,
        valid_from: datetime | None, valid_until: datetime | None,
        request_id: str | None,
    ) -> PractitionerRole:
        if valid_from and valid_until and valid_from >= valid_until:
            raise InvalidStateError()
        now = self.clock.now()
        with self._refusals(db, principal, "staff.manage", "Practitioner", practitioner_public_id, request_id), db.begin():
            practitioner, _ = self._practitioner_of_organization(db, principal, practitioner_public_id)
            specialty = db.scalar(select(Specialty).where(Specialty.public_id == specialty_public_id)) if specialty_public_id else None
            if specialty_public_id and specialty is None:
                raise ResourceNotFoundError()
            location = self._site_of_command(db, principal, location_public_id) if location_public_id else None
            # C07 (permission-matrix.md:108): a site-bound principal assigns roles only at its own site, never org-wide.
            require_site_scope(principal, location.id if location else None)
            self.locks.acquire(db, {("practitioner", practitioner.id, "global")})
            require_pertinent(db, principal, practitioner_public_id, self._moment(), hold=True)
            row = PractitionerRole(
                practitioner_id=practitioner.id, code=code.strip().upper(),
                specialty_id=specialty.id if specialty else None,
                location_id=location.id if location else None,
                valid_from=valid_from, valid_until=valid_until, status="ACTIVE",
                created_at=now, updated_at=now,
            )
            db.add(row); db.flush()
            self._audit(db, principal, "PRACTITIONER_ROLE_CREATED", "PractitionerRole", row.public_id, request_id)
        return row

    def _practitioner_of_organization(self, db, principal, practitioner_public_id) -> tuple[Practitioner, StaffMember]:
        """C08 Q03/BL-04: unknown, of another organization and (for a site manager) not pertinent are the same 404."""
        require_pertinent(db, principal, practitioner_public_id, self._moment())
        found = db.execute(
            select(Practitioner, StaffMember).join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
            .where(Practitioner.public_id == practitioner_public_id, StaffMember.organization_id == principal.organization_id)
        ).one_or_none()
        if found is None:
            raise OutOfScope(target=("Practitioner", practitioner_public_id))
        return found

    def create_credential(self, db: DbSession, principal: Principal, *, practitioner_public_id: UUID, issuer: str, credential_number: str, valid_from: date, valid_until: date, verified: bool, request_id: str | None) -> ProfessionalCredential:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="staff.manage", target_type="Practitioner",
                                   target_public_id=practitioner_public_id, request_id=request_id)
        if valid_from >= valid_until: raise InvalidStateError()
        now = self.clock.now()
        with self._refusals(db, principal, "staff.manage", "Practitioner", practitioner_public_id, request_id), db.begin():
            practitioner, _ = self._practitioner_of_organization(db, principal, practitioner_public_id)
            self.locks.acquire(db, {("practitioner", practitioner.id, "global")})
            row = ProfessionalCredential(practitioner_id=practitioner.id, issuer=issuer.strip(), credential_number=credential_number.strip(), valid_from=valid_from, valid_until=valid_until, verified_at=now if verified else None, status="VALID" if verified else "PENDING", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "PROFESSIONAL_CREDENTIAL_CREATED", "ProfessionalCredential", row.public_id, request_id)
        return row

    def create_practitioner_service(self, db: DbSession, principal: Principal, *, practitioner_public_id: UUID, service_public_id: UUID, location_public_id: UUID | None, valid_from: datetime | None, valid_until: datetime | None, request_id: str | None) -> PractitionerService:
        if valid_from and valid_until and valid_from >= valid_until: raise InvalidStateError()
        now = self.clock.now()
        with self._refusals(db, principal, "staff.manage", "Practitioner", practitioner_public_id, request_id), db.begin():
            practitioner, staff = self._practitioner_of_organization(db, principal, practitioner_public_id)
            service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == service_public_id,
                                                               HealthcareService.organization_id == staff.organization_id))
            if service is None: raise ResourceNotFoundError()
            location = self._site_of_command(db, principal, location_public_id) if location_public_id else None
            # C07 (permission-matrix.md:108): a site-bound principal assigns services only at its own site, never org-wide.
            require_site_scope(principal, location.id if location else None)
            self.locks.acquire(
                db,
                {
                    ("practitioner", practitioner.id, "global"),
                    ("service", service.id, "global"),
                },
            )
            require_pertinent(db, principal, practitioner_public_id, self._moment(), hold=True)
            row = PractitionerService(practitioner_id=practitioner.id, healthcare_service_id=service.id, location_id=location.id if location else None, valid_from=valid_from, valid_until=valid_until, status="ACTIVE", created_at=now, updated_at=now)
            db.add(row); db.flush(); self._audit(db, principal, "PRACTITIONER_SERVICE_CREATED", "PractitionerService", row.public_id, request_id)
        return row

    def change_service_status(
        self, db: DbSession, principal: Principal, *, service_public_id: UUID,
        status: str, expected_version: int, request_id: str | None,
    ) -> HealthcareService:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="catalog.manage", target_type="HealthcareService",
                                   target_public_id=service_public_id, request_id=request_id)
        transitions = {
            "DRAFT": {"ACTIVE", "ARCHIVED"},
            "ACTIVE": {"INACTIVE", "ARCHIVED"},
            "INACTIVE": {"ACTIVE", "ARCHIVED"},
        }
        with self._refusals(db, principal, "catalog.manage", "HealthcareService", service_public_id, request_id), db.begin():
            row = db.scalar(select(HealthcareService).where(HealthcareService.public_id == service_public_id,
                                                           HealthcareService.organization_id == principal.organization_id).with_for_update())
            if row is None:
                raise OutOfScope()
            if row.version != expected_version:
                raise PreconditionFailedError()
            self.locks.acquire(db, {("service", row.id, "global")})
            if status not in transitions.get(row.status, set()):
                raise InvalidStateError()
            row.status = status
            row.version += 1
            row.updated_at = self.clock.now()
            self._audit(db, principal, "HEALTHCARE_SERVICE_UPDATED", "HealthcareService", row.public_id, request_id)
        return row

    def create_clinical_code(
        self, db: DbSession, principal: Principal, *, organization_public_id: UUID | None,
        category: str, system: str, code: str, version_label: str, display: str,
        request_id: str | None,
    ) -> ClinicalCode:
        if principal.location_id is not None:
            # C07 DEC-C07-01: effects beyond the site of a site-bound Health Manager.
            deny_outside_perimeter(self.audit, db, principal, permission_code="catalog.manage", target_type="Organization",
                                   target_public_id=organization_public_id, request_id=request_id)
        now = self.clock.now()
        with self._refusals(db, principal, "catalog.manage", "Organization", organization_public_id, request_id), db.begin():
            organization_id = None
            if organization_public_id is not None:
                organization_id = self._own_organization(db, principal, organization_public_id).id
            elif principal.organization_id is None:
                raise ForbiddenError()
            row = ClinicalCode(
                organization_id=organization_id, category=category.strip().upper(),
                system=system.strip(), code=code.strip(), version_label=version_label.strip(),
                display=display.strip(), status="ACTIVE", created_at=now, updated_at=now,
            )
            db.add(row); db.flush()
            self._audit(db, principal, "CLINICAL_CODE_CREATED", "ClinicalCode", row.public_id, request_id)
        return row
