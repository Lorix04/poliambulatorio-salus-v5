"""Phase 21 mapping, safety, atomicity and reconciliation tests."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
import psycopg
import pytest
from sqlalchemy import func, select

from app.v2.migration.models import LegacyProvenance, MigrationBatch
from app.v2.migration.v1_import import (
    MigrationError, extract_source, migrate_v1_copy, require_migration_target,
    validate_source, verify_document_bytes,
)
from app.v2.organization.models import Patient
from app.v2.platform.config import Settings
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.reports.models import ReportVersion


REFERENCE = datetime(2026, 9, 14, 12, 0, tzinfo=timezone.utc)
TARGET_DB = "salus_test_migration_suite"


def _target_settings(owner_settings, database=TARGET_DB):
    url = owner_settings.sqlalchemy_url().set(database=database)
    return Settings(
        _env_file=None, APP_ENV="test", DATABASE_URL=url.render_as_string(hide_password=False),
        SALUS_TEST_DATABASE="1", ORGANIZATION_TIMEZONE="Europe/Rome",
        AUDIT_IP_HMAC_KEY="11" * 32, AUTH_THROTTLE_HMAC_KEY="22" * 32, MFA_ENCRYPTION_KEY="33" * 32,
    )


@pytest.fixture
def migration_database(owner_settings, monkeypatch):
    admin = owner_settings.sqlalchemy_url().set(database="postgres")
    admin_dsn = admin.render_as_string(hide_password=False).replace("postgresql+psycopg://", "postgresql://")
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (TARGET_DB,))
        connection.execute(f'DROP DATABASE IF EXISTS "{TARGET_DB}"')
        connection.execute(f'CREATE DATABASE "{TARGET_DB}"')
    settings = _target_settings(owner_settings)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("SALUS_TEST_DATABASE", "1")
    monkeypatch.setenv("DATABASE_URL", settings.database_dsn())
    command.upgrade(Config("alembic.ini"), "head")
    engine = create_v2_engine(settings)
    factory = create_session_factory(engine)
    yield settings, factory
    engine.dispose()
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=%s", (TARGET_DB,))
        connection.execute(f'DROP DATABASE IF EXISTS "{TARGET_DB}"')


def _write_source(path: Path, *, second_specialty=False, diagnosis="Sintesi clinica legacy") -> str:
    connection = sqlite3.connect(path)
    connection.executescript("""
