"""Import a verified external V1 SQLite copy into an isolated V2 test target."""

from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.migration.v1_import import (
    MigrationError, migrate_v1_copy, render_reconciliation_markdown,
    require_migration_target,
)
from app.v2.platform.config import load_settings
from app.v2.platform.database import create_session_factory, create_v2_engine


def _outside_repository(path: Path) -> Path:
    resolved = path.resolve(strict=True)
    repository = REPOSITORY_ROOT
    if resolved == repository or repository in resolved.parents:
        raise MigrationError("Source must be a verified copy outside the repository")
    return resolved


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source-copy", type=Path, required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--mapping", type=Path, required=True)
    parser.add_argument("--reference-time", required=True, help="timezone-aware ISO-8601")
    parser.add_argument("--report-json", type=Path, required=True)
    parser.add_argument("--report-markdown", type=Path, required=True)
    args = parser.parse_args()

    settings = load_settings()
    require_migration_target(settings)
    source = _outside_repository(args.source_copy)
    engine = create_v2_engine(settings)
    try:
        result = migrate_v1_copy(
            settings, create_session_factory(engine), source_copy=source,
            expected_source_sha256=args.source_sha256, mapping_path=args.mapping,
            reference_time=datetime.fromisoformat(args.reference_time),
        )
        args.report_json.write_text(
            json.dumps({"batch_public_id": str(result.batch_public_id), **result.reconciliation},
                       indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        args.report_markdown.write_text(render_reconciliation_markdown(result), encoding="utf-8")
        print(json.dumps({"batch_public_id": str(result.batch_public_id), "created": result.created}))
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
