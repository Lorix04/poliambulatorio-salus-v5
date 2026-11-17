"""Deterministic PostgreSQL transaction advisory locks for scheduling writers."""

from __future__ import annotations

from datetime import timedelta
from hashlib import sha256
from typing import Iterable

from sqlalchemy import text
from sqlalchemy.orm import Session


def _lock_id(parts: tuple[object, ...]) -> int:
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    unsigned = int.from_bytes(sha256(payload).digest()[:8], "big")
    return unsigned - (1 << 64) if unsigned >= (1 << 63) else unsigned


class SchedulingLockManager:
    """Acquire every key in stable numeric order to minimize deadlocks."""

    def acquire(self, db: Session, keys: Iterable[tuple[object, ...]]) -> None:
        self._acquire(db, keys, shared=False)

    def acquire_shared(self, db: Session, keys: Iterable[tuple[object, ...]]) -> None:
        """Coordinate readers with writers without serializing peer readers."""

        self._acquire(db, keys, shared=True)

    @staticmethod
    def _acquire(
        db: Session,
        keys: Iterable[tuple[object, ...]],
        *,
        shared: bool,
    ) -> None:
        function = "pg_advisory_xact_lock_shared" if shared else "pg_advisory_xact_lock"
        for key in sorted({_lock_id(tuple(parts)) for parts in keys}):
            db.execute(text(f"SELECT {function}(:key)"), {"key": key})

    @staticmethod
    def interval_keys(resource_type: str, resource_id: int, starts_at, ends_at, timezone) -> set[tuple[object, ...]]:
        first = starts_at.astimezone(timezone).date()
        last = (ends_at - timedelta(microseconds=1)).astimezone(timezone).date()
        keys = {(resource_type, resource_id, "global")}
        current = first
        while current <= last:
            keys.add((resource_type, resource_id, current.isoformat()))
            current += timedelta(days=1)
        return keys
