"""Create the deterministic, synthetic Core performance profile on a guarded DB."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import re
import sys
from uuid import UUID

from sqlalchemy import func, select, text

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.appointments.models import Appointment
from app.v2.demo.generator import DEMO_PASSWORD, generate_demo_dataset
from app.v2.identity.models import AuditEvent, Role, User, UserRole
from app.v2.identity.security import PasswordService, normalize_email
from app.v2.organization.models import Organization, Patient
from app.v2.platform.config import AppEnvironment, Settings, load_settings
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.platform.safety import require_safe_test_database


PERFORMANCE_DATABASE_RE = re.compile(r"^salus_test_perf_[a-z0-9]+(?:_[a-z0-9]+)*$")
TARGET_PATIENTS = 50_000
TARGET_APPOINTMENTS = 200_000
TARGET_AUDIT_EVENTS = 500_000


class PerformanceDataError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class PerformanceCounts:
    patients: int
    appointments: int
    audit_events: int


def require_performance_database(settings: Settings) -> None:
    require_safe_test_database(settings)
    database = settings.sqlalchemy_url().database or ""
    if settings.app_env is not AppEnvironment.TEST or not PERFORMANCE_DATABASE_RE.fullmatch(database):
        raise PerformanceDataError(
            "Performance data requires an isolated salus_test_perf_<suffix> database"
        )


def _uuid4_sql(namespace: str) -> str:
    digest = f"md5(CAST(:seed AS text) || ':{namespace}:' || CAST(g AS text))"
    return (
        "(substr({d},1,8)||'-'||substr({d},9,4)||'-4'||substr({d},14,3)||"
        "'-a'||substr({d},18,3)||'-'||substr({d},21,12))::uuid"
    ).format(d=digest)


def _benchmark_uuid(seed: int, label: str) -> UUID:
    raw = bytearray(sha256(f"salus-performance:{seed}:{label}".encode()).digest()[:16])
    raw[6] = (raw[6] & 0x0F) | 0x40
    raw[8] = (raw[8] & 0x3F) | 0x80
    return UUID(bytes=bytes(raw))


def _ensure_release_gate_accounts(factory, *, seed: int, organization: Organization,
                                  reference_time: datetime) -> None:
    """Add only the two actors needed by post-F32 release performance probes."""
    suffix = f"{seed:08x}"
    password_hash: str | None = None
    with factory.begin() as db:
        roles = {
            row.code: row
            for row in db.scalars(
                select(Role).where(Role.code.in_(("HEALTH_MANAGER", "SYSADMIN")))
            )
        }
        if set(roles) != {"HEALTH_MANAGER", "SYSADMIN"}:
            raise PerformanceDataError(
                "Release-gate roles are missing; migrate the database first"
            )
        for role_code in ("HEALTH_MANAGER", "SYSADMIN"):
            email = normalize_email(f"{role_code.lower()}.{suffix}@demo.example.com")
            if db.scalar(
                select(User.id).where(User.normalized_email == email.lookup_key)
            ) is not None:
                continue
            if password_hash is None:
                password_hash = PasswordService().hash(DEMO_PASSWORD)
            user = User(
                public_id=_benchmark_uuid(seed, f"user-{role_code}"),
                email=email.email,
                normalized_email=email.lookup_key,
                password_hash=password_hash,
                status="ACTIVE",
                created_at=reference_time,
                updated_at=reference_time,
            )
            db.add(user)
            db.flush()
            db.add(UserRole(
                public_id=_benchmark_uuid(seed, f"user-role-{role_code}"),
                user_id=user.id,
                role_id=roles[role_code].id,
                active=True,
                organization_id=None if role_code == "SYSADMIN" else organization.id,
                location_id=None,
            ))


def _counts(factory, organization_id: int) -> PerformanceCounts:
    with factory() as db:
        return PerformanceCounts(
            patients=int(db.scalar(select(func.count()).select_from(Patient).where(
                Patient.organization_id == organization_id
            )) or 0),
            appointments=int(db.scalar(select(func.count()).select_from(Appointment).where(
                Appointment.organization_id == organization_id
            )) or 0),
            audit_events=int(db.scalar(select(func.count()).select_from(AuditEvent)) or 0),
        )


def generate(settings: Settings, *, seed: int, reference_time: datetime,
             storage_root: Path) -> tuple[PerformanceCounts, bool]:
    require_performance_database(settings)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise PerformanceDataError("Reference time must be timezone-aware")
    engine = create_v2_engine(settings)
    factory = create_session_factory(engine)
    suffix = f"{seed:08x}"
    organization_code = f"SALUS-DEMO-{suffix}"
    try:
        with factory() as db:
            organization = db.scalar(
                select(Organization).where(Organization.code == organization_code)
            )
        if organization is None:
            generate_demo_dataset(
                settings,
                factory,
                seed=seed,
                reference_time=reference_time,
                storage_root=storage_root,
            )
            with factory() as db:
                organization = db.scalar(
                    select(Organization).where(Organization.code == organization_code)
                )
        if organization is None:
            raise PerformanceDataError("Synthetic organization was not created")
        _ensure_release_gate_accounts(
            factory,
            seed=seed,
            organization=organization,
            reference_time=reference_time,
        )
        current = _counts(factory, organization.id)
        target = PerformanceCounts(
            TARGET_PATIENTS, TARGET_APPOINTMENTS, TARGET_AUDIT_EVENTS
        )
        if current == target:
            return current, False
        if current.patients not in {2, TARGET_PATIENTS} or current.appointments not in {
            2, TARGET_APPOINTMENTS
        } or current.audit_events not in {1, TARGET_AUDIT_EVENTS}:
            raise PerformanceDataError(
                f"Partial or unexpected performance dataset: {asdict(current)}"
            )

        parameters = {
            "seed": seed,
            "organization_id": organization.id,
            "reference_time": reference_time,
        }
        with engine.begin() as connection:
            if current.patients == 2:
                connection.execute(
                    text(
                        f"""
                        INSERT INTO patients_v2
                          (public_id, organization_id, normalized_fiscal_code,
                           first_name, last_name, date_of_birth, email, status,
                           version, created_at, updated_at)
                        SELECT {_uuid4_sql('patient')}, :organization_id,
                               'SYNTHPERF' || lpad(g::text, 10, '0'),
                               'Patient' || g, 'Synthetic' || (g % 1000),
                               DATE '1940-01-01' + ((g % 22000)::int),
                               'perf' || g || '@example.invalid', 'ACTIVE', 1,
                               :reference_time, :reference_time
                        FROM generate_series(3, {TARGET_PATIENTS}) AS series(g)
                        """
                    ),
                    parameters,
                )
            if current.appointments == 2:
                connection.execute(
                    text(
                        f"""
                        WITH ids AS (
                          SELECT array_agg(id ORDER BY id) AS patient_ids
                          FROM patients_v2 WHERE organization_id = :organization_id
                        ), masters AS (
                          SELECT p.id AS practitioner_id, r.id AS room_id,
                                 s.id AS service_id, l.id AS location_id,
                                 s.code AS service_code, s.name AS service_name
                          FROM practitioners p
                          JOIN staff_members st ON st.id = p.staff_member_id
                          JOIN locations l ON l.organization_id = st.organization_id
                          JOIN rooms r ON r.location_id = l.id
                          JOIN healthcare_services s ON s.organization_id = st.organization_id
                          WHERE st.organization_id = :organization_id
                          ORDER BY p.id, r.id, s.id LIMIT 1
                        )
                        INSERT INTO appointments
                          (public_id, organization_id, patient_id, practitioner_id,
                           room_id, healthcare_service_id, location_id, starts_at,
                           ends_at, occupancy_starts_at, occupancy_ends_at,
                           service_code_snapshot, service_name_snapshot,
                           duration_minutes, buffer_before_minutes,
                           buffer_after_minutes, price_amount_snapshot,
                           price_currency_snapshot, status, version, created_at,
                           updated_at, cancelled_at)
                        SELECT {_uuid4_sql('appointment')}, :organization_id,
                               ids.patient_ids[1 + ((g - 1) % array_length(ids.patient_ids, 1))],
                               masters.practitioner_id, masters.room_id,
                               masters.service_id, masters.location_id,
                               :reference_time - interval '730 days' + g * interval '2 minutes',
                               :reference_time - interval '730 days' + g * interval '2 minutes' + interval '30 minutes',
                               :reference_time - interval '730 days' + g * interval '2 minutes' - interval '5 minutes',
                               :reference_time - interval '730 days' + g * interval '2 minutes' + interval '40 minutes',
                               masters.service_code, masters.service_name, 30, 5, 10,
                               75.00, 'EUR',
                               CASE WHEN g % 5 = 0 THEN 'NO_SHOW' ELSE 'CANCELLED' END,
                               1, :reference_time, :reference_time,
                               CASE WHEN g % 5 = 0 THEN NULL ELSE :reference_time END
                        FROM generate_series(3, {TARGET_APPOINTMENTS}) AS series(g)
                        CROSS JOIN ids CROSS JOIN masters
                        """
                    ),
                    parameters,
                )
            if current.audit_events == 1:
                connection.execute(
                    text(
                        f"""
                        INSERT INTO audit_events
                          (public_id, occurred_at, event_code, outcome,
                           active_role_code, target_type, target_public_id,
                           request_id, metadata_json, schema_version)
                        SELECT {_uuid4_sql('audit')},
                               :reference_time - (g % 525600) * interval '1 minute',
                               CASE WHEN g % 4 = 0 THEN 'PATIENT_RECORD_READ'
                                    WHEN g % 4 = 1 THEN 'APPOINTMENT_CREATED'
                                    WHEN g % 4 = 2 THEN 'REPORT_READ'
                                    ELSE 'ACCESS_DENIED' END,
                               CASE WHEN g % 4 = 3 THEN 'DENIED' ELSE 'SUCCESS' END,
                               CASE WHEN g % 4 = 0 THEN 'RECEPTION'
                                    WHEN g % 4 = 1 THEN 'PATIENT'
                                    WHEN g % 4 = 2 THEN 'DOCTOR'
                                    ELSE 'AUDITOR' END,
                               NULL, NULL, 'perf-' || g, '{{}}'::jsonb, 1
                        FROM generate_series(2, {TARGET_AUDIT_EVENTS}) AS series(g)
                        """
                    ),
                    parameters,
                )
            connection.execute(text("ANALYZE patients_v2"))
            connection.execute(text("ANALYZE appointments"))
            connection.execute(text("ANALYZE audit_events"))
        final = _counts(factory, organization.id)
        if final != target:
            raise PerformanceDataError(
                f"Performance dataset reconciliation failed: {asdict(final)}"
            )
        return final, True
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20260915)
    parser.add_argument("--reference-time", required=True)
    parser.add_argument("--storage-root", type=Path, required=True)
    args = parser.parse_args()
    settings = load_settings()
    counts, created = generate(
        settings,
        seed=args.seed,
        reference_time=datetime.fromisoformat(args.reference_time),
        storage_root=args.storage_root,
    )
    print({"created": created, "seed": args.seed, **asdict(counts)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
