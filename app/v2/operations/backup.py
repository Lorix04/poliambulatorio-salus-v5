"""Verifiable PostgreSQL + private-document backup and isolated restore tooling."""

from __future__ import annotations

from datetime import UTC, datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Callable, Iterable
from uuid import uuid4

import psycopg
from psycopg import sql
from sqlalchemy import make_url

from app.v2.documents.storage import PrivateDocumentStorage, StoredFile


MANIFEST_VERSION = 1
RESTORE_DATABASE = re.compile(r"salus_restore_[a-z0-9]+(?:_[a-z0-9]+)*")
TABLES = (
    "patients_v2",
    "appointments",
    "encounters",
    "observations",
    "privacy_notice_versions",
    "consent_records",
    "reports",
    "report_versions",
    "documents",
    "document_links",
    "audit_events",
    "outbox_events",
    "notifications",
)
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PUBLIC_PATH_PARTS = frozenset({"frontend", "static", "public", "wwwroot", "htdocs"})


class BackupError(RuntimeError):
    """Operational failure with a deliberately secret-free public message."""


CommandRunner = Callable[..., subprocess.CompletedProcess]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _check_redirects(path: Path) -> None:
    for component in (path, *path.parents):
        if component.exists() and (
            component.is_symlink()
            or getattr(component, "is_junction", lambda: False)()
        ):
            raise BackupError("Redirected operational path is not permitted")


def _validate_new_directory(path: Path) -> Path:
    candidate = path.absolute()
    _check_redirects(candidate)
    resolved_parent = candidate.parent.resolve()
    if candidate.exists():
        raise BackupError("Destination already exists")
    if any(part.lower() in PUBLIC_PATH_PARTS for part in resolved_parent.parts):
        raise BackupError("Operational destination must not be public")
    if resolved_parent.is_relative_to(REPOSITORY_ROOT):
        raise BackupError("Operational destination must be outside the repository")
    return candidate


def _private_new_directory(path: Path) -> Path:
    candidate = _validate_new_directory(path)
    candidate.mkdir(mode=0o700, parents=False, exist_ok=False)
    try:
        _check_redirects(candidate)
        if os.name != "nt" and candidate.stat().st_mode & 0o077:
            raise BackupError("Private directory permissions are required")
        return candidate.resolve()
    except Exception:
        candidate.rmdir()
        raise


def _connection_parts(database_url: str, *, database: str | None = None) -> tuple[list[str], dict[str, str]]:
    url = make_url(database_url)
    if url.drivername != "postgresql+psycopg" or not url.database:
        raise BackupError("PostgreSQL/Psycopg configuration is required")
    args: list[str] = []
    if url.host:
        args += ["--host", url.host]
    if url.port:
        args += ["--port", str(url.port)]
    if url.username:
        args += ["--username", url.username]
    args += ["--dbname", database or url.database]
    environment = dict(os.environ)
    if url.password:
        environment["PGPASSWORD"] = url.password
    return args, environment


def _counts(connection: psycopg.Connection) -> dict[str, int]:
    result: dict[str, int] = {}
    with connection.cursor() as cursor:
        for table in TABLES:
            cursor.execute(sql.SQL("SELECT count(*) FROM {}").format(sql.Identifier(table)))
            result[table] = int(cursor.fetchone()[0])
    return result


def _documents(connection: psycopg.Connection) -> list[dict[str, object]]:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT storage_key, byte_size, sha256, detected_mime, extension, status "
            "FROM documents ORDER BY storage_key"
        )
        return [
            {
                "storage_key": row[0],
                "byte_size": int(row[1]),
                "sha256": row[2],
                "detected_mime": row[3],
                "extension": row[4],
                "status": row[5],
            }
            for row in cursor.fetchall()
        ]


def _write_json_exclusive(path: Path, payload: object) -> None:
    encoded = (json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n").encode()
    with path.open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())


