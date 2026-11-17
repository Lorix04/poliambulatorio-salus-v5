"""Europe/Rome civil-time expansion helpers with explicit DST semantics."""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def valid_local_instants(local_value: datetime, timezone_name: str) -> tuple[datetime, ...]:
    """Return zero, one or two UTC instants represented by a naive civil time."""

    if local_value.tzinfo is not None:
        raise ValueError("local civil datetime must be naive")
    zone = ZoneInfo(timezone_name)
    candidates: dict[datetime, datetime] = {}
    for fold in (0, 1):
        candidate = local_value.replace(tzinfo=zone, fold=fold)
        utc_value = candidate.astimezone(UTC)
        roundtrip = utc_value.astimezone(zone)
        if roundtrip.replace(tzinfo=None) == local_value and roundtrip.fold == fold:
            candidates[utc_value] = utc_value
    return tuple(sorted(candidates))


def require_local_instant(local_value: datetime, timezone_name: str, offset: str | None = None) -> datetime:
    """Resolve an API civil time, rejecting gaps and undisambiguated folds."""

    candidates = valid_local_instants(local_value, timezone_name)
    if not candidates:
        raise ValueError("nonexistent local time")
    if len(candidates) == 1:
        return candidates[0]
    if offset is None:
        raise ValueError("ambiguous local time requires offset")
    for candidate in candidates:
        rendered = candidate.astimezone(ZoneInfo(timezone_name)).strftime("%z")
        normalized = f"{rendered[:3]}:{rendered[3:]}"
        if normalized == offset:
            return candidate
    raise ValueError("offset does not match organization timezone")
