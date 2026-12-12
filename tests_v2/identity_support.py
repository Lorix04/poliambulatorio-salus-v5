"""Test builders for the PostgreSQL-backed Identity slice."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.v2.identity.models import (
    AuditEvent, AuthThrottle, Invitation, MfaChallenge, MfaFactor, MfaRecoveryCode, PasswordResetToken,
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
        # C05.2 ADR-048: assertions and their assessments are never deleted row by row (guard trigger); test data is
        # removed with TRUNCATE, which fires no row triggers. Catalog rows reference organizations and codes.
        db.execute(text('TRUNCATE TABLE assertion_assessments, allergies, problems, medication_statements, observation_definition_units, observation_definitions, report_types CASCADE'))
        db.execute(text("TRUNCATE TABLE legacy_provenance, migration_batches, consent_records, privacy_notice_versions, notifications, outbox_events, document_links, documents, report_versions, reports, operation_tokens CASCADE"))  # C05.2-final: operation_tokens (ADR-049)
        for model in (
            Observation, Allergy, MedicationStatement, Problem,
            EncounterParticipant, CareRelationship, Encounter,
            ResourceOccupancy, AppointmentHistory, IdempotencyRecord, Appointment,
            AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock,
            LegacyProvenance, MigrationBatch, ConsentRecord, PrivacyNoticeVersion, Notification, OutboxEvent, AuditEvent, PasswordResetToken, Invitation, PatientAccountLink, MfaChallenge, MfaRecoveryCode, MfaFactor, IdentitySession,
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


def complete_mfa_for_tests(client, response):
    """C02 TEST FIXTURE ONLY - never available to the application.

    Tests that exercise staff features (not MFA) log in with a password; since C02 a staff password opens only a pending
    session (ADR-042 D4). This helper marks that pending session as MFA-satisfied directly in the test database, restores
    the normal staff lifetimes and returns the GET /auth/session response (same shape as a satisfied login: csrf_token,
    capabilities). The real second-factor flows are covered end to end by tests_v2/test_c02_*.py."""
    from datetime import timedelta as _timedelta

    from app.v2.identity.security import digest_secret

    if response.status_code != 200:
        return response
    data = response.json().get("data") or {}
    if data.get("mfa_state", "SATISFIED") == "SATISFIED":
        return response
    token = next(value for name, value in response.cookies.items() if name.endswith("salus_session"))
    with client.app.state.session_factory.begin() as db:
        row = db.scalar(select(IdentitySession).where(IdentitySession.token_hash == digest_secret(token)))
        row.mfa_state = "SATISFIED"
        row.mfa_verified_at = row.created_at
        row.idle_expires_at = row.created_at + _timedelta(minutes=30)
        row.absolute_expires_at = row.created_at + _timedelta(hours=8)
    return client.get("/api/v2/auth/session")


def grant_portal_link(factory: sessionmaker[Session], user_id: int) -> None:
    """C04.1 F34 TEST FIXTURE: an ACTIVE portal link for a PATIENT test account (ADR-003, IDN-INV-01).

    Since C04.1 a PATIENT role is usable only with an ACTIVE PatientAccountLink. Identity tests that are about login,
    sessions, CSRF or MFA (not about the portal link) call this after create_user so that their PATIENT account keeps a
    valid portal link. The linked synthetic Patient belongs to the account's organization, or to a dedicated synthetic
    organization when the role has none. The role assignment is not changed."""
    from datetime import date as _date

    with factory.begin() as db:
        organization_id = db.scalar(select(UserRole.organization_id).where(UserRole.user_id == user_id, UserRole.is_current))
        if organization_id is None:
            organization = Organization(code=f"C041-PORTAL-{user_id}", name="Organizzazione sintetica portale",
                                        created_at=NOW, updated_at=NOW)
            db.add(organization)
            db.flush()
            organization_id = organization.id
        patient = Patient(organization_id=organization_id, first_name="Paziente", last_name="Sintetico",
                          date_of_birth=_date(1980, 1, 1), created_at=NOW, updated_at=NOW)
        db.add(patient)
        db.flush()
        db.add(PatientAccountLink(patient_id=patient.id, user_id=user_id, status="ACTIVE", created_at=NOW,
                                  created_by=user_id, activated_at=NOW))
