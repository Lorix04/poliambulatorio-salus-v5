"""Phase 16 real backup/isolated-restore and fail-closed integrity tests."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from uuid import UUID, uuid4

import psycopg
import pytest
from sqlalchemy import make_url, select

from app.v2.documents.models import Document
from app.v2.documents.service import DocumentService
from app.v2.documents.storage import PrivateDocumentStorage
from app.v2.operations.backup import (
    BackupError,
    create_backup,
    drop_restore_database,
    restore_backup,
    sha256_file,
    verify_backup,
)
from app.v2.operations.readiness import expected_alembic_head
from app.v2.reports.models import ReportVersion
from tests_v2.test_reports_documents import PDF, change, setup_report
from scripts.ci.postgres_client import run_container_client


def _operational_runner():
    return run_container_client if os.environ.get("SALUS_CI_POSTGRES_CONTAINER") else subprocess.run


def _with_database(database_url: str, name: str) -> str:
    return (
        make_url(database_url)
        .set(drivername="postgresql", database=name)
        .render_as_string(hide_password=False)
    )


def _rewrite_manifest(root: Path, update) -> None:
    path = root / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    update(manifest)
    path.write_text(json.dumps(manifest, sort_keys=True, separators=(",", ":")) + "\n", encoding="utf-8")
    (root / "manifest.sha256").write_text(
        f"{sha256_file(path)}  manifest.json\n", encoding="ascii"
    )


@pytest.fixture
def operational_backup(identity_database, owner_settings, tmp_path):
    fixture, doctor, reports, report = setup_report(identity_database)
    report = change(identity_database, reports, doctor, report, "finalize")
    with identity_database() as db:
        version_id = db.get(ReportVersion, report.current_version_id).public_id
    source_documents = tmp_path / "source-documents"
    storage = PrivateDocumentStorage(source_documents, "test")
    documents = DocumentService(reports.clock, reports.audit, reports, storage)
    with identity_database() as db:
        uploaded = documents.upload(
            db, doctor, target_type="ReportVersion", target_public_id=version_id,
            kind="CLINICAL", category="SYNTHETIC_TEST", data=PDF,
            filename="report.pdf", declared_mime="application/pdf",
        )
    backup = tmp_path / "backup"
    manifest = create_backup(
        database_url=owner_settings.database_dsn(),
        document_root=source_documents,
        destination=backup,
        environment="test",
        build_id="test-build",
        expected_head=expected_alembic_head(),
        runner=_operational_runner(),
    )
    return backup, manifest, UUID(uploaded["public_id"]), owner_settings.database_dsn()


def test_real_backup_and_isolated_restore_preserve_database_and_document_bytes(
    operational_backup, tmp_path
):
    backup, manifest, document_public_id, database_url = operational_backup
    target_database = "salus_restore_" + uuid4().hex[:12]
    target_documents = tmp_path / "restored-documents"
    try:
        restored = restore_backup(
            database_url=database_url,
            backup=backup,
            target_database=target_database,
            target_document_root=target_documents,
            expected_head=expected_alembic_head(),
            acknowledgement="1",
            runner=_operational_runner(),
        )
        assert restored["backup_id"] == manifest["backup_id"]
        with psycopg.connect(_with_database(database_url, target_database)) as connection:
            row = connection.execute(
                "SELECT storage_key, byte_size, sha256 FROM documents WHERE public_id=%s",
                (document_public_id,),
            ).fetchone()
            assert row is not None
            assert connection.execute("SELECT count(*) FROM report_versions").fetchone()[0] >= 1
            assert connection.execute("SELECT count(*) FROM document_links").fetchone()[0] >= 1
            assert connection.execute("SELECT count(*) FROM audit_events").fetchone()[0] >= 1
            assert connection.execute("SELECT count(*) FROM sessions WHERE revoked_at IS NULL").fetchone()[0] == 0
        restored_path = target_documents / row[0]
        assert restored_path.read_bytes() == PDF
        assert restored_path.stat().st_size == row[1]
        assert hashlib.sha256(restored_path.read_bytes()).hexdigest() == row[2]
    finally:
        drop_restore_database(database_url, target_database)


def test_backup_manifest_contains_no_configuration_secrets(operational_backup):
    backup, manifest, _document_public_id, database_url = operational_backup
    content = (backup / "manifest.json").read_text(encoding="utf-8")
    assert manifest["environment"] == "test"
    password = make_url(database_url).password
    assert password and password not in content
    for forbidden in ("DATABASE_URL", "AUDIT_IP_HMAC_KEY", "AUTH_THROTTLE_HMAC_KEY", "session_token"):
        assert forbidden not in content


def test_backup_failures_are_closed_and_preserve_preexisting_destination(
    identity_database, owner_settings, tmp_path
):
    document_root = tmp_path / "empty-documents"
    PrivateDocumentStorage(document_root, "test")
    destination = tmp_path / "partial"
    with pytest.raises(BackupError):
        create_backup(
            database_url=owner_settings.database_dsn(), document_root=document_root,
            destination=destination, environment="test", pg_dump="missing-pg-dump-command",
        )
    assert not destination.exists()
    destination.mkdir()
    sentinel = destination / "sentinel"
    sentinel.write_text("preserve", encoding="utf-8")
    with pytest.raises(BackupError):
        create_backup(
            database_url=owner_settings.database_dsn(), document_root=document_root,
            destination=destination, environment="test",
        )
    assert sentinel.read_text(encoding="utf-8") == "preserve"


@pytest.mark.parametrize(
    "case",
    ["manifest", "missing-document", "corrupt-document", "wrong-version", "wrong-environment"],
)
def test_integrity_failures_are_detected_before_restore(operational_backup, tmp_path, case):
    backup, manifest, _document_public_id, _database_url = operational_backup
    damaged = tmp_path / f"damaged-{case}"
    shutil.copytree(backup, damaged)
    document_relative = next(path for path in manifest["files"] if path.startswith("documents/"))
    if case == "manifest":
        (damaged / "manifest.json").write_text("{}\n", encoding="utf-8")
    elif case == "missing-document":
        (damaged / document_relative).unlink()
    elif case == "corrupt-document":
        (damaged / document_relative).write_bytes(b"corrupt")
    elif case == "wrong-version":
        _rewrite_manifest(damaged, lambda value: value.update({"manifest_version": 999}))
    else:
        _rewrite_manifest(damaged, lambda value: value.update({"environment": "unknown"}))
    with pytest.raises(BackupError):
        verify_backup(damaged, expected_head=expected_alembic_head())


def test_incomplete_restore_cleans_only_owned_target(operational_backup, tmp_path):
    backup, _manifest, _document_public_id, database_url = operational_backup
    damaged = tmp_path / "damaged-dump"
    shutil.copytree(backup, damaged)
    dump = damaged / "database.dump"
    dump.write_bytes(b"not a PostgreSQL archive")
    def update(manifest):
        manifest["files"]["database.dump"] = {
            "size": dump.stat().st_size,
            "sha256": sha256_file(dump),
        }
    _rewrite_manifest(damaged, update)
    target_database = "salus_restore_" + uuid4().hex[:12]
    target_documents = tmp_path / "failed-restore-documents"
    with pytest.raises(BackupError):
        restore_backup(
            database_url=database_url, backup=damaged,
            target_database=target_database, target_document_root=target_documents,
            expected_head=expected_alembic_head(), acknowledgement="1",
            runner=_operational_runner(),
        )
    assert not target_documents.exists()
    with psycopg.connect(_with_database(database_url, "postgres")) as connection:
        assert connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target_database,)).fetchone() is None


def test_restore_refuses_existing_or_unsafe_targets(operational_backup, tmp_path):
    backup, _manifest, _document_public_id, database_url = operational_backup
    existing = tmp_path / "existing"
    existing.mkdir()
    sentinel = existing / "sentinel"
    sentinel.write_text("preserve", encoding="utf-8")
    with pytest.raises(BackupError):
        restore_backup(
            database_url=database_url, backup=backup,
            target_database="salus_restore_safe", target_document_root=existing,
            expected_head=expected_alembic_head(), acknowledgement="1",
        )
    assert sentinel.read_text(encoding="utf-8") == "preserve"
    with pytest.raises(BackupError):
        restore_backup(
            database_url=database_url, backup=backup,
            target_database="salus_test", target_document_root=tmp_path / "unsafe",
            expected_head=expected_alembic_head(), acknowledgement="1",
        )


@pytest.mark.parametrize(
    "script",
    ["backup_v2.py", "verify_backup_v2.py", "restore_v2.py"],
)
def test_operations_cli_entry_points_are_executable_from_repository_root(script):
    repository = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(repository / "scripts" / script), "--help"],
        cwd=repository,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr.decode(errors="replace")


def test_backup_destination_inside_repository_is_rejected_before_creation(
    owner_settings, tmp_path
):
    repository = Path(__file__).resolve().parents[1]
    destination = repository / ".unsafe-operations-test-output"
    assert not destination.exists()
    with pytest.raises(BackupError, match="outside the repository"):
        create_backup(
            database_url=owner_settings.database_dsn(),
            document_root=tmp_path,
            destination=destination,
            environment="test",
            expected_head=expected_alembic_head(),
        )
    assert not destination.exists()
