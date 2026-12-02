"""Synchronous SQLAlchemy V2 foundation, isolated from the V1 database."""

from __future__ import annotations

from collections.abc import Generator
from uuid import UUID

from sqlalchemy import BigInteger, Engine, Identity, Uuid, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

from app.v2.platform.config import AppEnvironment, Settings
from app.v2.platform.safety import require_safe_test_database
from app.v2.shared.ids import new_public_id


class Base(DeclarativeBase):
    """Alembic-owned metadata for V2 only."""


class EntityBase(Base):
    """Abstract internal-PK/public-UUID pattern for future V2 aggregates."""

    __abstract__ = True

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    public_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), default=new_public_id, nullable=False, unique=True
    )


def create_v2_engine(settings: Settings) -> Engine:
    if settings.app_env is AppEnvironment.TEST:
        require_safe_test_database(settings)
    return create_engine(
        settings.database_dsn(),
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
        # Lotto 4 / L3-BL-17: bound values (identifiers, clinical data, credentials) never appear in error text or logs.
        hide_parameters=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def session_scope(factory: sessionmaker[Session]) -> Generator[Session, None, None]:
    session = factory()
    try:
        yield session
    finally:
        session.close()