CREATE TABLE specialita(id INTEGER, nome TEXT, descrizione TEXT);
CREATE TABLE medici(id INTEGER, id_specialita INTEGER, nome TEXT, cognome TEXT, email TEXT, numero_albo TEXT, attivo INTEGER, created_at TEXT);
CREATE TABLE pazienti(id INTEGER, codice_fiscale TEXT, nome TEXT, cognome TEXT, data_nascita TEXT, email TEXT, telefono TEXT, consenso_privacy INTEGER, data_consenso TEXT, created_at TEXT);
CREATE TABLE visite(id INTEGER, id_paziente INTEGER, id_medico INTEGER, data_ora TEXT, stato TEXT, motivo TEXT, created_at TEXT);
CREATE TABLE referti(id INTEGER, id_visita INTEGER, diagnosi TEXT, data_emissione TEXT, created_at TEXT);
""")
    connection.execute("INSERT INTO specialita VALUES(1,'Cardiologia','Legacy')")
    if second_specialty:
        connection.execute("INSERT INTO specialita VALUES(2,'Ortopedia','Legacy')")
    connection.execute("INSERT INTO medici VALUES(1,1,'Ada','Medico','ada@example.com','V1-1',1,'2026-01-01 09:00:00')")
    connection.execute("INSERT INTO pazienti VALUES(1,'SYNTHETIC0000001','Pia','Esempio','1990-01-01','pia@example.com','000',1,'2026-01-02 09:00:00','2026-01-01 09:00:00')")
    connection.executemany("INSERT INTO visite VALUES(?,?,?,?,?,?,?)", [
        (1, 1, 1, "2026-08-01 09:00:00", "EFFETTUATA", "legacy", "2026-01-01 09:00:00"),
        (2, 1, 1, "2026-08-02 09:00:00", "ANNULLATA", "legacy", "2026-01-01 09:00:00"),
        (3, 1, 1, "2026-08-03 09:00:00", "PRENOTATA", "legacy", "2026-01-01 09:00:00"),
        (4, 1, 1, "2026-10-01 09:00:00", "PRENOTATA", "legacy", "2026-01-01 09:00:00"),
    ])
    connection.execute("INSERT INTO referti VALUES(1,1,?,'2026-08-01 09:30:00','2026-08-01 09:30:00')", (diagnosis,))
    connection.commit(); connection.close()
    return sha256(path.read_bytes()).hexdigest()


def _write_mapping(path: Path, *, second_specialty=False, duplicate_room=False):
    mapping = {
        "organization": {"code": "MIGRATION-TEST", "name": "Synthetic migration"},
        "location": {"code": "LEGACY", "name": "Legacy location", "address": None},
        "room_by_specialty": {
            "1": {"code": "R1", "name": "Room 1", "room_type": "GENERAL", "capacity": 1},
        },
        "service_by_specialty": {
            "1": {"code": "S1", "name": "Service 1", "room_type": "GENERAL", "duration_minutes": 30, "buffer_before_minutes": 0, "buffer_after_minutes": 0},
        },
    }
    if second_specialty:
        mapping["room_by_specialty"]["2"] = {"code": "R1" if duplicate_room else "R2", "name": "Room 2", "room_type": "GENERAL", "capacity": 1}
        mapping["service_by_specialty"]["2"] = {"code": "S2", "name": "Service 2", "room_type": "GENERAL", "duration_minutes": 30, "buffer_before_minutes": 0, "buffer_after_minutes": 0}
    path.write_text(json.dumps(mapping), encoding="utf-8")


@pytest.mark.parametrize("environment,database,ack", [
    ("development", TARGET_DB, "1"), ("test", "salus_test", "1"),
    ("test", "salus_test_migration_suite", None), ("production_like", TARGET_DB, "1"),
])
def test_migration_target_guard_fails_closed(owner_settings, environment, database, ack):
    settings = _target_settings(owner_settings, database)
    data = settings.model_dump()
    data.update(app_env=environment, salus_test_database=ack)
    with pytest.raises(MigrationError):
        require_migration_target(Settings(_env_file=None, **data))


def test_mapping_reconciliation_and_rerun_are_deterministic(migration_database, tmp_path):
    settings, factory = migration_database
    source = tmp_path / "source.db"; mapping = tmp_path / "mapping.json"
    source_hash = _write_source(source); _write_mapping(mapping)
    first = migrate_v1_copy(settings, factory, source_copy=source,
                            expected_source_sha256=source_hash, mapping_path=mapping,
                            reference_time=REFERENCE)
    second = migrate_v1_copy(settings, factory, source_copy=source,
                             expected_source_sha256=source_hash, mapping_path=mapping,
                             reference_time=REFERENCE)
    assert first.created is True and second.created is False
    assert first.batch_public_id == second.batch_public_id
    assert first.reconciliation["target"] == {
        "specialties": 1, "practitioners": 1, "patients": 1, "consents": 1,
        "appointments": 3, "encounters": 1, "reports": 1, "report_versions": 1,
        "users": 0, "patient_account_links": 0, "care_relationships": 0,
        "availability_templates": 0, "professional_credentials": 0,
        "appointment_states": {"BOOKED": 1, "CANCELLED": 1, "FULFILLED": 1},
    }
    assert first.reconciliation["unmappable"] == {"visite.PAST_BOOKED": 1}
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(MigrationBatch)) == 1
        assert db.scalar(select(func.count()).select_from(Patient)) == 1
        version = db.scalar(select(ReportVersion))
        assert version.status == "FINAL" and version.agent_user_id is None and version.activity == "MIGRATE"
        assert db.scalar(select(func.count()).select_from(LegacyProvenance)) == 9
        # C08: the importer publishes the notice through `put_in_force`; one in force after the rerun too, and the consent points to it
        notice = db.scalars(select(PrivacyNoticeVersion)).one()
        assert (notice.status, notice.published_at, notice.retired_at) == ("PUBLISHED", REFERENCE, None)
        assert [consent.privacy_notice_version_id for consent in db.scalars(select(ConsentRecord))] == [notice.id]
    alternate = json.loads(mapping.read_text(encoding="utf-8"))
    alternate["organization"]["name"] = "A different approved mapping"
    mapping.write_text(json.dumps(alternate), encoding="utf-8")
    with pytest.raises(MigrationError, match="not empty"):
        migrate_v1_copy(settings, factory, source_copy=source,
                        expected_source_sha256=source_hash, mapping_path=mapping,
                        reference_time=REFERENCE)


def test_bad_source_shapes_are_rejected_before_target_use(tmp_path):
    corrupt = tmp_path / "corrupt.db"; corrupt.write_bytes(b"not sqlite")
    with pytest.raises(MigrationError, match="extraction|corrupt"):
        extract_source(corrupt)
    wrong = tmp_path / "wrong.db"
    sqlite3.connect(wrong).execute("CREATE TABLE other(id INTEGER)").connection.close()
    with pytest.raises(MigrationError, match="schema"):
        extract_source(wrong)


def test_duplicate_broken_relation_and_unknown_state_are_rejected(tmp_path):
    source_path = tmp_path / "source.db"; _write_source(source_path)
    source = extract_source(source_path)
    source["pazienti"].append(dict(source["pazienti"][0]))
    with pytest.raises(MigrationError, match="Duplicate"):
        validate_source(source)
    source = extract_source(source_path); source["visite"][0]["id_medico"] = 999
    with pytest.raises(MigrationError, match="Broken"):
        validate_source(source)
    source = extract_source(source_path); source["visite"][0]["stato"] = "UNKNOWN"
    with pytest.raises(MigrationError, match="Unmappable"):
        validate_source(source)


def test_hash_and_document_mismatch_fail_closed(migration_database, tmp_path):
    settings, factory = migration_database
    source = tmp_path / "source.db"; mapping = tmp_path / "mapping.json"
    _write_source(source); _write_mapping(mapping)
    with pytest.raises(MigrationError, match="hash"):
        migrate_v1_copy(settings, factory, source_copy=source,
                        expected_source_sha256="0" * 64, mapping_path=mapping,
                        reference_time=REFERENCE)
    with pytest.raises(MigrationError, match="integrity"):
        verify_document_bytes("0" * 64, b"synthetic")
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(MigrationBatch)) == 0


def test_database_failure_rolls_back_entire_import(migration_database, tmp_path):
    settings, factory = migration_database
    source = tmp_path / "source.db"; mapping = tmp_path / "mapping.json"
    source_hash = _write_source(source, second_specialty=True)
    _write_mapping(mapping, second_specialty=True, duplicate_room=True)
    with pytest.raises(Exception):
        migrate_v1_copy(settings, factory, source_copy=source,
                        expected_source_sha256=source_hash, mapping_path=mapping,
                        reference_time=REFERENCE)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(MigrationBatch)) == 0
        assert db.scalar(select(func.count()).select_from(Patient)) == 0
