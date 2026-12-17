"""Small, deterministic Core journey dataset. Never reads the V1 database."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.clinical.models import CareRelationship, Encounter, EncounterParticipant, Observation
from app.v2.documents.models import Document, DocumentLink
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.identity.models import AuditEvent, Role, User, UserRole
from app.v2.identity.security import PasswordService, normalize_email
from app.v2.notifications.models import Notification, OutboxEvent
from app.v2.organization.models import (
    ClinicalCode, HealthcareService, Location, Organization, Patient, Practitioner,
    PractitionerRole, PractitionerService, ProfessionalCredential, Room, Specialty,
    StaffMember,
)
from app.v2.patients.models import PatientAccountLink
from app.v2.platform.config import AppEnvironment, Settings
from app.v2.platform.safety import require_safe_test_database
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.privacy.service import put_in_force
from app.v2.reports.models import Report, ReportVersion
from app.v2.scheduling.models import AvailabilityTemplate


DEMO_PASSWORD = "Salus demo password 2026!"
DEMO_PDF = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF"
EXPECTED_COUNTS = {
    "organizations": 1, "locations": 1, "rooms": 2, "services": 1,
    "users": 4, "patients": 2, "practitioners": 1, "appointments": 2,
    "encounters": 1, "observations": 1, "reports": 1, "report_versions": 1,
    "documents": 1, "notifications": 1,
}


class DemoDataError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DemoResult:
    seed: int
    reference_time: datetime
    counts: dict[str, int]
    created: bool


def _uuid4(seed: int, label: str) -> UUID:
    raw = bytearray(sha256(f"salus-demo:{seed}:{label}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(raw))


def require_demo_database(settings: Settings) -> None:
    database = settings.sqlalchemy_url().database or ""
    if settings.app_env is AppEnvironment.DEMO:
        if database != "salus_demo" or settings.salus_test_database is not None:
            raise DemoDataError("Demo generation requires the dedicated salus_demo database")
        return
    if settings.app_env is AppEnvironment.TEST:
        try:
            require_safe_test_database(settings)
        except Exception as exc:
            raise DemoDataError("Synthetic demo tests require an authorized test database") from exc
        return
    raise DemoDataError("Demo generation is disabled in this environment")


def _counts(db, organization_id: int) -> dict[str, int]:
    """Reconcile a single demo organization, never global table totals.

    Organizationless tables are scoped via their owning relation. The user
    and notification queries use EXISTS to avoid double-counting multi-role
    users in the same organization.
    """
    user_in_org = (
        select(UserRole.id)
        .where(UserRole.user_id == User.id, UserRole.organization_id == organization_id)
        .exists()
    )
    notification_in_org = (
        select(UserRole.id)
        .where(
            UserRole.user_id == Notification.recipient_user_id,
            UserRole.organization_id == organization_id,
        )
        .exists()
    )
    statements = {
        "organizations": select(func.count()).select_from(Organization).where(Organization.id == organization_id),
        "locations": select(func.count()).select_from(Location).where(Location.organization_id == organization_id),
        "rooms": select(func.count()).select_from(Room).join(Location, Room.location_id == Location.id).where(Location.organization_id == organization_id),
        "services": select(func.count()).select_from(HealthcareService).where(HealthcareService.organization_id == organization_id),
        "users": select(func.count()).select_from(User).where(user_in_org),
        "patients": select(func.count()).select_from(Patient).where(Patient.organization_id == organization_id),
        "practitioners": select(func.count()).select_from(Practitioner).join(StaffMember, Practitioner.staff_member_id == StaffMember.id).where(StaffMember.organization_id == organization_id),
        "appointments": select(func.count()).select_from(Appointment).where(Appointment.organization_id == organization_id),
        "encounters": select(func.count()).select_from(Encounter).where(Encounter.organization_id == organization_id),
        "observations": select(func.count()).select_from(Observation).join(Encounter, Observation.encounter_id == Encounter.id).where(Encounter.organization_id == organization_id),
        "reports": select(func.count()).select_from(Report).where(Report.organization_id == organization_id),
        "report_versions": select(func.count()).select_from(ReportVersion).join(Report, ReportVersion.report_id == Report.id).where(Report.organization_id == organization_id),
        "documents": select(func.count()).select_from(Document).where(Document.organization_id == organization_id),
        "notifications": select(func.count()).select_from(Notification).where(notification_in_org),
    }
    return {name: int(db.scalar(statement) or 0) for name, statement in statements.items()}


def generate_demo_dataset(settings: Settings, session_factory, *, seed: int,
                          reference_time: datetime, storage_root: Path) -> DemoResult:
    require_demo_database(settings)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise DemoDataError("Reference time must be timezone-aware")
    now = reference_time.astimezone(timezone.utc)
    suffix = f"{seed:08x}"
    organization_code = f"SALUS-DEMO-{suffix}"
    with session_factory() as db:
        existing = db.scalar(select(Organization).where(Organization.code == organization_code))
        if existing is not None:
            counts = _counts(db, existing.id)
            if counts != EXPECTED_COUNTS or existing.name != f"Salus Demo {now.isoformat()}":
                raise DemoDataError("Existing demo dataset is incomplete or uses another reference time")
            return DemoResult(seed, now, counts, False)

    password_hash = PasswordService().hash(DEMO_PASSWORD)
    storage = PrivateDocumentStorage(storage_root, settings.app_env.value)
    stored_path = None
    committed = False
    try:
        with session_factory.begin() as db:
            org = Organization(public_id=_uuid4(seed, "org"), code=organization_code,
                               name=f"Salus Demo {now.isoformat()}", status="ACTIVE",
                               created_at=now, updated_at=now)
            db.add(org); db.flush()
            location = Location(public_id=_uuid4(seed, "location"), organization_id=org.id,
                                code=f"HQ-{suffix}", name="Sede Demo", address="Via Sintetica 1",
                                status="ACTIVE", created_at=now, updated_at=now)
            db.add(location); db.flush()
            rooms = [Room(public_id=_uuid4(seed, f"room-{i}"), location_id=location.id,
                          code=f"D{i}", name=f"Ambulatorio Demo {i}", room_type="GENERAL",
                          capacity=1, status="ACTIVE", created_at=now, updated_at=now)
                     for i in (1, 2)]
            specialty = Specialty(public_id=_uuid4(seed, "specialty"), code=f"GEN-{suffix}",
                                  normalized_name=f"medicina-demo-{suffix}", name="Medicina demo",
                                  description="Specialità esclusivamente sintetica", status="ACTIVE",
                                  created_at=now, updated_at=now)
            db.add_all([*rooms, specialty]); db.flush()
            service = HealthcareService(public_id=_uuid4(seed, "service"), organization_id=org.id,
                                        specialty_id=specialty.id, code=f"VIS-{suffix}",
                                        name="Visita dimostrativa", duration_minutes=30,
                                        buffer_before_minutes=5, buffer_after_minutes=10,
                                        required_room_type="GENERAL", price_amount=Decimal("75.00"),
                                        price_currency="EUR", status="ACTIVE", created_at=now, updated_at=now)
            db.add(service); db.flush()

            role_codes = ("RECEPTION", "DOCTOR", "PATIENT", "AUDITOR")
            roles = {row.code: row for row in db.scalars(select(Role).where(Role.code.in_(role_codes)))}
            if set(roles) != set(role_codes):
                raise DemoDataError("Core roles are missing; migrate the database first")
            users = {}
            for code in role_codes:
                email = normalize_email(f"{code.lower()}.{suffix}@demo.example.com")
                user = User(public_id=_uuid4(seed, f"user-{code}"), email=email.email,
                            normalized_email=email.lookup_key, password_hash=password_hash,
                            status="ACTIVE", created_at=now, updated_at=now)
                db.add(user); db.flush()
                db.add(UserRole(public_id=_uuid4(seed, f"user-role-{code}"), user_id=user.id,
                                role_id=roles[code].id, active=True, organization_id=org.id,
                                # a PATIENT is organization-wide, never site-bound (migration 0015, C04-F06)
                                location_id=None if code == "PATIENT" else location.id))
                users[code] = user

            patients = [Patient(public_id=_uuid4(seed, f"patient-{i}"), organization_id=org.id,
                                normalized_fiscal_code=f"SYNTHETIC{suffix}{i}", first_name=name,
                                last_name="Esempio", date_of_birth=date(1980 + i, i, i),
                                email=f"patient{i}.{suffix}@demo.example.com", status="ACTIVE",
                                created_at=now, updated_at=now)
                        for i, name in ((1, "Alba"), (2, "Bruno"))]
            db.add_all(patients); db.flush()
            db.add(PatientAccountLink(public_id=_uuid4(seed, "patient-link"), patient_id=patients[0].id,
                                      user_id=users["PATIENT"].id, status="ACTIVE", created_at=now,
                                      created_by=users["RECEPTION"].id, activated_at=now))
            staff = StaffMember(public_id=_uuid4(seed, "staff-doctor"), organization_id=org.id,
                                user_id=users["DOCTOR"].id, employee_code=f"DOC-{suffix}",
                                first_name="Daria", last_name="Dimostrativa",
                                email=f"doctor.{suffix}@demo.example.invalid", status="ACTIVE",
                                created_at=now, updated_at=now)
            db.add(staff); db.flush()
            practitioner = Practitioner(public_id=_uuid4(seed, "practitioner"), staff_member_id=staff.id,
                                        registration_scheme="DEMO", registration_number=f"DEMO-{suffix}",
                                        status="ACTIVE", created_at=now, updated_at=now)
            db.add(practitioner); db.flush()
            db.add_all([
                PractitionerRole(public_id=_uuid4(seed, "practitioner-role"), practitioner_id=practitioner.id,
                                 code="SPECIALIST", specialty_id=specialty.id, location_id=location.id,
                                 status="ACTIVE", created_at=now, updated_at=now),
                ProfessionalCredential(public_id=_uuid4(seed, "credential"), practitioner_id=practitioner.id,
                                       issuer="Ordine Demo", credential_number=f"CRED-{suffix}",
                                       valid_from=date(2020, 1, 1), valid_until=date(2035, 1, 1),
                                       verified_at=now, status="VALID", created_at=now, updated_at=now),
                PractitionerService(public_id=_uuid4(seed, "practitioner-service"), practitioner_id=practitioner.id,
                                    healthcare_service_id=service.id, location_id=location.id,
                                    status="ACTIVE", created_at=now, updated_at=now),
                AvailabilityTemplate(public_id=_uuid4(seed, "availability"), practitioner_id=practitioner.id,
                                     location_id=location.id, healthcare_service_id=service.id,
                                     weekday=(now.date() + timedelta(days=7)).weekday(), local_start=time(8),
                                     local_end=time(13), valid_from=now.date(),
                                     valid_until=now.date() + timedelta(days=365), status="ACTIVE",
                                     created_at=now, updated_at=now),
            ])
            db.flush()

            def appointment(label, patient, starts, status):
                return Appointment(public_id=_uuid4(seed, label), organization_id=org.id,
                                   patient_id=patient.id, practitioner_id=practitioner.id,
                                   room_id=rooms[0 if status == "BOOKED" else 1].id,
                                   healthcare_service_id=service.id, location_id=location.id,
                                   starts_at=starts, ends_at=starts + timedelta(minutes=30),
                                   occupancy_starts_at=starts - timedelta(minutes=5),
                                   occupancy_ends_at=starts + timedelta(minutes=40),
                                   service_code_snapshot=service.code, service_name_snapshot=service.name,
                                   duration_minutes=30, buffer_before_minutes=5, buffer_after_minutes=10,
                                   price_amount_snapshot=Decimal("75.00"), price_currency_snapshot="EUR",
                                   status=status, created_at=now, updated_at=now)
            future = appointment("appointment-future", patients[0], now + timedelta(days=7), "BOOKED")
            past = appointment("appointment-past", patients[0], now - timedelta(days=7), "FULFILLED")
            db.add_all([future, past]); db.flush()
            db.add_all([
                AppointmentHistory(public_id=_uuid4(seed, "history-future"), appointment_id=future.id,
                                   sequence=1, event_code="BOOKED", actor_user_id=users["RECEPTION"].id,
                                   occurred_at=now, before_json={}, after_json={"status": "BOOKED"}),
                AppointmentHistory(public_id=_uuid4(seed, "history-past"), appointment_id=past.id,
                                   sequence=1, event_code="FULFILLED", actor_user_id=users["DOCTOR"].id,
                                   occurred_at=past.ends_at, before_json={}, after_json={"status": "FULFILLED"}),
            ])
            encounter = Encounter(public_id=_uuid4(seed, "encounter"), organization_id=org.id,
                                  location_id=location.id, appointment_id=past.id, patient_id=patients[0].id,
                                  responsible_practitioner_id=practitioner.id, status="COMPLETED", version=1,
                                  started_at=past.starts_at, completed_at=past.ends_at,
                                  created_at=past.starts_at, updated_at=past.ends_at)
            db.add(encounter); db.flush()
            db.add_all([
                EncounterParticipant(public_id=_uuid4(seed, "participant"), encounter_id=encounter.id,
                                     staff_member_id=staff.id, role_code="RESPONSIBLE_DOCTOR",
                                     task_scope="FULL_ENCOUNTER", status="ENDED", started_at=past.starts_at,
                                     ended_at=past.ends_at),
                CareRelationship(public_id=_uuid4(seed, "care"), organization_id=org.id,
                                 location_id=location.id, scope_level="LOCATION",
                                 patient_id=patients[0].id, practitioner_id=practitioner.id,
                                 appointment_id=past.id, encounter_id=encounter.id, source="ENCOUNTER",
                                 scope="FOLLOW_UP", status="ACTIVE", valid_from=past.ends_at,
                                 valid_until=past.ends_at + timedelta(days=30), created_by=users["DOCTOR"].id,
                                 created_at=past.ends_at, updated_at=past.ends_at),
            ])
            code = ClinicalCode(public_id=_uuid4(seed, "clinical-code"), organization_id=org.id,
                                category="VITAL", system="urn:salus:demo", code=f"DEMO-{suffix}",
                                version_label="1", display="Parametro sintetico", status="ACTIVE",
                                created_at=now, updated_at=now)
            db.add(code); db.flush()
            db.add(Observation(public_id=_uuid4(seed, "observation"), encounter_id=encounter.id,
                               patient_id=patients[0].id, author_staff_member_id=staff.id,
                               clinical_code_id=code.id, value_type="TEXT", value_text="Valore sintetico",
                               effective_at=past.starts_at, recorded_at=past.ends_at, status="FINAL",
                               updated_at=past.ends_at))
            report = Report(public_id=_uuid4(seed, "report"), organization_id=org.id,
                            encounter_id=encounter.id, patient_id=patients[0].id,
                            author_practitioner_id=practitioner.id, report_type="CLINICAL", sequence=1,
                            status="FINAL", created_at=past.ends_at, updated_at=past.ends_at)
            db.add(report); db.flush()
            version = ReportVersion(public_id=_uuid4(seed, "report-version"), report_id=report.id,
                                    version_no=1, status="FINAL", body="Referto esclusivamente sintetico.",
                                    author_practitioner_id=practitioner.id, agent_user_id=users["DOCTOR"].id,
                                    agent_role="DOCTOR", activity="FINALIZE", occurred_at=past.ends_at,
                                    recorded_at=past.ends_at, finalized_at=past.ends_at)
            db.add(version); db.flush(); report.current_version_id = version.id

            document_id = _uuid4(seed, "document")
            digest = sha256(DEMO_PDF).hexdigest()
            key = f"{settings.app_env.value}/{org.public_id.hex}/{document_id.hex}.pdf"
            stored_path = storage.path(key)
            stored_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not stored_path.exists():
                with stored_path.open("xb") as stream: stream.write(DEMO_PDF)
            document = Document(public_id=document_id, organization_id=org.id,
                                uploader_user_id=users["DOCTOR"].id, kind="CLINICAL",
                                category="REPORT", display_filename="referto-demo.pdf",
                                declared_mime="application/pdf", detected_mime="application/pdf",
                                extension="pdf", byte_size=len(DEMO_PDF), sha256=digest,
                                storage_key=key, status="AVAILABLE", created_at=past.ends_at)
            db.add(document); db.flush()
            db.add(DocumentLink(public_id=_uuid4(seed, "document-link"), document_id=document.id,
                                report_version_id=version.id, status="ACTIVE"))
            notice = PrivacyNoticeVersion(public_id=_uuid4(seed, "privacy-notice"), organization_id=org.id,
                                           version_code=f"DEMO-{suffix}", title="Informativa sintetica",
                                           body="Testo dimostrativo senza dati reali.", status="DRAFT",
                                           created_by=users["RECEPTION"].id, created_at=now)
            db.add(notice); db.flush()
            put_in_force(db, notice, now=now, expected_current=None)
            db.add(ConsentRecord(public_id=_uuid4(seed, "consent"), patient_id=patients[0].id,
                                 privacy_notice_version_id=notice.id, actor_user_id=users["PATIENT"].id,
                                 status="GRANTED", decision="GRANTED", purpose_code="CARE",
                                 collection_channel="PORTAL", recorded_at=now))
            event_id = _uuid4(seed, "outbox")
            db.add_all([
                OutboxEvent(public_id=event_id, organization_id=org.id, event_type="REPORT_FINALIZED",
                            aggregate_type="Report", aggregate_public_id=report.public_id,
                            aggregate_version=1, recipient_scope="PATIENT", payload_json={"schema_version": 1},
                            status="PROCESSED", attempts=1, available_at=past.ends_at,
                            processed_at=past.ends_at, occurred_at=past.ends_at,
                            created_at=past.ends_at, updated_at=past.ends_at, request_id="demo-finalize"),
                Notification(public_id=_uuid4(seed, "notification"), recipient_user_id=users["PATIENT"].id,
                             source_event_public_id=event_id, notification_type="REPORT_FINALIZED",
                             title="Referto demo disponibile", message="È disponibile un referto sintetico.",
                             resource_type="Report", resource_public_id=report.public_id, state="UNREAD",
                             created_at=past.ends_at),
                AuditEvent(public_id=_uuid4(seed, "audit"), occurred_at=past.ends_at,
                           event_code="REPORT_FINALIZED", outcome="SUCCESS",
                           actor_user_id=users["DOCTOR"].id, active_role_code="DOCTOR",
                           target_type="Report", target_public_id=report.public_id,
                           request_id="demo-finalize", metadata_json={}, schema_version=1),
            ])
        committed = True
        with session_factory() as db:
            counts = _counts(db, org.id)
        if counts != EXPECTED_COUNTS:
            raise DemoDataError("Generated demo dataset failed reconciliation")
        return DemoResult(seed, now, counts, True)
    except Exception:
        if not committed and stored_path is not None and stored_path.exists():
            stored_path.unlink()
        raise
