"""Destructive-test guard for V2 PostgreSQL operations."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import TypeVar

from app.v2.platform.config import AppEnvironment, Settings


class TestDatabaseSafetyError(RuntimeError):
    """Raised before a mutative test can target an unsafe database."""

    __test__ = False


SAFE_TEST_DATABASE = re.compile(r"^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$")
T = TypeVar("T")


def require_safe_test_database(settings: Settings) -> None:
    """Require every independent safety signal before test DB mutation."""

    url = settings.sqlalchemy_url()
    database_name = url.database or ""
    conditions = (
        settings.app_env is AppEnvironment.TEST,
        settings.salus_test_database == "1",
        url.drivername == "postgresql+psycopg",
        SAFE_TEST_DATABASE.fullmatch(database_name) is not None,
    )
    if not all(conditions):
        raise TestDatabaseSafetyError(
            "Refusing mutative V2 database operation: test database guard failed"
        )


def run_guarded_database_action(settings: Settings, action: Callable[[], T]) -> T:
    """Execute an action only after the full guard has succeeded."""

    require_safe_test_database(settings)
    return action()
