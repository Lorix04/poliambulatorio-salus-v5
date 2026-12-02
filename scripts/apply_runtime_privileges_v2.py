"""CLI: re-apply the canonical runtime-role privileges (Lotto 4, DB-01/DB-02) to a restored Salus V2 database.

Backup and restore use --no-privileges, so a restored database carries no grants for the runtime role (the application
fails closed). Run this as the schema owner after a verified restore, before pointing the runtime role at the clone:

    SALUS_APPLY_RUNTIME_PRIVILEGES=1 python scripts/apply_runtime_privileges_v2.py --target-database salus_restore_x \
        --runtime-role salus_app

It revokes everything first (undoing any blanket GRANT), then grants exactly RUNTIME_TABLE_PRIVILEGES.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT))

from sqlalchemy import create_engine  # noqa: E402

from app.v2.platform.config import load_settings  # noqa: E402
from app.v2.platform.privileges import apply_runtime_privileges  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target-database", required=True)
    parser.add_argument("--runtime-role", required=True)
    args = parser.parse_args()
    if os.environ.get("SALUS_APPLY_RUNTIME_PRIVILEGES") != "1":
        print("refused: set SALUS_APPLY_RUNTIME_PRIVILEGES=1 to confirm the target database")
        return 2
    settings = load_settings()
    url = settings.sqlalchemy_url().set(database=args.target_database)
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            apply_runtime_privileges(connection, args.runtime_role)
    except ValueError as exc:
        print(f"refused: {exc}")
        return 1
    finally:
        engine.dispose()
    print(f"runtime privileges applied target={args.target_database} role={args.runtime_role}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
