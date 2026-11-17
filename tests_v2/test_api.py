"""V2 API foundation, liveness and incremental-readiness tests."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.main import create_app
from app.v2.operations.readiness import probe_readiness
from app.v2.platform.config import Settings
from app.v2.platform.database import create_v2_engine
from app.v2.platform.safety import require_safe_test_database


AUDIT_HMAC_KEY = "11" * 32
THROTTLE_HMAC_KEY = "22" * 32


def test_health_is_independent_from_database() -> None:
    unreachable = Settings(
        _env_file=None,
        APP_ENV="development",
        DATABASE_URL="postgresql+psycopg://nobody:hidden@127.0.0.1:59999/salus_dev",
        AUDIT_IP_HMAC_KEY=AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=THROTTLE_HMAC_KEY,
    )
    with TestClient(
        create_app(unreachable, identity_delivery=InMemoryIdentityDelivery())
    ) as client:
        health = client.get("/health")
        readiness = client.get("/ready")
    assert health.status_code == 200
    assert health.json() == {"status": "ALIVE"}
    assert readiness.status_code == 503
    assert readiness.json()["code"] == "NOT_READY"
    assert "hidden" not in readiness.text


def test_api_v2_technical_root(runtime_settings: Settings) -> None:
    with TestClient(create_app(runtime_settings)) as client:
        response = client.get("/api/v2")
    assert response.status_code == 200
    assert response.json()["data"]["version"] == "v2"


def test_ready_requires_expected_alembic_head(
    owner_settings: Settings,
    runtime_settings: Settings,
    alembic_config: Config,
) -> None:
    require_safe_test_database(owner_settings)
    command.upgrade(alembic_config, "head")
    with TestClient(create_app(runtime_settings)) as client:
        ready = client.get("/ready")
    assert ready.status_code == 200
    assert ready.json() == {
        "status": "READY",
        "checks": {"configuration": True, "postgresql": True, "alembic": True, "outbox": True, "document_storage": True},
    }

    command.downgrade(alembic_config, "base")
    try:
        with TestClient(create_app(runtime_settings)) as client:
            not_ready = client.get("/ready")
        assert not_ready.status_code == 503
        assert not_ready.json()["details"]["checks"]["alembic"] is False
    finally:
        command.upgrade(alembic_config, "head")


def test_ready_rejects_wrong_alembic_revision_and_recovers(
    owner_settings: Settings, runtime_settings: Settings
) -> None:
    engine = create_v2_engine(owner_settings)
    try:
        with engine.begin() as connection:
            expected = connection.execute(
                text("SELECT version_num FROM alembic_version")
            ).scalar_one()
            connection.execute(
                text("UPDATE alembic_version SET version_num = 'unexpected_revision'")
            )
        try:
            with TestClient(create_app(runtime_settings)) as client:
                assert client.get("/ready").status_code == 503
        finally:
            with engine.begin() as connection:
                connection.execute(
                    text("UPDATE alembic_version SET version_num = :expected"),
                    {"expected": expected},
                )
        with TestClient(create_app(runtime_settings)) as client:
            assert client.get("/ready").status_code == 200
    finally:
        engine.dispose()


def test_stalled_readiness_statement_is_bounded_and_recovers(
    owner_settings: Settings, runtime_settings: Settings
) -> None:
    owner_engine = create_v2_engine(owner_settings)
    blocker = owner_engine.connect()
    transaction = blocker.begin()
    try:
        blocker.execute(text("LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE"))
        with TestClient(create_app(runtime_settings)) as client:
            started = monotonic()
            response = client.get("/ready")
            elapsed = monotonic() - started
        assert response.status_code == 503
        assert 2.0 <= elapsed < 5.0
    finally:
        transaction.rollback()
        blocker.close()
        owner_engine.dispose()

    with TestClient(create_app(runtime_settings)) as client:
        assert client.get("/ready").status_code == 200


def test_repeated_unreachable_readiness_is_bounded_without_pool_leak() -> None:
    unreachable = Settings(
        _env_file=None,
        APP_ENV="development",
        DATABASE_URL="postgresql+psycopg://nobody:hidden@127.0.0.1:59999/salus_dev",
        AUDIT_IP_HMAC_KEY=AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=THROTTLE_HMAC_KEY,
    )
    application = create_app(
        unreachable, identity_delivery=InMemoryIdentityDelivery()
    )
    with TestClient(application) as client:
        for _ in range(3):
            started = monotonic()
            assert client.get("/ready").status_code == 503
            assert monotonic() - started < 5.0
            assert client.get("/health").status_code == 200
    assert application.state.engine.pool.checkedout() == 0


def test_small_concurrent_unreachable_probe_group_is_bounded() -> None:
    unreachable = Settings(
        _env_file=None,
        APP_ENV="development",
        DATABASE_URL="postgresql+psycopg://nobody:hidden@127.0.0.1:59999/salus_dev",
        AUDIT_IP_HMAC_KEY=AUDIT_HMAC_KEY,
        AUTH_THROTTLE_HMAC_KEY=THROTTLE_HMAC_KEY,
    )

    def run_probe() -> tuple[bool, float]:
        started = monotonic()
        result = probe_readiness(unreachable)
        return result.ready, monotonic() - started

    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(lambda _index: run_probe(), range(3)))
    assert all(ready is False and elapsed < 5.0 for ready, elapsed in results)