def create_backup(
    *,
    database_url: str,
    document_root: Path,
    destination: Path,
    environment: str,
    pg_dump: str = "pg_dump",
    runner: CommandRunner = subprocess.run,
    build_id: str = "unknown",
    now: datetime | None = None,
    expected_head: str | None = None,
) -> dict[str, object]:
    """Create a complete backup or remove only this invocation's partial directory."""

    created: Path | None = None
    try:
        created = _private_new_directory(destination)
        dump_path = created / "database.dump"
        storage = PrivateDocumentStorage(document_root, environment)
        connection_args, child_environment = _connection_parts(database_url)
        with psycopg.connect(_psycopg_url(database_url)) as connection:
            connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            with connection.cursor() as cursor:
                cursor.execute("SELECT version_num FROM alembic_version")
                revisions = [row[0] for row in cursor.fetchall()]
                cursor.execute("SELECT pg_export_snapshot()")
                snapshot = cursor.fetchone()[0]
            if len(revisions) != 1:
                raise BackupError("Database migration revision is not singular")
            if expected_head is not None and revisions[0] != expected_head:
                raise BackupError("Database schema revision is incompatible")
            counts = _counts(connection)
            documents = _documents(connection)
            try:
                result = runner(
                    [pg_dump, *connection_args, "--format=custom", "--no-owner", "--no-privileges", f"--snapshot={snapshot}", f"--file={dump_path}"],
                    env=child_environment,
                    capture_output=True,
                    check=False,
                )
            except OSError as exc:
                raise BackupError("PostgreSQL dump command failed") from exc
            if result.returncode != 0 or not dump_path.is_file() or dump_path.stat().st_size == 0:
                raise BackupError("PostgreSQL dump command failed")
        files: dict[str, dict[str, object]] = {
            "database.dump": {"size": dump_path.stat().st_size, "sha256": sha256_file(dump_path)}
        }
        for document in documents:
            stored = StoredFile(
                document["storage_key"], document["byte_size"], document["sha256"],
                document["detected_mime"], document["extension"],
            )
            data = storage.read(stored)
            relative = Path("documents") / Path(document["storage_key"])
            target = created / relative
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)
            files[relative.as_posix()] = {"size": len(data), "sha256": document["sha256"]}
        manifest: dict[str, object] = {
            "manifest_version": MANIFEST_VERSION,
            "backup_id": str(uuid4()),
            "created_at": (now or datetime.now(UTC)).astimezone(UTC).isoformat(),
            "build_id": build_id,
            "environment": environment,
            "alembic_revision": revisions[0],
            "database_counts": counts,
            "documents": documents,
            "files": files,
        }
        manifest_path = created / "manifest.json"
        _write_json_exclusive(manifest_path, manifest)
        with (created / "manifest.sha256").open("x", encoding="ascii", newline="\n") as stream:
            stream.write(sha256_file(manifest_path) + "  manifest.json\n")
        return manifest
    except BackupError:
        if created is not None:
            shutil.rmtree(created)
        raise
    except Exception as exc:
        if created is not None:
            shutil.rmtree(created)
        raise BackupError("Backup did not complete") from exc


def verify_backup(backup: Path, *, expected_head: str | None = None) -> dict[str, object]:
    root = backup.resolve()
    _check_redirects(root)
    manifest_path = root / "manifest.json"
    checksum_path = root / "manifest.sha256"
    try:
        checksum = checksum_path.read_text(encoding="ascii").split()[0]
        if not re.fullmatch(r"[0-9a-f]{64}", checksum) or sha256_file(manifest_path) != checksum:
            raise BackupError("Manifest integrity verification failed")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except BackupError:
        raise
    except Exception as exc:
        raise BackupError("Backup manifest is incomplete") from exc
    if manifest.get("manifest_version") != MANIFEST_VERSION:
        raise BackupError("Backup manifest version is incompatible")
    if manifest.get("environment") not in {
        "development", "test", "demo", "production_like"
    }:
        raise BackupError("Backup environment metadata is incompatible")
    if expected_head is not None and manifest.get("alembic_revision") != expected_head:
        raise BackupError("Backup schema revision is incompatible")
    files = manifest.get("files")
    if not isinstance(files, dict) or "database.dump" not in files:
        raise BackupError("Backup manifest is incomplete")
    for relative, expected in files.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise BackupError("Backup file is missing")
        if path.stat().st_size != expected.get("size") or sha256_file(path) != expected.get("sha256"):
            raise BackupError("Backup file integrity verification failed")
    return manifest


def _target_url(database_url: str, target_database: str) -> str:
    return (
        make_url(database_url)
        .set(drivername="postgresql", database=target_database)
        .render_as_string(hide_password=False)
    )


def _psycopg_url(database_url: str) -> str:
    """Translate the canonical SQLAlchemy URL into a libpq-compatible URI."""

    return (
        make_url(database_url)
        .set(drivername="postgresql")
        .render_as_string(hide_password=False)
    )


