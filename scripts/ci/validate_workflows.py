"""Fail-closed validation for the repository GitHub Actions policy."""

from __future__ import annotations

import re
from pathlib import Path
import sys

import yaml


ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_ROOT = ROOT / ".github" / "workflows"
EXPECTED = {"v2-fast.yml", "v2-heavy.yml", "v2-release-evidence.yml"}
FULL_SHA = re.compile(r"^[^\s@]+@[0-9a-f]{40}$")


class WorkflowPolicyError(RuntimeError):
    pass


def validate_workflows(root: Path = ROOT) -> list[Path]:
    workflow_root = root / ".github" / "workflows"
    paths = sorted(workflow_root.glob("*.yml"))
    names = {path.name for path in paths}
    if names != EXPECTED:
        raise WorkflowPolicyError(f"workflow inventory differs: {sorted(names)}")

    for path in paths:
        raw = path.read_text(encoding="utf-8")
        if "pull_request_target:" in raw or "secrets." in raw:
            raise WorkflowPolicyError(f"unsafe trigger or secret context in {path.name}")
        try:
            document = yaml.safe_load(raw)
        except yaml.YAMLError as exc:
            raise WorkflowPolicyError(f"invalid YAML in {path.name}") from exc
        if not isinstance(document, dict):
            raise WorkflowPolicyError(f"invalid workflow document {path.name}")
        if document.get("permissions") != {"contents": "read"}:
            raise WorkflowPolicyError(f"permissions are not least-privilege in {path.name}")
        jobs = document.get("jobs")
        if not isinstance(jobs, dict) or not jobs:
            raise WorkflowPolicyError(f"no jobs in {path.name}")
        for job in jobs.values():
            for scope in (document, job, *job.get("steps", [])):
                for key, value in scope.get("env", {}).items():
                    if key in {"AUDIT_IP_HMAC_KEY", "AUTH_THROTTLE_HMAC_KEY"} and (
                        not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", value)
                    ):
                        raise WorkflowPolicyError(f"{key} must be a 64-digit hex string in {path.name}")
            for step in job.get("steps", []):
                action = step.get("uses")
                if action and not action.startswith("./") and not FULL_SHA.fullmatch(action):
                    raise WorkflowPolicyError(
                        f"external action is not pinned to a full SHA in {path.name}: {action}"
                    )
                if action and action.startswith("actions/checkout@"):
                    if step.get("with", {}).get("persist-credentials") is not False:
                        raise WorkflowPolicyError(
                            f"checkout credentials are retained in {path.name}"
                        )
    return paths


def main() -> int:
    try:
        paths = validate_workflows()
    except WorkflowPolicyError as exc:
        print(f"workflow policy failed: {exc}", file=sys.stderr)
        return 1
    print(f"Validated {len(paths)} GitHub Actions workflows with immutable action refs.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
