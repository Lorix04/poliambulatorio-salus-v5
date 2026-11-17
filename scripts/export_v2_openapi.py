"""Write the deterministic Salus V2 OpenAPI contract used by CI review."""

from __future__ import annotations

import json
from pathlib import Path
import sys

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
OUTPUT = REPOSITORY_ROOT / "docs" / "v2" / "openapi-v2.json"
sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.main import app  # noqa: E402


def main() -> int:
    OUTPUT.write_text(
        json.dumps(app.openapi(), ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {OUTPUT.relative_to(REPOSITORY_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
