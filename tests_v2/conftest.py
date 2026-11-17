"""Safe PostgreSQL fixtures for the V2 platform suite."""

from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.config import Config

from app.v2.platform.config import Settings, load_settings
from app.v2.platform.safety import require_safe_test_database


TEST_AUDIT_HMAC_KEY = "11" * 32
TEST_THROTTLE_HMAC_KEY = "22" * 32
os.environ.setdefault("AUDIT_IP_HMAC_KEY", TEST_AUDIT_HMAC_KEY)
os.environ.setdefault("AUTH_THROTTLE_HMAC_KEY", TEST_THROTTLE_HMAC_KEY)


@pytest.fixture(scope="session")
def owner_settings() -> Settings:
    settings = load_settings(env_file=None)
    require_safe_test_database(settings)
    return settings


@pytest.fixture(scope="session")
def runtime_settings(tmp_path_factory) -> Settings:
    runtime_url = os.environ.get("SALUS_TEST_RUNTIME_DATABASE_URL")
    if not runtime_url:
        pytest.fail("SALUS_TEST_RUNTIME_DATABASE_URL is required for V2 integration tests")
    settings = Settings(
        _env_file=None,
        APP_ENV="test",
        DATABASE_URL=runtime_url,
        ORGANIZATION_TIMEZONE="Europe/Rome",
        SALUS_TEST_DATABASE="1",
        AUDIT_IP_HMAC_KEY=TEST_AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=TEST_THROTTLE_HMAC_KEY,
        DOCUMENT_STORAGE_ROOT=tmp_path_factory.mktemp("salus-documents"),
    )
    require_safe_test_database(settings)
    return settings


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config("alembic.ini")


@pytest.fixture(scope="session", autouse=True)
def migrated_database(owner_settings: Settings, alembic_config: Config):
    require_safe_test_database(owner_settings)
    command.upgrade(alembic_config, "head")
    yield
    command.upgrade(alembic_config, "head")


@pytest.fixture
def identity_database(owner_settings: Settings):
    from app.v2.platform.database import create_session_factory, create_v2_engine
    from tests_v2.identity_support import clear_identity_data

    engine = create_v2_engine(owner_settings)
    factory = create_session_factory(engine)
    clear_identity_data(factory)
    yield factory
    clear_identity_data(factory)
    engine.dispose()
