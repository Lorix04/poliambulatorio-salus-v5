"""Generate deterministic CycloneDX release evidence from the authoritative lock."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import uuid

from packaging.requirements import Requirement


ROOT = Path(__file__).resolve().parents[2]
PIN = re.compile(r"^[A-Za-z0-9_.-]+==")


def locked_components(lock_path: Path) -> list[dict[str, object]]:
    components: list[dict[str, object]] = []
    for line in lock_path.read_text(encoding="utf-8").splitlines():
        candidate = line.strip()
        if not PIN.match(candidate):
            continue
        requirement = Requirement(candidate)
        version = next(iter(requirement.specifier)).version
        component: dict[str, object] = {
            "type": "library",
            "name": requirement.name,
            "version": version,
            "purl": f"pkg:pypi/{requirement.name.lower()}@{version}",
        }
        if requirement.marker:
            component["properties"] = [
                {"name": "salus:environment-marker", "value": str(requirement.marker)}
            ]
        components.append(component)
    return sorted(components, key=lambda item: (str(item["name"]).lower(), str(item["version"])))


def build_sbom(lock_path: Path, commit: str) -> dict[str, object]:
    lock_hash = hashlib.sha256(lock_path.read_bytes()).hexdigest()
    serial = uuid.uuid5(uuid.NAMESPACE_URL, f"salus:{commit}:{lock_hash}")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "serialNumber": f"urn:uuid:{serial}",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "name": "poliambulatorio-salus-v2",
                "version": commit,
            },
            "properties": [
                {"name": "salus:requirements-sha256", "value": lock_hash}
            ],
        },
        "components": locked_components(lock_path),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--lock", type=Path, default=ROOT / "requirements.txt")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = build_sbom(args.lock, args.commit)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"SBOM components: {len(result['components'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
