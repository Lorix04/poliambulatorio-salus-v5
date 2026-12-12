"""Phase 22 CI policy, SBOM and release-evidence tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci.generate_release_metadata import build_metadata
from scripts.ci.generate_sbom import build_sbom, locked_components
from scripts.ci.check_repository_safety import RepositorySafetyError, check_paths
from scripts.ci.validate_workflows import WorkflowPolicyError, validate_workflows


ROOT = Path(__file__).resolve().parents[1]


def test_workflow_inventory_actions_permissions_and_secret_boundary() -> None:
    paths = validate_workflows(ROOT)
    assert {path.name for path in paths} == {
        "v2-fast.yml", "v2-heavy.yml", "v2-release-evidence.yml"
    }
    combined = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    assert "python-version: 3.12.13" in combined
    assert "version: 0.11.32" in combined
    assert "postgres:17.11" in combined
    assert "uv pip sync" in combined
    assert "run_v1_tests_safely.py --allow-missing-protected-db" in combined
    assert "export_v2_openapi.py" in combined
    assert "pip-audit==2.9.0" in combined
    assert "docker build" in combined


def test_workflow_validator_rejects_mutable_action(tmp_path: Path) -> None:
    workflow_root = tmp_path / ".github" / "workflows"
    workflow_root.mkdir(parents=True)
    template = """name: x\non: [push]\npermissions:\n  contents: read\njobs:\n  x:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@main\n"""
    for name in ("v2-fast.yml", "v2-heavy.yml", "v2-release-evidence.yml"):
        (workflow_root / name).write_text(template, encoding="utf-8")
    with pytest.raises(WorkflowPolicyError, match="full SHA"):
        validate_workflows(tmp_path)


def test_repository_safety_rejects_local_data_and_private_keys(tmp_path: Path) -> None:
    (tmp_path / ".env.example").write_text("APP_ENV=development\n", encoding="utf-8")
    check_paths(tmp_path, [".env.example"])
    (tmp_path / "poliambulatorio.db").write_bytes(b"sqlite")
    with pytest.raises(RepositorySafetyError, match="forbidden tracked artifact"):
        check_paths(tmp_path, ["poliambulatorio.db"])
    key = tmp_path / "key.pem"
    key.write_text("-----BEGIN " + "PRIVATE KEY-----\n", encoding="utf-8")
    with pytest.raises(RepositorySafetyError, match="credential marker"):
        check_paths(tmp_path, ["key.pem"])


def test_lock_is_complete_and_sbom_is_deterministic(tmp_path: Path) -> None:
    lock = ROOT / "requirements.txt"
    components = locked_components(lock)
    names = {component["name"].lower() for component in components}
    assert {"fastapi", "starlette", "sqlalchemy", "psycopg", "pydantic-core"} <= names
    first = build_sbom(lock, "a" * 40)
    second = build_sbom(lock, "a" * 40)
    assert first == second
    assert first["bomFormat"] == "CycloneDX"
    assert len(first["components"]) == len(components)
    assert "timestamp" not in json.dumps(first).lower()


def test_release_metadata_is_minimal_and_has_single_alembic_head(tmp_path: Path) -> None:
    sbom = tmp_path / "sbom.cdx.json"
    sbom.write_text("{}\n", encoding="utf-8")
    metadata = build_metadata(ROOT, "b" * 40, sbom)
    assert metadata["postgres_image"] == "postgres:17.11"
    assert metadata["alembic_heads"] == ["20261212_0027"]  # C05.2-final: head moved by 0027 (operation tokens); C05.2: 0026
    encoded = json.dumps(metadata)
    for forbidden in ("password", "DATABASE_URL", "patient", "document bytes"):
        assert forbidden not in encoded


def test_demo_cli_bootstraps_repository_import_path() -> None:
    script = (ROOT / "scripts" / "generate_v2_demo.py").read_text(encoding="utf-8")
    assert "sys.path.insert(0, str(REPOSITORY_ROOT))" in script
