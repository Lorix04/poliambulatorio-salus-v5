"""Alembic environment for the V2-only SQLAlchemy metadata."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from app.v2.platform.config import AppEnvironment, load_database_settings
from app.v2.platform.database import Base, create_v2_engine
from app.v2.platform.privileges import enforce_alembic_version_read_only
from app.v2.platform.safety import require_safe_test_database
import app.v2.identity.models  # noqa: F401 - registers Phase 2 metadata
import app.v2.organization.models  # noqa: F401 - registers Phase 4 metadata
import app.v2.scheduling.models  # noqa: F401 - registers Phase 5 metadata
import app.v2.appointments.models  # noqa: F401 - registers Phase 6 metadata
import app.v2.patients.models  # noqa: F401 - registers Phase 8 metadata
import app.v2.clinical.models  # noqa: F401 - registers Phase 9/10 metadata
import app.v2.reports.models  # noqa: F401 - Phase 11
import app.v2.documents.models  # noqa: F401 - Phase 11
import app.v2.notifications.models  # noqa: F401 - Phase 12
import app.v2.privacy.models  # noqa: F401 - Phase 13
import app.v2.migration.models  # noqa: F401 - Phase 21

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _validated_settings():
    settings = load_database_settings()
    if settings.app_env is AppEnvironment.TEST:
        require_safe_test_database(settings)
    return settings


def run_migrations_offline() -> None:
    settings = _validated_settings()
    context.configure(
        url=settings.database_dsn(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_v2_engine(_validated_settings())
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )
            with context.begin_transaction():
                context.run_migrations()
                enforce_alembic_version_read_only(connection)
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
