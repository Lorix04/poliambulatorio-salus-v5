"""Test builders for the PostgreSQL-backed Identity slice."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.v2.identity.models import (
    AuditEvent, AuthThrottle, Invitation, PasswordResetToken,
    Role, Session as IdentitySession, User, UserRole,
)
from app.v2.identity.security import PasswordService, normalize_email
from app.v2.organization.models import (
    ClinicalCode,
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    PractitionerRole,
    PractitionerService,
    ProfessionalCredential,
    Room,
    Specialty,
    StaffMember,
)
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from app.v2.appointments.models import Appointment, AppointmentHistory, IdempotencyRecord, ResourceOccupancy
from app.v2.patients.models import PatientAccountLink
from app.v2.clinical.models import Allergy, CareRelationship, Encounter, EncounterParticipant, MedicationStatement, Observation, Problem
from app.v2.notifications.models import Notification, OutboxEvent
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.migration.models import LegacyProvenance, MigrationBatch


NOW = datetime(2026, 8, 27, 10, 0, tzinfo=timezone.utc)
PASSWORD = "Una password sicura 2026"
AUDIT_HMAC_KEY = bytes.fromhex("11" * 32)
THROTTLE_HMAC_KEY = bytes.fromhex("22" * 32)


def clear_identity_data(factory: sessionmaker[Session]) -> None:
    with factory.begin() as db:
        db.execute(text('TRUNCATE TABLE legacy_provenance, migration_batches, consent_records, privacy_notice_versions, notifications, outbox_events, document_links, documents, report_versions, reports CASCADE'))
        for model in (
            Observation, Allergy, MedicationStatement, Problem,
            EncounterParticipant, CareRelationship, Encounter,
            ResourceOccupancy, AppointmentHistory, IdempotencyRecord, Appointment,
            AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock,
            LegacyProvenance, MigrationBatch, ConsentRecord, PrivacyNoticeVersion, Notification, OutboxEvent, AuditEvent, PasswordResetToken, Invitation, PatientAccountLink, IdentitySession,
            AuthThrottle, PractitionerService, ProfessionalCredential,
            PractitionerRole, Practitioner, StaffMember, Patient, Room,
            HealthcareService, ClinicalCode, Specialty, UserRole, Location,
            Organization, User,
        ):
            db.execute(delete(model))


def create_user(
    factory: sessionmaker[Session],
    *,
    email: str = "mario.rossi@example.com",
    password: str | None = PASSWORD,
    status: str = "ACTIVE",
    roles: tuple[str, ...] = ("PATIENT",),
    valid_from: datetime | None = None,
    valid_until: datetime | None = None,
) -> int:
    normalized = normalize_email(email)
    encoded = PasswordService().hash(password) if password is not None else None
    with factory.begin() as db:
        user = User(
            email=normalized.email,
            normalized_email=normalized.lookup_key,
            password_hash=encoded,
            status=status,
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(user)
        db.flush()
        role_rows = list(db.scalars(select(Role).where(Role.code.in_(roles))))
        assert {role.code for role in role_rows} == set(roles)
        for index, role in enumerate(role_rows):
            db.add(
                UserRole(
                    user_id=user.id,
                    role_id=role.id,
                    active=index == 0,
                    is_current=index == 0,
                    valid_from=valid_from,
                    valid_until=valid_until,
                )
            )
        return user.id
