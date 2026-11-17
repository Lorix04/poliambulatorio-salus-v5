"""Clock, timezone and public-ID foundation tests."""

from datetime import datetime, timezone
from uuid import UUID
from zoneinfo import ZoneInfo

import pytest

from app.v2.platform.database import Base, EntityBase
from app.v2.shared.clock import FrozenClock, SystemClock
from app.v2.shared.ids import new_public_id


def test_system_clock_returns_aware_utc() -> None:
    instant = SystemClock().now()
    assert instant.tzinfo is timezone.utc
    assert instant.utcoffset().total_seconds() == 0


def test_frozen_clock_is_deterministic() -> None:
    instant = datetime(2026, 8, 24, 12, 30, tzinfo=timezone.utc)
    clock = FrozenClock(instant)
    assert clock.now() is instant
    assert clock.now() == clock.now()


def test_frozen_clock_rejects_naive_datetime() -> None:
    with pytest.raises(ValueError):
        FrozenClock(datetime(2026, 8, 24, 12, 30))


def test_europe_rome_timezone_is_available() -> None:
    assert ZoneInfo("Europe/Rome").key == "Europe/Rome"


def test_public_id_helper_generates_uuid_v4() -> None:
    identifiers = {new_public_id() for _ in range(20)}
    assert len(identifiers) == 20
    assert all(isinstance(identifier, UUID) and identifier.version == 4 for identifier in identifiers)


def test_entity_base_is_abstract_and_adds_no_platform_table() -> None:
    assert EntityBase.__abstract__ is True
    assert "entity_base" not in Base.metadata.tables
    assert "id" in EntityBase.__dict__
    assert "public_id" in EntityBase.__dict__
