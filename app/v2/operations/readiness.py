"""Readiness probes for capabilities installed in Phase 1."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
import psycopg

from app.v2.platform.config import Settings


PROJECT_ROOT = Path(__file__).resolve().parents[3]
READINESS_TIMEOUT_SECONDS = 3


@dataclass(frozen=True, slots=True)
class ReadinessResult:
    ready: bool
    checks: dict[str, bool]


def expected_alembic_head() -> str:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    head = script.get_current_head()
    if head is None:
        raise RuntimeError("No packaged Alembic head")
    return head


def _connection_parameters(settings: Settings) -> dict[str, object]:
    url = settings.sqlalchemy_url()
    parameters: dict[str, object] = {
        "dbname": url.database,
        "connect_timeout": READINESS_TIMEOUT_SECONDS,
        "options": f"-c statement_timeout={READINESS_TIMEOUT_SECONDS * 1000}",
    }
    for name, value in (
        ("host", url.host),
        ("port", url.port),
        ("user", url.username),
        ("password", url.password),
    ):
        if value is not None:
            parameters[name] = value
    return parameters


def probe_readiness(settings: Settings) -> ReadinessResult:
    checks = {
        "configuration": True,
        "postgresql": False,
        "alembic": False,
        "outbox": False,
    }
    try:
        with psycopg.connect(**_connection_parameters(settings)) as connection:
            checks["postgresql"] = True
            with connection.cursor() as cursor:
                cursor.execute("SELECT version_num FROM alembic_version")
                revisions = [row[0] for row in cursor.fetchall()]
            checks["alembic"] = revisions == [expected_alembic_head()]
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT to_regclass('public.outbox_events') IS NOT NULL "
                    "AND to_regclass('public.notifications') IS NOT NULL"
                )
                checks["outbox"] = bool(cursor.fetchone()[0])
    except Exception:
        # Dependency details belong in redacted operational logs, not the response.
        pass
    return ReadinessResult(ready=all(checks.values()), checks=checks)
