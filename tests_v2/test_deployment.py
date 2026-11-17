"""Static deployment-shape checks that do not need Docker privileges."""

from pathlib import Path
import re

import yaml


ROOT = Path(__file__).resolve().parents[1]


def _compose():
    return yaml.safe_load((ROOT / "compose.v2.yml").read_text(encoding="utf-8"))


def test_application_image_is_shared_and_database_is_private():
    compose = _compose()
    services = compose["services"]
    assert services["web"]["image"] == services["worker"]["image"]
    assert services["web"]["image"] == services["migrate"]["image"]
    assert "ports" not in services["postgres"]
    assert compose["networks"]["backend"]["internal"] is True
    assert services["worker"]["command"][:3] == [
        "python",
        "-m",
        "app.v2.notifications.worker",
    ]


def test_application_containers_are_read_only_non_privileged_and_drop_capabilities():
    services = _compose()["services"]
    for name in ("web", "worker", "migrate", "frontend"):
        service = services[name]
        assert service["read_only"] is True
        assert service.get("privileged") is not True
        assert "no-new-privileges:true" in service["security_opt"]
        assert service["cap_drop"] == ["ALL"]
        assert all("docker.sock" not in str(volume) for volume in service.get("volumes", []))


def test_document_storage_is_persistent_private_and_only_web_can_write_it():
    services = _compose()["services"]
    assert "document-data:/var/lib/salus/documents" in services["web"]["volumes"]
    assert "volumes" not in services["worker"]
    assert "volumes" not in services["frontend"]
    assert "document-data" in _compose()["volumes"]
    assert "/usr/share/nginx/html" not in services["web"]["volumes"][0]


def test_demo_identity_delivery_has_a_private_web_only_volume():
    compose = _compose()
    services = compose["services"]
    assert services["web"]["environment"]["IDENTITY_DELIVERY_PATH"] == "/var/lib/salus/identity-delivery"
    assert "identity-delivery-data:/var/lib/salus/identity-delivery" in services["web"]["volumes"]
    assert "identity-delivery-data" in compose["volumes"]
    for name in ("worker", "migrate", "frontend", "postgres"):
        assert all("identity-delivery" not in str(volume) for volume in services[name].get("volumes", []))


def test_secrets_are_file_mounted_to_only_the_services_that_need_them():
    services = _compose()["services"]
    assert set(services["web"]["secrets"]) == {
        "runtime_database_url",
        "audit_hmac_key",
        "throttle_hmac_key",
    }
    assert services["worker"]["secrets"] == ["runtime_database_url"]
    assert services["migrate"]["secrets"] == ["migration_database_url"]
    assert "secrets" not in services["frontend"]


def test_dockerfile_uses_frozen_python_and_non_root_runtime():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert dockerfile.startswith("FROM python:3.12.13-slim-bookworm")
    assert "USER 10001:10001" in dockerfile
    assert "requirements.txt" in dockerfile
    assert "gcc" not in dockerfile and "build-essential" not in dockerfile


def test_postgres_is_patch_pinned_and_migrations_are_one_shot():
    services = _compose()["services"]
    assert services["postgres"]["image"] == "postgres:17.11"
    assert services["migrate"]["restart"] == "no"
    assert services["migrate"]["command"] == ["alembic", "upgrade", "head"]
    assert services["web"]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"


def test_build_context_excludes_v1_data_and_local_secrets():
    patterns = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    for required in (".env", ".venv", ".venv-v2", "*.db", "poliambulatorio.db.backup-*"):
        assert required in patterns


def test_worker_uses_database_only_settings_and_handles_termination():
    source = (ROOT / "app/v2/notifications/worker.py").read_text(encoding="utf-8")
    assert "load_database_settings" in source
    assert "signal.SIGTERM" in source
    assert "stopping.wait" in source


def test_frontend_serves_es_modules_with_javascript_mime_type():
    nginx = (ROOT / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    assert "application/javascript js mjs;" in nginx


def test_sensitive_frontend_forms_do_not_fall_back_to_query_strings():
    source = (ROOT / "frontend/v2/js/auth-pages.mjs").read_text(encoding="utf-8")
    forms = re.findall(r'h\("form",\s*\{([^}]+)\}', source)
    assert len(forms) == 2
    assert all(re.search(r'method:\s*"post"', attributes) for attributes in forms)
    assert all(re.search(r'novalidate:\s*true', attributes) for attributes in forms)
    assert source.count("event.preventDefault()") >= 2
    assert 'method: "get"' not in source.lower()
    assert "URLSearchParams" not in source


def test_async_submit_handlers_do_not_reuse_ephemeral_current_target():
    source = (ROOT / "frontend/v2/js/app.mjs").read_text(encoding="utf-8")
    assert "event.currentTarget.reset()" not in source
    assert "event.currentTarget.hidden" not in source
