"""Configuration and destructive-test guard acceptance tests."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import textwrap

import pytest
from pydantic import ValidationError

from app.v2.platform.config import (
    AppEnvironment,
    ConfigurationError,
    Settings,
    load_settings,
)
from app.v2.platform.safety import (
    TestDatabaseSafetyError,
    require_safe_test_database,
    run_guarded_database_action,
)


SAFE_URL = "postgresql+psycopg://owner:test-secret@localhost:5433/salus_test_ci"
AUDIT_HMAC_KEY = "11" * 32
THROTTLE_HMAC_KEY = "22" * 32
# C02 / ADR-042: production_like requires a dedicated MFA key (fail-closed); the no-key fallback outside production_like
# is covered by tests_v2/test_c02_mfa_crypto.py.
MFA_KEY = "33" * 32


def make_settings(**overrides: str | None) -> Settings:
    values: dict[str, str | None] = {
        "APP_ENV": "test",
        "DATABASE_URL": SAFE_URL,
        "ORGANIZATION_TIMEZONE": "Europe/Rome",
        "SALUS_TEST_DATABASE": "1",
        "AUDIT_IP_HMAC_KEY": AUDIT_HMAC_KEY,
        "AUTH_THROTTLE_HMAC_KEY": THROTTLE_HMAC_KEY,
        "MFA_ENCRYPTION_KEY": MFA_KEY,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)


def clear_core_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "APP_ENV",
        "DATABASE_URL",
        "ORGANIZATION_TIMEZONE",
        "SALUS_TEST_DATABASE",
    ):
        monkeypatch.delenv(name, raising=False)


def test_valid_settings_and_exact_environment_enum() -> None:
    assert make_settings().app_env is AppEnvironment.TEST
    for value in ("development", "test", "demo", "production_like"):
        assert make_settings(APP_ENV=value).app_env.value == value


def test_empty_optional_test_database_acknowledgement_is_absent() -> None:
    settings = make_settings(APP_ENV="demo", SALUS_TEST_DATABASE="")
    assert settings.salus_test_database is None


def test_app_env_missing_fails_without_database_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("DATABASE_URL", SAFE_URL)
    with pytest.raises(ConfigurationError):
        load_settings(env_file=None)


def test_app_env_invalid_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", SAFE_URL)
    with pytest.raises(ConfigurationError):
        load_settings(env_file=None)


def test_database_url_missing_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "test")
    with pytest.raises(ConfigurationError):
        load_settings(env_file=None)


def test_sqlite_database_url_fails_without_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///poliambulatorio.db")
    with pytest.raises(ConfigurationError):
        load_settings(env_file=None)


def test_configuration_error_redacts_database_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "sqlite://user:do-not-leak@host/file")
    with pytest.raises(ConfigurationError) as captured:
        load_settings(env_file=None)
    assert "do-not-leak" not in str(captured.value)
    assert "sqlite://" not in str(captured.value)


def test_wrong_postgresql_driver_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+asyncpg://user:hidden@localhost/salus_test"
    )
    with pytest.raises(ConfigurationError):
        load_settings(env_file=None)


def test_timezone_defaults_to_europe_rome() -> None:
    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=SAFE_URL,
        SALUS_TEST_DATABASE="1",
        AUDIT_IP_HMAC_KEY=AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=THROTTLE_HMAC_KEY,
    )
    assert settings.organization_timezone == "Europe/Rome"


def test_non_core_timezone_is_rejected() -> None:
    with pytest.raises(ValidationError):
        make_settings(ORGANIZATION_TIMEZONE="UTC")


@pytest.mark.parametrize("missing", ["AUDIT_IP_HMAC_KEY", "AUTH_THROTTLE_HMAC_KEY"])
def test_identity_hmac_keys_are_required_without_defaults(
    missing: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    values = {
        "APP_ENV": "production_like",
        "DATABASE_URL": "postgresql+psycopg://x:hidden@localhost/salus_production_like",
        "AUDIT_IP_HMAC_KEY": AUDIT_HMAC_KEY,
        "AUTH_THROTTLE_HMAC_KEY": THROTTLE_HMAC_KEY,
    }
    values.pop(missing)
    monkeypatch.delenv(missing, raising=False)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **values)


@pytest.mark.parametrize("invalid", ["", "00", "not-hex", "aa" * 31, "aa" * 33])
def test_identity_hmac_keys_require_exactly_32_decoded_bytes(invalid: str) -> None:
    with pytest.raises(ValidationError):
        make_settings(AUDIT_IP_HMAC_KEY=invalid)


def test_identity_hmac_keys_must_be_distinct_and_remain_secret() -> None:
    with pytest.raises(ValidationError):
        make_settings(AUTH_THROTTLE_HMAC_KEY=AUDIT_HMAC_KEY)
    settings = make_settings()
    representation = repr(settings)
    assert AUDIT_HMAC_KEY not in representation
    assert THROTTLE_HMAC_KEY not in representation
    assert settings.audit_ip_hmac_key_bytes() == bytes.fromhex(AUDIT_HMAC_KEY)
    assert settings.auth_throttle_hmac_key_bytes() == bytes.fromhex(THROTTLE_HMAC_KEY)


def test_process_environment_precedes_local_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "APP_ENV=demo\nDATABASE_URL=postgresql+psycopg://x:x@x/salus_demo\n",
        encoding="utf-8",
    )
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", SAFE_URL)
    loaded = load_settings(dotenv)
    assert loaded.app_env is AppEnvironment.TEST
    assert loaded.sqlalchemy_url().database == "salus_test_ci"


def test_production_like_ignores_dotenv(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("DATABASE_URL=postgresql+psycopg://x:x@x/salus_demo\n")
    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production_like")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://x:x@localhost/salus_production_like",
    )
    monkeypatch.setenv("MFA_ENCRYPTION_KEY", MFA_KEY)
    assert load_settings(dotenv).sqlalchemy_url().database == "salus_production_like"


def test_dotenv_cannot_select_production_like(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "APP_ENV=production_like\n"
        "DATABASE_URL=postgresql+psycopg://x:x@localhost/salus_production_like\n"
    )
    clear_core_environment(monkeypatch)
    with pytest.raises(ConfigurationError):
        load_settings(dotenv)


@pytest.mark.parametrize("ack", [None, "0", "true", "yes", "on"])
def test_guard_rejects_missing_or_non_exact_acknowledgement(ack: str | None) -> None:
    with pytest.raises(TestDatabaseSafetyError):
        require_safe_test_database(make_settings(SALUS_TEST_DATABASE=ack))


@pytest.mark.parametrize("environment", ["development", "demo", "production_like"])
def test_guard_rejects_non_test_environment(environment: str) -> None:
    with pytest.raises(TestDatabaseSafetyError):
        require_safe_test_database(make_settings(APP_ENV=environment))


@pytest.mark.parametrize(
    "database_name",
    [
        "salus_testproduction",
        "salus_test-demo",
        "salus",
        "salus_dev",
        "salus_demo",
        "postgres",
    ],
)
def test_guard_rejects_unsafe_database_names(database_name: str) -> None:
    unsafe_url = f"postgresql+psycopg://owner:x@localhost:5433/{database_name}"
    with pytest.raises(TestDatabaseSafetyError):
        require_safe_test_database(make_settings(DATABASE_URL=unsafe_url))


@pytest.mark.parametrize(
    "database_name", ["salus_test", "salus_test_ci", "salus_test_auth", "salus_test_123"]
)
def test_guard_accepts_only_explicit_test_database_grammar(database_name: str) -> None:
    url = f"postgresql+psycopg://owner:x@localhost:5433/{database_name}"
    require_safe_test_database(make_settings(DATABASE_URL=url))


def test_rejected_guard_does_not_execute_mutative_action() -> None:
    called = False

    def forbidden_action() -> None:
        nonlocal called
        called = True

    with pytest.raises(TestDatabaseSafetyError):
        run_guarded_database_action(
            make_settings(DATABASE_URL="postgresql+psycopg://x:x@x/salus_demo"),
            forbidden_action,
        )
    assert called is False


def test_invalid_startup_does_not_create_an_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.v2.main as main_module

    clear_core_environment(monkeypatch)
    monkeypatch.setenv("APP_ENV", "invalid")
    created = False

    def forbidden_engine(_settings: Settings):
        nonlocal created
        created = True
        raise AssertionError("engine creation must not be reached")

    monkeypatch.setattr(main_module, "create_v2_engine", forbidden_engine)
    with pytest.raises(ConfigurationError):
        main_module.create_app()
    assert created is False


@pytest.mark.parametrize("database_name", ["salus_demo", "salus_testproduction", "salus_dev"])
def test_unsafe_test_startup_does_not_reach_engine_factory(
    monkeypatch: pytest.MonkeyPatch, database_name: str
) -> None:
    import app.v2.main as main_module

    settings = make_settings(
        DATABASE_URL=(
            f"postgresql+psycopg://owner:hidden@127.0.0.1:5433/{database_name}"
        )
    )
    reached = False

    def forbidden_engine(_settings: Settings):
        nonlocal reached
        reached = True
        raise AssertionError("unsafe test target reached engine creation")

    monkeypatch.setattr(main_module, "create_v2_engine", forbidden_engine)
    with pytest.raises(TestDatabaseSafetyError):
        main_module.create_app(settings)
    assert reached is False


@pytest.mark.parametrize("database_name", ["salus_demo", "salus_testproduction", "salus_dev"])
def test_module_import_rejects_unsafe_test_target_before_engine(
    database_name: str,
) -> None:
    environment = os.environ.copy()
    environment.update(
        APP_ENV="test",
        SALUS_TEST_DATABASE="1",
        DATABASE_URL=(
            f"postgresql+psycopg://owner:hidden@127.0.0.1:5433/{database_name}"
        ),
        ORGANIZATION_TIMEZONE="Europe/Rome",
    )
    sentinel = textwrap.dedent(
        """
        import app.v2.platform.database as database_module
        from app.v2.platform.safety import TestDatabaseSafetyError

        reached = False

        def forbidden_engine(_settings):
            global reached
            reached = True
            raise AssertionError("engine factory reached")

        database_module.create_v2_engine = forbidden_engine
        try:
            import app.v2.main
        except TestDatabaseSafetyError:
            raise SystemExit(0 if not reached else 3)
        raise SystemExit(4)
        """
    )
    completed = subprocess.run(
        [sys.executable, "-c", sentinel],
        cwd=Path(__file__).resolve().parents[1],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