def _relationship_issue_count(connection: psycopg.Connection) -> int:
    statement = """
SELECT
 (SELECT count(*) FROM document_links dl LEFT JOIN documents d ON d.id=dl.document_id WHERE d.id IS NULL)
+(SELECT count(*) FROM document_links dl LEFT JOIN patients_v2 p ON p.id=dl.patient_id
  LEFT JOIN encounters e ON e.id=dl.encounter_id LEFT JOIN report_versions rv ON rv.id=dl.report_version_id
  WHERE (dl.patient_id IS NOT NULL AND p.id IS NULL) OR (dl.encounter_id IS NOT NULL AND e.id IS NULL)
     OR (dl.report_version_id IS NOT NULL AND rv.id IS NULL))
+(SELECT count(*) FROM reports r LEFT JOIN report_versions rv ON rv.id=r.current_version_id AND rv.report_id=r.id
  WHERE r.current_version_id IS NOT NULL AND rv.id IS NULL)
"""
    return int(connection.execute(statement).fetchone()[0])


def drop_restore_database(database_url: str, target_database: str) -> None:
    if not RESTORE_DATABASE.fullmatch(target_database):
        raise BackupError("Unsafe restore database name")
    maintenance = _target_url(database_url, "postgres")
    with psycopg.connect(maintenance, autocommit=True) as connection:
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(target_database))
        )


def restore_backup(
    *,
    database_url: str,
    backup: Path,
    target_database: str,
    target_document_root: Path,
    expected_head: str,
    acknowledgement: str | None,
    pg_restore: str = "pg_restore",
    runner: CommandRunner = subprocess.run,
) -> dict[str, object]:
    """Restore only into a new salus_restore_* database and new private byte root."""

    if acknowledgement != "1" or not RESTORE_DATABASE.fullmatch(target_database):
        raise BackupError("Restore safety acknowledgement or target is invalid")
    _validate_new_directory(target_document_root)
    manifest = verify_backup(backup, expected_head=expected_head)
    maintenance = _target_url(database_url, "postgres")
    target_url = _target_url(database_url, target_database)
    database_created = False
    storage_created = False
    try:
        with psycopg.connect(maintenance, autocommit=True) as connection:
            if connection.execute("SELECT 1 FROM pg_database WHERE datname=%s", (target_database,)).fetchone():
                raise BackupError("Restore database already exists")
            connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(target_database)))
            database_created = True
        connection_args, child_environment = _connection_parts(database_url, database=target_database)
        try:
            result = runner(
                [pg_restore, *connection_args, "--exit-on-error", "--no-owner", "--no-privileges", str(backup.resolve() / "database.dump")],
                env=child_environment,
                capture_output=True,
                check=False,
            )
        except OSError as exc:
            raise BackupError("PostgreSQL restore command failed") from exc
        if result.returncode != 0:
            raise BackupError("PostgreSQL restore command failed")
        target_document_root = _private_new_directory(target_document_root)
        storage_created = True
        storage = PrivateDocumentStorage(target_document_root, manifest["environment"])
        for document in manifest["documents"]:
            relative = Path("documents") / Path(document["storage_key"])
            source = (backup.resolve() / relative).resolve()
            destination = storage.path(document["storage_key"])
            destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with source.open("rb") as input_stream, destination.open("xb") as output_stream:
                shutil.copyfileobj(input_stream, output_stream)
        with psycopg.connect(target_url) as connection:
            revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
            if revision != expected_head or revision != manifest["alembic_revision"]:
                raise BackupError("Restored schema revision is incompatible")
            if _counts(connection) != manifest["database_counts"]:
                raise BackupError("Restored database counts differ from the manifest")
            restored_documents = _documents(connection)
            if restored_documents != manifest["documents"]:
                raise BackupError("Restored document metadata differs from the manifest")
            if _relationship_issue_count(connection) != 0:
                raise BackupError("Restored database relationships are incomplete")
            for document in restored_documents:
                storage.read(
                    StoredFile(
                        document["storage_key"], document["byte_size"], document["sha256"],
                        document["detected_mime"], document["extension"],
                    )
                )
            # A restored environment never reactivates authentication material.
            connection.execute("UPDATE sessions SET revoked_at=COALESCE(revoked_at, now())")
            connection.execute("UPDATE invitations SET status='REVOKED', revoked_at=COALESCE(revoked_at, now()) WHERE status='ISSUED'")
            connection.execute("UPDATE password_reset_tokens SET status='REVOKED', revoked_at=COALESCE(revoked_at, now()) WHERE status='ISSUED'")
            connection.commit()
        return manifest
    except BackupError:
        if storage_created:
            shutil.rmtree(target_document_root)
        if database_created:
            drop_restore_database(database_url, target_database)
        raise
    except Exception as exc:
        if storage_created:
            shutil.rmtree(target_document_root)
        if database_created:
            drop_restore_database(database_url, target_database)
        raise BackupError("Restore did not complete") from exc
