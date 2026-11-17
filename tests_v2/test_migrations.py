"""Alembic and PostgreSQL Platform integration tests."""

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import DBAPIError

from app.v2.operations.readiness import expected_alembic_head
from app.v2.platform.config import Settings
from app.v2.platform.database import create_v2_engine
from app.v2.platform.safety import TestDatabaseSafetyError, require_safe_test_database
from app.v2.privacy.models import PrivacyNoticeVersion


def current_revision(settings: Settings) -> str | None:
    engine = create_v2_engine(settings)
    try:
        with engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()
    finally:
        engine.dispose()


def test_platform_migration_upgrade_downgrade_upgrade(
    owner_settings: Settings, alembic_config: Config
) -> None:
    require_safe_test_database(owner_settings)
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == expected_alembic_head()


def test_authorization_migration_chain_round_trip(
    owner_settings: Settings, alembic_config: Config
) -> None:
    require_safe_test_database(owner_settings)
    command.downgrade(alembic_config, "20260824_0001")
    assert current_revision(owner_settings) == "20260824_0001"
    command.upgrade(alembic_config, "20260827_0002")
    assert current_revision(owner_settings) == "20260827_0002"
    command.upgrade(alembic_config, "20260830_0003")
    assert current_revision(owner_settings) == "20260830_0003"
    command.upgrade(alembic_config, "20260830_0004")
    assert current_revision(owner_settings) == "20260830_0004"
    command.upgrade(alembic_config, "20260830_0005")
    assert current_revision(owner_settings) == "20260830_0005"
    command.upgrade(alembic_config, "20260830_0006")
    assert current_revision(owner_settings) == "20260830_0006"
    command.upgrade(alembic_config, "20260830_0007")
    assert current_revision(owner_settings) == "20260830_0007"
    command.upgrade(alembic_config, "20260913_0008")
    assert current_revision(owner_settings) == "20260913_0008"
    command.upgrade(alembic_config, "20260913_0009")
    assert current_revision(owner_settings) == "20260913_0009"
    command.downgrade(alembic_config, "20260824_0001")
    assert current_revision(owner_settings) == "20260824_0001"
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == expected_alembic_head()


def test_phase12_migration_round_trip(
    owner_settings: Settings, alembic_config: Config
) -> None:
    require_safe_test_database(owner_settings)
    command.downgrade(alembic_config, "20260913_0010")
    assert current_revision(owner_settings) == "20260913_0010"
    command.upgrade(alembic_config, "20260913_0011")
    assert current_revision(owner_settings) == "20260913_0011"
    command.downgrade(alembic_config, "20260913_0010")
    assert current_revision(owner_settings) == "20260913_0010"
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == expected_alembic_head()


def test_phase13_privacy_migration_round_trip(
    owner_settings: Settings, alembic_config: Config
) -> None:
    require_safe_test_database(owner_settings)
    command.downgrade(alembic_config, "20260913_0011")
    assert current_revision(owner_settings) == "20260913_0011"
    command.upgrade(alembic_config, "20260914_0012")
    assert current_revision(owner_settings) == "20260914_0012"
    command.downgrade(alembic_config, "20260913_0011")
    assert current_revision(owner_settings) == "20260913_0011"
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == expected_alembic_head()
    command.downgrade(alembic_config, "base")
    assert current_revision(owner_settings) is None
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == expected_alembic_head()


def test_privacy_partial_unique_index_is_declared_in_orm_metadata() -> None:
    index = next(
        candidate
        for candidate in PrivacyNoticeVersion.__table__.indexes
        if candidate.name == "uq_privacy_notice_one_published"
    )
    assert index.unique is True
    assert [column.name for column in index.columns] == ["organization_id"]
    assert str(index.dialect_options["postgresql"]["where"]) == "status = 'PUBLISHED'"


def test_platform_baseline_has_no_domain_tables(
    owner_settings: Settings, alembic_config: Config
) -> None:
    require_safe_test_database(owner_settings)
    command.downgrade(alembic_config, "20260824_0001")
    engine = create_v2_engine(owner_settings)
    try:
        assert inspect(engine).get_table_names() == ["alembic_version"]
    finally:
        engine.dispose()
        command.upgrade(alembic_config, "head")


def test_btree_gist_is_available_and_installed_by_phase_6(owner_settings: Settings) -> None:
    engine = create_v2_engine(owner_settings)
    try:
        with engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT default_version, installed_version "
                    "FROM pg_available_extensions WHERE name='btree_gist'"
                )
            ).one()
        assert row.default_version
        assert row.installed_version == row.default_version
    finally:
        engine.dispose()


def test_runtime_role_is_not_elevated(runtime_settings: Settings) -> None:
    engine = create_v2_engine(runtime_settings)
    try:
        with engine.connect() as connection:
            role = connection.execute(
                text(
                    "SELECT rolsuper, rolcreatedb, rolcreaterole, "
                    "rolreplication, rolbypassrls "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            ).one()
        assert role == (False, False, False, False, False)
    finally:
        engine.dispose()


def test_runtime_can_only_read_alembic_version(runtime_settings: Settings) -> None:
    engine = create_v2_engine(runtime_settings)
    try:
        with engine.connect() as connection:
            privileges = connection.execute(
                text(
                    "SELECT "
                    "has_table_privilege(current_user, 'public.alembic_version', 'SELECT'), "
                    "has_table_privilege(current_user, 'public.alembic_version', 'INSERT'), "
                    "has_table_privilege(current_user, 'public.alembic_version', 'UPDATE'), "
                    "has_table_privilege(current_user, 'public.alembic_version', 'DELETE'), "
                    "has_table_privilege(current_user, 'public.alembic_version', 'TRUNCATE')"
                )
            ).one()
            assert privileges == (True, False, False, False, False)
            assert connection.execute(text("SELECT version_num FROM alembic_version")).one()
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO alembic_version(version_num) VALUES ('forbidden')",
        "UPDATE alembic_version SET version_num = version_num",
        "DELETE FROM alembic_version WHERE false",
        "TRUNCATE TABLE alembic_version",
    ],
)
def test_runtime_alembic_version_dml_is_denied(
    runtime_settings: Settings, statement: str
) -> None:
    engine = create_v2_engine(runtime_settings)
    try:
        with engine.connect() as connection:
            transaction = connection.begin()
            try:
                with pytest.raises(DBAPIError):
                    connection.exec_driver_sql(statement)
            finally:
                transaction.rollback()
    finally:
        engine.dispose()


def test_alembic_refuses_unsafe_test_target_before_engine(
    monkeypatch, alembic_config: Config
) -> None:
    import app.v2.platform.database as database_module

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql+psycopg://owner:hidden@127.0.0.1:5433/salus_demo",
    )
    monkeypatch.setenv("SALUS_TEST_DATABASE", "1")
    created = False

    def forbidden_engine(_settings: Settings):
        nonlocal created
        created = True
        raise AssertionError("unsafe migration reached engine creation")

    monkeypatch.setattr(database_module, "create_v2_engine", forbidden_engine)
    with pytest.raises(TestDatabaseSafetyError):
        command.current(alembic_config)
    assert created is False
