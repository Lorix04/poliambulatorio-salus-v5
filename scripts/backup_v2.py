"""CLI for a complete Salus V2 database/document backup."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.operations.backup import BackupError, create_backup
from app.v2.operations.readiness import expected_alembic_head
from app.v2.platform.config import load_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--pg-dump", default="pg_dump")
    args = parser.parse_args()
    try:
        settings = load_settings()
        if settings.document_storage_root is None:
            raise BackupError("DOCUMENT_STORAGE_ROOT is required")
        manifest = create_backup(
            database_url=settings.database_dsn(),
            document_root=settings.document_storage_root,
            destination=args.destination,
            environment=settings.app_env.value,
            pg_dump=args.pg_dump,
            build_id=os.environ.get("SALUS_BUILD_ID", "unknown"),
            expected_head=expected_alembic_head(),
        )
        print(f"backup_id={manifest['backup_id']} files={len(manifest['files'])}")
        return 0
    except BackupError as exc:
        print(f"backup failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
