"""Phase 5 computed availability, civil-time and deterministic-order tests."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import event, inspect, select

from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import InvalidStateError
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.scheduling.models import AvailabilityException, ClosureDay, ScheduleBlock
from app.v2.scheduling.service import SchedulingService
from app.v2.scheduling.time import require_local_instant, valid_local_instants
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture


def service() -> SchedulingService:
    return SchedulingService(
        FrozenClock(NOW),
        AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY),
    )


def compute(factory, fixture, **overrides):
    values = {
        "service_public_id": fixture.service_public_id,
        "location_public_id": fixture.location_public_id,
        "date_from": fixture.local_day,
        "date_to": fixture.local_day,
        "practitioner_public_id": None,
        "timezone_name": "Europe/Rome",
        "limit": 100,
    }
    values.update(overrides)
    with factory() as db:
        return service().compute_slots(db, fixture.principal, **values)


def test_slots_are_computed_not_persisted_and_order_is_stable(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    first = compute(identity_database, fixture)
    second = compute(identity_database, fixture)
    assert first == second
    assert first
    assert first[0].starts_at.astimezone(ZoneInfo("Europe/Rome")).time() == time(8, 15)
    keys = [(row.starts_at, row.practitioner_public_id, row.room_public_id) for row in first]
    assert keys == sorted(keys)
    assert len({row.slot_id for row in first}) == len(first)
    with identity_database() as db:
        assert "slots" not in inspect(db.bind).get_table_names()


def test_first_available_uses_exact_canonical_tie_break(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database() as db:
        row = service().first_available(
            db,
            fixture.principal,
            service_public_id=fixture.service_public_id,
            location_public_id=fixture.location_public_id,
            date_from=fixture.local_day,
            date_to=fixture.local_day,
            practitioner_public_id=None,
            timezone_name="Europe/Rome",
        )
    assert row is not None
    assert row.room_public_id == fixture.room_public_id


def test_search_range_and_booking_horizon_are_bounded(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    with identity_database() as db:
        with pytest.raises(InvalidStateError):
            service().compute_slots(
                db,
                fixture.principal,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                date_from=fixture.local_day,
                date_to=fixture.local_day + timedelta(days=181),
                practitioner_public_id=None,
                timezone_name="Europe/Rome",
            )
        with pytest.raises(InvalidStateError):
            service().compute_slots(
                db,
                fixture.principal,
                service_public_id=fixture.service_public_id,
                location_public_id=fixture.location_public_id,
                date_from=date(2027, 3, 1),
                date_to=date(2027, 3, 1),
                practitioner_public_id=None,
                timezone_name="Europe/Rome",
            )


def test_remove_exception_closure_and_block_filter_computed_slots(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    zone = ZoneInfo("Europe/Rome")
    with identity_database.begin() as db:
        db.add(
            AvailabilityException(
                practitioner_id=fixture.practitioner_id,
                location_id=fixture.location_id,
                healthcare_service_id=fixture.service_id,
                local_date=fixture.local_day,
                local_start=time(8, 0),
                local_end=time(9, 0),
                kind="REMOVE",
                reason="training",
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    rows = compute(identity_database, fixture)
    assert all(row.starts_at.astimezone(zone).time() >= time(9, 15) for row in rows)
    with identity_database.begin() as db:
        db.add(
            ScheduleBlock(
                organization_id=fixture.organization_id,
                practitioner_id=fixture.practitioner_id,
                starts_at=datetime(2026, 8, 31, 9, 0, tzinfo=zone).astimezone(UTC),
                ends_at=datetime(2026, 8, 31, 10, 0, tzinfo=zone).astimezone(UTC),
                reason="meeting",
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    rows = compute(identity_database, fixture)
    assert all(not (time(9, 0) <= row.starts_at.astimezone(zone).time() < time(10, 0)) for row in rows)
    with identity_database.begin() as db:
        db.add(
            ClosureDay(
                organization_id=fixture.organization_id,
                location_id=fixture.location_id,
                closed_date=fixture.local_day,
                reason="closed",
                status="ACTIVE",
                created_at=NOW,
                updated_at=NOW,
            )
        )
    assert compute(identity_database, fixture) == []


def test_europe_rome_gap_fold_and_utc_resolution() -> None:
    assert valid_local_instants(datetime(2026, 3, 29, 2, 30), "Europe/Rome") == ()
    fold = valid_local_instants(datetime(2026, 10, 25, 2, 30), "Europe/Rome")
    assert len(fold) == 2
    assert fold[0].tzinfo is UTC and fold[1].tzinfo is UTC
    assert fold[1] - fold[0] == timedelta(hours=1)
    assert require_local_instant(datetime(2026, 10, 25, 2, 30), "Europe/Rome", "+02:00") == fold[0]
    assert require_local_instant(datetime(2026, 10, 25, 2, 30), "Europe/Rome", "+01:00") == fold[1]


def test_lock_keys_cover_every_local_date_across_midnight_month_and_year() -> None:
    zone = ZoneInfo("Europe/Rome")
    intervals = [
        (datetime(2026, 8, 31, 23, 30, tzinfo=zone), datetime(2026, 9, 1, 0, 30, tzinfo=zone), {"2026-08-31", "2026-09-01"}),
        (datetime(2026, 12, 31, 23, 30, tzinfo=zone), datetime(2027, 1, 1, 0, 30, tzinfo=zone), {"2026-12-31", "2027-01-01"}),
    ]
    for starts_at, ends_at, expected in intervals:
        keys = SchedulingLockManager.interval_keys("room", 1, starts_at, ends_at, zone)
        assert {str(key[2]) for key in keys if key[2] != "global"} == expected


def test_shared_and_exclusive_advisory_locks_keep_stable_numeric_order() -> None:
    class RecordingSession:
        def __init__(self) -> None:
            self.calls: list[tuple[str, int]] = []

        def execute(self, statement, parameters) -> None:
            self.calls.append((str(statement), parameters["key"]))

    keys = {
        ("practitioner", 7, "global"),
        ("organization", 1, "2026-08-31"),
        ("room", 3, "global"),
    }
    manager = SchedulingLockManager()
    exclusive = RecordingSession()
    shared = RecordingSession()

    manager.acquire(exclusive, keys)
    manager.acquire_shared(shared, reversed(tuple(keys)))

    assert [key for _statement, key in exclusive.calls] == sorted(
        key for _statement, key in exclusive.calls
    )
    assert [key for _statement, key in shared.calls] == [
        key for _statement, key in exclusive.calls
    ]
    assert all("pg_advisory_xact_lock(:key)" in statement for statement, _key in exclusive.calls)
    assert all(
        "pg_advisory_xact_lock_shared(:key)" in statement
        for statement, _key in shared.calls
    )


def test_availability_query_count_is_bounded_not_per_slot(identity_database) -> None:
    fixture = build_scheduling_fixture(identity_database)
    statements: list[str] = []
    engine = identity_database.kw["bind"]

    def count(_conn, _cursor, statement, _parameters, _context, _executemany):
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", count)
    try:
        rows = compute(identity_database, fixture)
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert len(rows) > 10
    assert len(statements) <= 12
