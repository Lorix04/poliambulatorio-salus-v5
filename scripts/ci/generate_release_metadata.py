"""Generate non-sensitive, deterministic V2 release metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import platform

from alembic.config import Config
from alembic.script import ScriptDirectory


ROOT = Path(__file__).resolve().parents[2]


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def migration_heads(root: Path) -> list[str]:
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    return sorted(ScriptDirectory.from_config(config).get_heads())


def build_metadata(root: Path, commit: str, sbom_path: Path) -> dict[str, object]:
    return {
        "schema_version": 1,
        "commit": commit,
        "python": platform.python_version(),
        "postgres_image": "postgres:17.11",
        "alembic_heads": migration_heads(root),
        "artifacts": {
            "requirements.txt": sha256(root / "requirements.txt"),
            "docs/v2/openapi-v2.json": sha256(root / "docs" / "v2" / "openapi-v2.json"),
            sbom_path.name: sha256(sbom_path),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", required=True)
    parser.add_argument("--sbom", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build_metadata(ROOT, args.commit, args.sbom)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Release metadata for {args.commit}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
