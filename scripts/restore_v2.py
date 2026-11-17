"""CLI for isolated, verified Salus V2 restore."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.operations.backup import BackupError, restore_backup
from app.v2.operations.readiness import expected_alembic_head
from app.v2.platform.config import load_settings


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--target-database", required=True)
    parser.add_argument("--document-destination", type=Path, required=True)
    parser.add_argument("--pg-restore", default="pg_restore")
    args = parser.parse_args()
    try:
        settings = load_settings()
        manifest = restore_backup(
            database_url=settings.database_dsn(),
            backup=args.backup,
            target_database=args.target_database,
            target_document_root=args.document_destination,
            expected_head=expected_alembic_head(),
            acknowledgement=os.environ.get("SALUS_RESTORE_DATABASE"),
            pg_restore=args.pg_restore,
        )
        print(f"restore verified backup_id={manifest['backup_id']} target={args.target_database}")
        return 0
    except BackupError as exc:
        print(f"restore failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
