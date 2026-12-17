"""Transactional, reconciling import from a verified read-only V1 SQLite copy."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3
import unicodedata
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

# Register all V2 tables referenced by imported ORM foreign keys. This remains
# isolated from the V1 ORM (whose import would open/create the legacy SQLite DB).
import app.v2.identity.models  # noqa: F401
import app.v2.scheduling.models  # noqa: F401
from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.clinical.models import Encounter
from app.v2.migration.models import LegacyProvenance, MigrationBatch
from app.v2.organization.models import (
    HealthcareService, Location, Organization, Patient, Practitioner,
    PractitionerRole, PractitionerService, Room, Specialty, StaffMember,
)
from app.v2.platform.config import AppEnvironment, Settings
from app.v2.platform.safety import require_safe_test_database
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.privacy.service import put_in_force
from app.v2.reports.models import Report, ReportVersion


SOURCE_SCHEMA_VERSION = "salus-v1-2026-07"
MIGRATION_DB_RE = re.compile(r"^salus_test_migration_[a-z0-9]+(?:_[a-z0-9]+)*$")
REQUIRED_COLUMNS = {
    "specialita": ("id", "nome", "descrizione"),
    "medici": ("id", "id_specialita", "nome", "cognome", "email", "numero_albo", "attivo", "created_at"),
    "pazienti": ("id", "codice_fiscale", "nome", "cognome", "data_nascita", "email", "telefono", "consenso_privacy", "data_consenso", "created_at"),
    "visite": ("id", "id_paziente", "id_medico", "data_ora", "stato", "motivo", "created_at"),
    "referti": ("id", "id_visita", "diagnosi", "data_emissione", "created_at"),
}


class MigrationError(RuntimeError):
    """Fail-closed import error safe to show without source clinical values."""


@dataclass(frozen=True, slots=True)
class MigrationResult:
    batch_public_id: UUID
    reconciliation: dict
    created: bool


def file_sha256(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def require_migration_target(settings: Settings) -> None:
    if settings.app_env is not AppEnvironment.TEST:
        raise MigrationError("Legacy import requires APP_ENV=test")
    try:
        require_safe_test_database(settings)
    except Exception as exc:
        raise MigrationError("Legacy import requires the complete test database guard") from exc
    database = settings.sqlalchemy_url().database or ""
    if not MIGRATION_DB_RE.fullmatch(database):
        raise MigrationError("Legacy import requires a dedicated salus_test_migration_<suffix> database")


def load_mapping(path: Path) -> tuple[dict, str]:
    try:
        raw = path.read_bytes()
        mapping = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        raise MigrationError("Migration mapping is unreadable or invalid JSON") from exc
    required = {"organization", "location", "room_by_specialty", "service_by_specialty"}
    if set(mapping) != required:
        raise MigrationError("Migration mapping has missing or unexpected top-level keys")
    canonical = json.dumps(mapping, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return mapping, sha256(canonical).hexdigest()


def _open_source(path: Path) -> sqlite3.Connection:
    try:
        connection = sqlite3.connect(
            f"file:{path.resolve().as_posix()}?mode=ro&immutable=1", uri=True
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA query_only=ON")
        connection.execute("SELECT 1").fetchone()
        return connection
    except sqlite3.Error as exc:
        raise MigrationError("Legacy source is corrupt or cannot be opened read-only") from exc


def extract_source(path: Path) -> dict[str, list[dict]]:
    connection = _open_source(path)
    try:
        available = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if not set(REQUIRED_COLUMNS).issubset(available):
            raise MigrationError("Legacy source schema is not the supported V1 schema")
        source: dict[str, list[dict]] = {}
        for table, required_columns in REQUIRED_COLUMNS.items():
            columns = tuple(row[1] for row in connection.execute(f'PRAGMA table_info("{table}")'))
            if columns != required_columns:
                raise MigrationError(f"Legacy table {table} has an unsupported schema")
            source[table] = [dict(row) for row in connection.execute(f'SELECT * FROM "{table}" ORDER BY id')]
        return source
    except sqlite3.Error as exc:
        raise MigrationError("Legacy source extraction failed") from exc
    finally:
        connection.close()


def validate_source(source: dict[str, list[dict]]) -> None:
    ids: dict[str, set[int]] = {}
    for table, rows in source.items():
        row_ids = [int(row["id"]) for row in rows]
        if len(row_ids) != len(set(row_ids)):
            raise MigrationError(f"Duplicate legacy key in {table}")
        ids[table] = set(row_ids)
    for doctor in source["medici"]:
        if doctor["id_specialita"] not in ids["specialita"]:
            raise MigrationError("Broken legacy doctor-specialty relation")
    allowed_states = {"PRENOTATA", "ANNULLATA", "EFFETTUATA"}
    for visit in source["visite"]:
        if visit["stato"] not in allowed_states:
            raise MigrationError("Unmappable legacy visit state")
        if visit["id_paziente"] not in ids["pazienti"] or visit["id_medico"] not in ids["medici"]:
            raise MigrationError("Broken legacy visit relation")
    report_visits: set[int] = set()
    for report in source["referti"]:
        if report["id_visita"] not in ids["visite"]:
            raise MigrationError("Broken legacy report relation")
        if report["id_visita"] in report_visits:
            raise MigrationError("Multiple legacy reports reference one visit")
        report_visits.add(report["id_visita"])


def _uuid4(namespace: str, source_hash: str, entity: str, legacy_id: int | str) -> UUID:
    raw = bytearray(sha256(f"salus-v1:{namespace}:{source_hash}:{entity}:{legacy_id}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(raw))


def _normalized(value: str) -> str:
    ascii_value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_value.casefold()).strip("-")


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise MigrationError("Invalid legacy date") from exc


def _rome_datetime(value: str) -> datetime:
    try:
        naive = datetime.fromisoformat(value)
    except ValueError as exc:
        raise MigrationError("Invalid legacy timestamp") from exc
    if naive.tzinfo is not None:
        raise MigrationError("Legacy timestamp unexpectedly contains a timezone")
    zone = ZoneInfo("Europe/Rome")
    candidates = [naive.replace(tzinfo=zone, fold=fold) for fold in (0, 1)]
    valid = []
    for candidate in candidates:
        roundtrip = candidate.astimezone(timezone.utc).astimezone(zone).replace(tzinfo=None)
        if roundtrip == naive:
            valid.append(candidate)
    unique_offsets = {item.utcoffset() for item in valid}
    if not valid or len(unique_offsets) != 1:
        raise MigrationError("Legacy timestamp is nonexistent or ambiguous in Europe/Rome")
    return valid[0].astimezone(timezone.utc)


def _validate_mapping(mapping: dict, source: dict[str, list[dict]]) -> None:
    specialty_ids = {str(row["id"]) for row in source["specialita"]}
    for key in ("room_by_specialty", "service_by_specialty"):
        if set(mapping[key]) != specialty_ids:
            raise MigrationError(f"{key} must explicitly map every legacy specialty")
    for required, node in (("code", mapping["organization"]), ("name", mapping["organization"]),
                           ("code", mapping["location"]), ("name", mapping["location"])):
        if not isinstance(node.get(required), str) or not node[required].strip():
            raise MigrationError("Migration master mapping is incomplete")
    for specialty_id in specialty_ids:
        room = mapping["room_by_specialty"][specialty_id]
        service = mapping["service_by_specialty"][specialty_id]
        for key in ("code", "name", "room_type"):
            if not isinstance(room.get(key), str) or not room[key].strip():
                raise MigrationError("Room mapping is incomplete")
        for key in ("code", "name", "room_type"):
            if not isinstance(service.get(key), str) or not service[key].strip():
                raise MigrationError("Service mapping is incomplete")
        if not isinstance(service.get("duration_minutes"), int) or service["duration_minutes"] <= 0:
            raise MigrationError("Service duration mapping is invalid")
        if any(not isinstance(service.get(key, 0), int) or service.get(key, 0) < 0
               for key in ("buffer_before_minutes", "buffer_after_minutes")):
            raise MigrationError("Service buffer mapping is invalid")


def _target_has_business_data(db) -> bool:
    tables = (
        Organization, Specialty, StaffMember, Practitioner, Patient, Appointment,
        Encounter, Report, MigrationBatch,
    )
    return any(int(db.scalar(select(func.count()).select_from(model)) or 0) for model in tables)


def verify_document_bytes(expected_sha256: str, content: bytes) -> None:
    if not re.fullmatch(r"[0-9a-f]{64}", expected_sha256) or sha256(content).hexdigest() != expected_sha256:
        raise MigrationError("Legacy document integrity mismatch")


def migrate_v1_copy(
    settings: Settings,
    session_factory,
    *,
    source_copy: Path,
    expected_source_sha256: str,
    mapping_path: Path,
    reference_time: datetime,
) -> MigrationResult:
    require_migration_target(settings)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise MigrationError("Reference time must be timezone-aware")
    if not source_copy.is_file():
        raise MigrationError("Verified legacy source copy does not exist")
    source_hash = file_sha256(source_copy)
    if source_hash.casefold() != expected_source_sha256.casefold():
        raise MigrationError("Legacy source copy hash does not match the approved hash")
    mapping, mapping_hash = load_mapping(mapping_path)
    source = extract_source(source_copy)
    validate_source(source)
    _validate_mapping(mapping, source)
    now = reference_time.astimezone(timezone.utc)
    batch_public_id = _uuid4("batch", source_hash, mapping_hash, now.isoformat())

    with session_factory() as db:
        existing = db.scalar(select(MigrationBatch).where(MigrationBatch.public_id == batch_public_id))
        if existing is not None:
            return MigrationResult(existing.public_id, existing.reconciliation_json, False)
        if _target_has_business_data(db):
            raise MigrationError("Migration target is not empty")

    counts = {table: len(rows) for table, rows in source.items()}
    visit_states = dict(Counter(row["stato"] for row in source["visite"]))
    mapped = Counter()
    target_states = Counter()
    remediation = Counter()
    warnings = Counter()

    with session_factory.begin() as db:
        batch = MigrationBatch(
            public_id=batch_public_id, source_sha256=source_hash,
            source_schema_version=SOURCE_SCHEMA_VERSION, mapping_sha256=mapping_hash,
            reference_time=now, status="SUCCEEDED", reconciliation_json={},
            created_at=now, finished_at=now,
        )
        db.add(batch); db.flush()

        def provenance(entity: str, legacy_id: int, target, outcome="MAPPED", reason=None):
            db.add(LegacyProvenance(
                public_id=_uuid4("provenance", source_hash, entity, legacy_id),
                migration_batch_id=batch.id, legacy_entity=entity, legacy_id=legacy_id,
                target_entity=target.__class__.__name__ if target is not None else None,
                target_public_id=target.public_id if target is not None else None,
                outcome=outcome, reason_code=reason,
            ))

        org = Organization(
            public_id=_uuid4("target", source_hash, "organization", 1),
            code=mapping["organization"]["code"], name=mapping["organization"]["name"],
            status="ACTIVE", created_at=now, updated_at=now,
        )
        db.add(org); db.flush()
        location = Location(
            public_id=_uuid4("target", source_hash, "location", 1), organization_id=org.id,
            code=mapping["location"]["code"], name=mapping["location"]["name"],
            address=mapping["location"].get("address"), status="ACTIVE",
            created_at=now, updated_at=now,
        )
        db.add(location); db.flush()

        specialties = {}
        rooms = {}
        services = {}
        for row in source["specialita"]:
            legacy_id = int(row["id"])
            specialty = Specialty(
                public_id=_uuid4("target", source_hash, "specialita", legacy_id),
                code=f"V1-SPEC-{legacy_id}", normalized_name=f"v1-{legacy_id}-{_normalized(row['nome'])}",
                name=row["nome"], description=row["descrizione"], status="ACTIVE",
                created_at=now, updated_at=now,
            )
            room_map = mapping["room_by_specialty"][str(legacy_id)]
            service_map = mapping["service_by_specialty"][str(legacy_id)]
            db.add(specialty); db.flush()
            room = Room(
                public_id=_uuid4("target", source_hash, "room", legacy_id), location_id=location.id,
                code=room_map["code"], name=room_map["name"], room_type=room_map["room_type"],
                capacity=int(room_map.get("capacity", 1)), status="ACTIVE", created_at=now, updated_at=now,
            )
            service = HealthcareService(
                public_id=_uuid4("target", source_hash, "service", legacy_id),
                organization_id=org.id, specialty_id=specialty.id,
                code=service_map["code"], name=service_map["name"],
                duration_minutes=service_map["duration_minutes"],
                buffer_before_minutes=service_map.get("buffer_before_minutes", 0),
                buffer_after_minutes=service_map.get("buffer_after_minutes", 0),
                required_room_type=service_map["room_type"], price_amount=None,
                price_currency="EUR", status="ACTIVE", created_at=now, updated_at=now,
            )
            db.add_all([room, service]); db.flush()
            specialties[legacy_id], rooms[legacy_id], services[legacy_id] = specialty, room, service
            provenance("specialita", legacy_id, specialty); mapped["specialita"] += 1

        practitioners = {}
        doctor_specialty = {}
        for row in source["medici"]:
            legacy_id = int(row["id"]); specialty_id = int(row["id_specialita"])
            status = "ACTIVE" if row["attivo"] else "INACTIVE"
            created = _rome_datetime(row["created_at"])
            staff = StaffMember(
                public_id=_uuid4("target", source_hash, "staff", legacy_id),
                organization_id=org.id, user_id=None, employee_code=f"V1-MED-{legacy_id}",
                first_name=row["nome"], last_name=row["cognome"], email=row["email"],
                status=status, created_at=created, updated_at=created,
            )
            db.add(staff); db.flush()
            practitioner = Practitioner(
                public_id=_uuid4("target", source_hash, "medico", legacy_id),
                staff_member_id=staff.id, registration_scheme="V1-LEGACY-UNVERIFIED",
                registration_number=row["numero_albo"], status=status,
                created_at=created, updated_at=created,
            )
            db.add(practitioner); db.flush()
            db.add_all([
                PractitionerRole(
                    public_id=_uuid4("target", source_hash, "practitioner-role", legacy_id),
                    practitioner_id=practitioner.id, code="SPECIALIST",
                    specialty_id=specialties[specialty_id].id, location_id=location.id,
                    status="ACTIVE" if row["attivo"] else "REVOKED",
                    created_at=created, updated_at=created,
                ),
                PractitionerService(
                    public_id=_uuid4("target", source_hash, "practitioner-service", legacy_id),
                    practitioner_id=practitioner.id,
                    healthcare_service_id=services[specialty_id].id, location_id=location.id,
                    status="REVOKED", created_at=created, updated_at=created,
                ),
            ])
            practitioners[legacy_id] = practitioner; doctor_specialty[legacy_id] = specialty_id
            provenance("medici", legacy_id, practitioner); mapped["medici"] += 1
            warnings["LEGACY_CREDENTIAL_REQUIRES_VERIFICATION"] += 1

        patients = {}
        for row in source["pazienti"]:
            legacy_id = int(row["id"]); created = _rome_datetime(row["created_at"])
            patient = Patient(
                public_id=_uuid4("target", source_hash, "paziente", legacy_id),
                organization_id=org.id, normalized_fiscal_code=row["codice_fiscale"].strip().upper(),
                first_name=row["nome"], last_name=row["cognome"],
                date_of_birth=_parse_date(row["data_nascita"]), email=row["email"],
                phone=row["telefono"], address=None, status="ACTIVE",
                created_at=created, updated_at=created,
            )
            db.add(patient); db.flush(); patients[legacy_id] = patient
            provenance("pazienti", legacy_id, patient); mapped["pazienti"] += 1

        notice = PrivacyNoticeVersion(
            public_id=_uuid4("target", source_hash, "privacy-notice", 1),
            organization_id=org.id, version_code="V1-LEGACY",
            title="Informativa legacy V1", body="Contenuto non disponibile nella fonte V1.",
            status="DRAFT", created_by=None, created_at=now,
        )
        db.add(notice); db.flush()
        put_in_force(db, notice, now=now, expected_current=None)
        for row in source["pazienti"]:
            legacy_id = int(row["id"])
            if row["consenso_privacy"]:
                if not row["data_consenso"]:
                    raise MigrationError("Legacy consent grant has no recorded timestamp")
                consent = ConsentRecord(
                    public_id=_uuid4("target", source_hash, "consenso", legacy_id),
                    patient_id=patients[legacy_id].id,
                    privacy_notice_version_id=notice.id, actor_user_id=None,
                    status="GRANTED", decision="GRANTED", purpose_code="CARE",
                    collection_channel="V1_LEGACY", recorded_at=_rome_datetime(row["data_consenso"]),
                )
                db.add(consent); db.flush(); provenance("consenso", legacy_id, consent)
                mapped["consensi"] += 1
            else:
                provenance("consenso", legacy_id, None, "SKIPPED", "NO_ACTIVE_LEGACY_GRANT")
                warnings["NO_ACTIVE_LEGACY_GRANT"] += 1

        visits = {}
        encounters = {}
        visit_rows = {int(row["id"]): row for row in source["visite"]}
        for row in source["visite"]:
            legacy_id = int(row["id"]); starts = _rome_datetime(row["data_ora"])
            doctor_id = int(row["id_medico"]); specialty_id = doctor_specialty[doctor_id]
            service = services[specialty_id]
            duration = service.duration_minutes
            if row["stato"] == "PRENOTATA" and starts <= now:
                provenance("visite", legacy_id, None, "NEEDS_REMEDIATION", "PAST_BOOKED")
                remediation["visite.PAST_BOOKED"] += 1
                continue
            target_status = {"PRENOTATA": "BOOKED", "ANNULLATA": "CANCELLED", "EFFETTUATA": "FULFILLED"}[row["stato"]]
            created = _rome_datetime(row["created_at"])
            ends = starts + timedelta(minutes=duration)
            appointment = Appointment(
                public_id=_uuid4("target", source_hash, "visita", legacy_id),
                organization_id=org.id, patient_id=patients[int(row["id_paziente"])].id,
                practitioner_id=practitioners[doctor_id].id, room_id=rooms[specialty_id].id,
                healthcare_service_id=service.id, location_id=location.id,
                starts_at=starts, ends_at=ends,
                occupancy_starts_at=starts - timedelta(minutes=service.buffer_before_minutes),
                occupancy_ends_at=ends + timedelta(minutes=service.buffer_after_minutes),
                service_code_snapshot=service.code, service_name_snapshot=service.name,
                duration_minutes=duration, buffer_before_minutes=service.buffer_before_minutes,
                buffer_after_minutes=service.buffer_after_minutes,
                price_amount_snapshot=None, price_currency_snapshot="EUR", status=target_status,
                created_at=created, updated_at=created,
            )
            db.add(appointment); db.flush(); visits[legacy_id] = appointment
            db.add(AppointmentHistory(
                public_id=_uuid4("target", source_hash, "visita-history", legacy_id),
                appointment_id=appointment.id, sequence=1, event_code=target_status,
                actor_user_id=None, occurred_at=starts, reason_code="LEGACY_IMPORT",
                before_json={}, after_json={"status": target_status, "source": "V1"},
            ))
            provenance("visite", legacy_id, appointment); mapped["visite"] += 1
            target_states[target_status] += 1
            if target_status == "FULFILLED":
                encounter = Encounter(
                    public_id=_uuid4("target", source_hash, "encounter", legacy_id),
                    organization_id=org.id, location_id=location.id,
                    appointment_id=appointment.id, patient_id=appointment.patient_id,
                    responsible_practitioner_id=appointment.practitioner_id,
                    status="COMPLETED", started_at=starts, completed_at=ends,
                    created_at=starts, updated_at=ends,
                )
                db.add(encounter); db.flush(); encounters[legacy_id] = encounter
                mapped["encounters"] += 1

        for row in source["referti"]:
            legacy_id = int(row["id"]); visit_id = int(row["id_visita"])
            if visit_id not in encounters:
                raise MigrationError("Legacy report is not attached to an imported fulfilled visit")
            visit = visit_rows[visit_id]; encounter = encounters[visit_id]
            occurred = _rome_datetime(row["data_emissione"])
            report = Report(
                public_id=_uuid4("target", source_hash, "referto", legacy_id),
                organization_id=org.id, encounter_id=encounter.id,
                patient_id=encounter.patient_id,
                author_practitioner_id=practitioners[int(visit["id_medico"])].id,
                report_type="V1_LEGACY", sequence=1, status="FINAL",
                created_at=occurred, updated_at=occurred,
            )
            db.add(report); db.flush()
            version = ReportVersion(
                public_id=_uuid4("target", source_hash, "referto-version", legacy_id),
                report_id=report.id, version_no=1, status="FINAL", body=row["diagnosi"],
                author_practitioner_id=report.author_practitioner_id, agent_user_id=None,
                agent_role="MIGRATION", activity="MIGRATE", occurred_at=occurred,
                recorded_at=occurred, finalized_at=occurred,
            )
            db.add(version); db.flush(); report.current_version_id = version.id
            provenance("referti", legacy_id, report); mapped["referti"] += 1
            mapped["report_versions"] += 1

        reconciliation = {
            "schema_version": 1,
            "source": {"sha256": source_hash, "schema": SOURCE_SCHEMA_VERSION,
                       "counts": counts, "visit_states": visit_states},
            "target": {
                "specialties": mapped["specialita"], "practitioners": mapped["medici"],
                "patients": mapped["pazienti"], "consents": mapped["consensi"],
                "appointments": mapped["visite"], "encounters": mapped["encounters"],
                "reports": mapped["referti"], "report_versions": mapped["report_versions"],
                "users": 0, "patient_account_links": 0, "care_relationships": 0,
                "availability_templates": 0, "professional_credentials": 0,
                "appointment_states": dict(sorted(target_states.items())),
            },
            "mapped": dict(sorted(mapped.items())), "skipped": {"consensi": warnings["NO_ACTIVE_LEGACY_GRANT"]},
            "rejected": {}, "warnings": dict(sorted(warnings.items())),
            "unmappable": dict(sorted(remediation.items())),
            "invariants": {
                "no_users_invented": True, "no_availability_invented": True,
                "no_care_relationships_invented": True,
                "fulfilled_have_completed_encounter": mapped["encounters"] == visit_states.get("EFFETTUATA", 0),
                "reports_have_final_version": mapped["referti"] == mapped["report_versions"],
                "cancelled_state_mapping": target_states["CANCELLED"] == visit_states.get("ANNULLATA", 0),
                "fulfilled_state_mapping": target_states["FULFILLED"] == visit_states.get("EFFETTUATA", 0),
                "future_booked_only": target_states["BOOKED"] + remediation["visite.PAST_BOOKED"] == visit_states.get("PRENOTATA", 0),
            },
        }
        if not all(reconciliation["invariants"].values()):
            raise MigrationError("Migration reconciliation invariant failed")
        batch.reconciliation_json = reconciliation
        db.flush()
        if file_sha256(source_copy) != source_hash:
            raise MigrationError("Legacy source copy changed during import")

    return MigrationResult(batch_public_id, reconciliation, True)


def render_reconciliation_markdown(result: MigrationResult) -> str:
    report = result.reconciliation
    lines = [
        "# V1 → V2 migration reconciliation", "",
        f"- Batch: `{result.batch_public_id}`",
        f"- Source SHA-256: `{report['source']['sha256']}`",
        f"- Source schema: `{report['source']['schema']}`", "",
        "## Counts", "", "| Entity | Source | Target |", "|---|---:|---:|",
    ]
    target_map = {"specialita": "specialties", "medici": "practitioners", "pazienti": "patients",
                  "visite": "appointments", "referti": "reports"}
    for source_name, target_name in target_map.items():
        lines.append(f"| {source_name} → {target_name} | {report['source']['counts'][source_name]} | {report['target'][target_name]} |")
    lines += ["", "## Remediation", ""]
    if report["unmappable"]:
        lines += [f"- `{key}`: {value}" for key, value in report["unmappable"].items()]
    else:
        lines.append("- None")
    lines += ["", "The report intentionally contains no patient, clinician, or clinical body values.", ""]
    return "\n".join(lines)
