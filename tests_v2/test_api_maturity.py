"""Phase 14 cross-cutting API contract and inventory gates."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from app.v2.main import create_app
from app.v2.shared.clock import FrozenClock
from app.v2.shared.pagination import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE
from tests_v2.identity_support import NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.identity_support import complete_mfa_for_tests


ORIGIN = {"Origin": "http://testserver"}
ANONYMOUS_API_OPERATIONS = {
    ("GET", "/api/v2"),
    ("POST", "/api/v2/auth/login"),
    ("POST", "/api/v2/auth/password-recovery"),
    ("POST", "/api/v2/auth/password-reset"),
    ("POST", "/api/v2/auth/invitations/activate"),
    # C02 / ADR-042 D6: verified alternative login (password + strong factor) and its discoverable passkey challenge.
    ("POST", "/api/v2/auth/login/verified"),
    ("POST", "/api/v2/auth/login/verified/options"),
}


def app(settings):
    return create_app(
        settings.model_copy(update={"trusted_origins": "http://testserver"}),
        clock=FrozenClock(NOW),
        identity_delivery=InMemoryIdentityDelivery(),
    )


def dependency_names(dependant):
    result = set()
    for dependency in dependant.dependencies:
        result.add(getattr(dependency.call, "__name__", ""))
        result.update(dependency_names(dependency))
    return result


def test_api_inventory_has_no_duplicate_or_unprotected_operation(runtime_settings):
    application = app(runtime_settings)
    seen = set()
    for route in application.routes:
        if not route.path.startswith("/api/v2"):
            continue
        for method in route.methods:
            key = (method, route.path)
            assert key not in seen
            seen.add(key)
            dependencies = dependency_names(route.dependant)
            if key in ANONYMOUS_API_OPERATIONS:
                # an anonymous write still needs the pre-authentication guard (JSON content type + trusted Origin)
                assert method != "POST" or "enforce_pre_auth" in dependencies, key
                continue
            # C02 / ADR-042 D4: the pending-MFA-capable dependencies authenticate too, but are allowed ONLY under
            # /api/v2/auth/ (session restore, logout, second-factor endpoints); every other route needs the full ones.
            protecting = {"authenticated_session", "authenticated_mutation"}
            if route.path.startswith("/api/v2/auth/"):
                protecting |= {"mfa_session", "mfa_mutation"}
            else:
                assert not dependencies & {"mfa_session", "mfa_mutation"}, key
            assert dependencies & protecting, key


def test_openapi_snapshot_and_common_error_contract_are_current(runtime_settings):
    schema = app(runtime_settings).openapi()
    expected = json.loads(
        (Path(__file__).parents[1] / "docs" / "v2" / "openapi-v2.json")
        .read_text(encoding="utf-8")
    )
    assert schema == expected
    assert "ErrorEnvelope" in schema["components"]["schemas"]
    for path, operations in schema["paths"].items():
        if not path.startswith("/api/v2"):
            continue
        for operation in operations.values():
            if not isinstance(operation, dict) or "responses" not in operation:
                continue
            error = operation["responses"]["500"]["content"]["application/json"]["schema"]
            assert error["$ref"].endswith("/ErrorEnvelope")


def test_request_id_is_validated_generated_and_returned(runtime_settings):
    application = app(runtime_settings)
    with TestClient(application, raise_server_exceptions=False) as client:
        generated = client.get("/health")
        assert generated.status_code == 200
        assert generated.headers["x-request-id"]
        supplied = client.get("/health", headers={"X-Request-ID": "uat-2026.09:abc_1"})
        assert supplied.headers["x-request-id"] == "uat-2026.09:abc_1"
        rejected = client.get("/health", headers={"X-Request-ID": "bad value"})
        assert rejected.status_code == 400
        assert set(rejected.json()) == {"code", "message", "details"}


def test_framework_and_unexpected_errors_use_only_public_envelope(runtime_settings):
    application = app(runtime_settings)

    @application.get("/api/v2/test-only-exception", include_in_schema=False)
    def explode():
        raise RuntimeError("SELECT secret FROM users password=hidden")

    with TestClient(application, raise_server_exceptions=False) as client:
        missing = client.get("/api/v2/not-a-resource")
        method = client.delete("/api/v2")
        failure = client.get("/api/v2/test-only-exception")
    assert missing.status_code == 404 and missing.json()["code"] == "RESOURCE_NOT_FOUND"
    assert method.status_code == 405 and set(method.json()) == {"code", "message", "details"}
    assert failure.status_code == 500
    assert failure.json() == {
        "code": "INTERNAL_ERROR",
        "message": "The request could not be completed",
        "details": {},
    }


def test_every_paginated_openapi_operation_uses_canonical_bounds(runtime_settings):
    schema = app(runtime_settings).openapi()
    found = 0
    for operations in schema["paths"].values():
        for operation in operations.values():
            if not isinstance(operation, dict):
                continue
            parameters = {item["name"]: item for item in operation.get("parameters", [])}
            if "page_size" not in parameters:
                continue
            value = parameters["page_size"]["schema"]
            assert value["default"] == DEFAULT_PAGE_SIZE
            assert value["maximum"] == MAX_PAGE_SIZE
            found += 1
    assert found >= 10


def test_admin_user_pagination_over_one_hundred_has_no_duplicate_or_gap(
    identity_database, runtime_settings,
):
    create_user(identity_database, email="admin.pagination@example.com", roles=("SYSADMIN",))
    for number in range(105):
        create_user(identity_database, email=f"user.{number:03d}@example.com")
    with TestClient(app(runtime_settings)) as client:
        login = complete_mfa_for_tests(client, client.post(
            "/api/v2/auth/login",
            headers=ORIGIN,
            json={"email": "admin.pagination@example.com", "password": PASSWORD, "account_context": "ADMINISTRATION"},
        ))
        assert login.status_code == 200
        first = client.get("/api/v2/admin/users?page=1&page_size=100").json()
        second = client.get("/api/v2/admin/users?page=2&page_size=100").json()
    ids = [row["public_id"] for row in first["items"] + second["items"]]
    assert first["total"] == second["total"] == 106
    assert len(ids) == len(set(ids)) == 106
    assert first["links"]["next"] and second["links"]["previous"]
    assert first["links"]["previous"] is None and second["links"]["next"] is None


def test_normalized_request_id_reaches_denied_audit(identity_database, runtime_settings):
    grant_portal_link(identity_database, create_user(identity_database, email="request.id.patient@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    with TestClient(app(runtime_settings)) as client:
        assert client.post(
            "/api/v2/auth/login",
            headers=ORIGIN,
            json={"email": "request.id.patient@example.com", "password": PASSWORD, "account_context": "PATIENT"},
        ).status_code == 200
        denied = client.get(
            "/api/v2/admin/users", headers={"X-Request-ID": "contract-request-001"}
        )
        assert denied.status_code == 403
        assert denied.headers["x-request-id"] == "contract-request-001"
    with identity_database() as db:
        event = db.scalar(
            select(AuditEvent).where(
                AuditEvent.event_code == "ACCESS_DENIED",
                AuditEvent.request_id == "contract-request-001",
            )
        )
        assert event is not None
