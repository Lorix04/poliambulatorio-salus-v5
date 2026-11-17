from __future__ import annotations

import pytest

from app.v2.platform.config import Settings
from app.v2.platform.safety import TestDatabaseSafetyError
from scripts.generate_v2_performance_data import (
    PerformanceDataError,
    require_performance_database,
)
from scripts.run_v2_performance import _login, _percentile


def _settings(database: str) -> Settings:
    return Settings(
        APP_ENV="test",
        DATABASE_URL=(
            "postgresql+psycopg://salus_test_app:synthetic@localhost:5433/"
            f"{database}"
        ),
        SALUS_TEST_DATABASE="1",
        AUDIT_IP_HMAC_KEY="11" * 32,
        AUTH_THROTTLE_HMAC_KEY="22" * 32,
    )


@pytest.mark.parametrize(
    "database",
    ["salus_test", "salus_testproduction", "salus_test_perf", "salus_dev"],
)
def test_performance_data_requires_dedicated_guarded_database(database: str) -> None:
    with pytest.raises((PerformanceDataError, TestDatabaseSafetyError)):
        require_performance_database(_settings(database))


def test_performance_data_accepts_dedicated_database() -> None:
    require_performance_database(_settings("salus_test_perf_release_1"))


def test_percentile_uses_nearest_rank() -> None:
    assert _percentile(list(range(1, 21)), 0.95) == 19


@pytest.mark.parametrize(
    ("role", "expected_context"),
    [
        ("patient", "PATIENT"),
        ("reception", "STAFF"),
        ("doctor", "STAFF"),
        ("auditor", "STAFF"),
        ("health_manager", "STAFF"),
        ("sysadmin", "ADMINISTRATION"),
    ],
)
def test_performance_login_uses_canonical_entry_context(role: str, expected_context: str) -> None:
    captured: dict[str, object] = {}

    class Response:
        status_code = 200
        text = ""

        @staticmethod
        def json() -> dict[str, object]:
            return {"data": {"csrf_token": "synthetic-csrf"}}

    class Client:
        @staticmethod
        def post(path: str, **kwargs):
            captured.update(path=path, **kwargs)
            return Response()

    assert _login(Client(), role, "suffix") == "synthetic-csrf"
    assert captured["path"] == "/api/v2/auth/login"
    assert captured["json"]["account_context"] == expected_context
    assert set(captured["json"]) == {"email", "password", "account_context"}
    assert "user_role_public_id" not in captured["json"]
    assert "eligible_roles" not in captured["json"]
    assert captured["path"] != "/api/v2/auth/context"


def test_performance_login_failure_is_clear_and_does_not_echo_credentials() -> None:
    class Response:
        status_code = 401
        text = "Salus demo password 2026! synthetic-csrf"

    class Client:
        @staticmethod
        def post(*args, **kwargs):
            return Response()

    with pytest.raises(RuntimeError, match="patient benchmark login failed with HTTP 401") as raised:
        _login(Client(), "patient", "suffix")
    assert "Salus demo password 2026!" not in str(raised.value)
    assert "synthetic-csrf" not in str(raised.value)
