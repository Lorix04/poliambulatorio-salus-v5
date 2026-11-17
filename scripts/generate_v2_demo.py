"""Generate the explicitly guarded synthetic V2 demo dataset."""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.demo.generator import generate_demo_dataset, require_demo_database
from app.v2.platform.config import load_settings
from app.v2.platform.database import create_session_factory, create_v2_engine


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--reference-time", required=True, help="timezone-aware ISO-8601")
    parser.add_argument("--storage-root", type=Path)
    args = parser.parse_args()
    settings = load_settings()
    require_demo_database(settings)
    root = args.storage_root or settings.document_storage_root
    if root is None:
        parser.error("document storage root is required")
    engine = create_v2_engine(settings)
    try:
        result = generate_demo_dataset(
            settings, create_session_factory(engine), seed=args.seed,
            reference_time=datetime.fromisoformat(args.reference_time), storage_root=root,
        )
        print({"seed": result.seed, "created": result.created, "counts": result.counts})
        return 0
    finally:
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
