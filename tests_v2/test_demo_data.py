"""Phase 20 deterministic demo generation and destructive-target safety."""

from datetime import datetime, timezone

import pytest
from sqlalchemy import select

from app.v2.demo.generator import DemoDataError, EXPECTED_COUNTS, generate_demo_dataset, require_demo_database
from app.v2.identity.models import User
from app.v2.notifications.models import Notification
from app.v2.organization.models import Organization, Patient
from app.v2.patients.models import PatientAccountLink
from app.v2.platform.config import Settings
from app.v2.reports.models import Report
from tests_v2.identity_support import clear_identity_data


REFERENCE = datetime(2026, 9, 14, 9, 30, tzinfo=timezone.utc)
KEY_A = "11" * 32
KEY_B = "22" * 32


def settings(environment, database, acknowledgement=None):
    return Settings(
        _env_file=None, APP_ENV=environment,
        DATABASE_URL=f"postgresql+psycopg://u:p@localhost:5432/{database}",
        SALUS_TEST_DATABASE=acknowledgement,
        AUDIT_IP_HMAC_KEY=KEY_A, AUTH_THROTTLE_HMAC_KEY=KEY_B, MFA_ENCRYPTION_KEY="33" * 32,
    )


@pytest.mark.parametrize(
    "environment,database,acknowledgement",
    [
        ("production_like", "salus_demo", None),
        ("development", "salus_demo", None),
        ("demo", "salus_dev", None),
        ("demo", "salus_test", None),
        ("demo", "arbitrary", None),
        ("demo", "salus_demo", "1"),
        ("test", "salus_demo", "1"),
        ("test", "salus_testproduction", "1"),
        ("test", "salus_test_ci", None),
    ],
)
def test_demo_guard_fails_closed(environment, database, acknowledgement):
    with pytest.raises(DemoDataError):
        require_demo_database(settings(environment, database, acknowledgement))


def test_demo_guard_accepts_only_demo_or_explicit_safe_test_targets():
    require_demo_database(settings("demo", "salus_demo"))
    require_demo_database(settings("test", "salus_test_ci", "1"))


def test_demo_dataset_is_complete_idempotent_and_synthetic(identity_database, owner_settings, tmp_path):
    first = generate_demo_dataset(
        owner_settings, identity_database, seed=20260914,
        reference_time=REFERENCE, storage_root=tmp_path / "documents",
    )
    second = generate_demo_dataset(
        owner_settings, identity_database, seed=20260914,
        reference_time=REFERENCE, storage_root=tmp_path / "documents",
    )
    assert first.created is True and second.created is False
    assert first.counts == second.counts == EXPECTED_COUNTS
    with identity_database() as db:
        users = list(db.scalars(select(User).order_by(User.public_id)))
        patients = list(db.scalars(select(Patient).order_by(Patient.public_id)))
        organization = db.scalar(select(Organization))
        link = db.scalar(select(PatientAccountLink).where(PatientAccountLink.status == "ACTIVE"))
        report = db.scalar(select(Report))
        notification = db.scalar(select(Notification))
    assert all(user.email.endswith("@demo.example.com") for user in users)
    assert all("SYNTHETIC" in patient.normalized_fiscal_code for patient in patients)
    assert all(row.public_id.version == 4 for row in [organization, *users, *patients])
    assert report.patient_id == link.patient_id
    assert notification.recipient_user_id == link.user_id


def test_same_seed_and_clock_rebuilds_same_semantic_ids(identity_database, owner_settings, tmp_path):
    generate_demo_dataset(owner_settings, identity_database, seed=7, reference_time=REFERENCE,
                          storage_root=tmp_path / "first")
    with identity_database() as db:
        first = tuple(str(value) for value in db.scalars(select(Patient.public_id).order_by(Patient.public_id)))
    clear_identity_data(identity_database)
    generate_demo_dataset(owner_settings, identity_database, seed=7, reference_time=REFERENCE,
                          storage_root=tmp_path / "second")
    with identity_database() as db:
        second = tuple(str(value) for value in db.scalars(select(Patient.public_id).order_by(Patient.public_id)))
    assert first == second


def test_reference_time_must_be_aware(identity_database, owner_settings, tmp_path):
    with pytest.raises(DemoDataError, match="timezone-aware"):
        generate_demo_dataset(owner_settings, identity_database, seed=1,
                              reference_time=datetime(2026, 9, 14), storage_root=tmp_path / "docs")


def test_demo_patient_role_is_organization_wide_and_staff_roles_stay_site_bound(identity_database, owner_settings, tmp_path):
    """C04-F06 (C031-BL-E6-N2): migration 0015 treats a site-bound PATIENT role as an anomaly."""
    from app.v2.identity.models import Role, UserRole
    generate_demo_dataset(owner_settings, identity_database, seed=20260914,
                          reference_time=REFERENCE, storage_root=tmp_path / "documents")
    with identity_database() as db:
        rows = db.execute(select(Role.code, UserRole.organization_id, UserRole.location_id)
                          .join(Role, Role.id == UserRole.role_id)).all()
    by_code = {code: (organization_id, location_id) for code, organization_id, location_id in rows}
    assert by_code["PATIENT"][0] is not None and by_code["PATIENT"][1] is None
    assert all(location_id is not None for code, (_org, location_id) in by_code.items() if code != "PATIENT")
    # C04.2 review L06 item 6: the dict above keeps one row per role; every PATIENT row must hold, not only the last one
    patient_rows = [(organization_id, location_id) for code, organization_id, location_id in rows if code == "PATIENT"]
    assert patient_rows and all(org is not None and location is None for org, location in patient_rows)
