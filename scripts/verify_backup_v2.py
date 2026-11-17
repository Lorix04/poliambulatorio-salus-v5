"""CLI for offline integrity and compatibility verification of a Salus V2 backup."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.operations.backup import BackupError, verify_backup
from app.v2.operations.readiness import expected_alembic_head


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--backup", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = verify_backup(args.backup, expected_head=expected_alembic_head())
        print(f"backup verified backup_id={manifest['backup_id']} files={len(manifest['files'])}")
        return 0
    except BackupError as exc:
        print(f"backup verification failed: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
