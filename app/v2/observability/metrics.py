"""Bounded-cardinality Prometheus text metrics without an external backend."""

from __future__ import annotations

import threading
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter

from sqlalchemy import func, select

from app.v2.notifications.models import OutboxEvent, PRODUCT_EVENT_TYPES


HTTP_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
WORKER_BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
WORKER_RESULTS = frozenset({"claimed", "success", "retry", "dead_letter", "skipped"})
OUTBOX_STATUSES = ("PENDING", "PROCESSING", "PROCESSED", "DEAD_LETTER")
UUID_PATH = re.compile(
    r"/[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5][0-9a-fA-F]{3}-"
    r"[89abAB][0-9a-fA-F]{3}-[0-9a-fA-F]{12}(?:/|$)"
)


def _label(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


@dataclass(frozen=True, slots=True)
class OutboxSnapshot:
    counts: dict[str, int]
    retry_pending: int
    oldest_pending_age_seconds: float


class MetricsRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_count: Counter[tuple[str, str, str]] = Counter()
        self._http_errors: Counter[tuple[str, str]] = Counter()
        self._http_duration_count: Counter[tuple[str, str]] = Counter()
        self._http_duration_sum: Counter[tuple[str, str]] = Counter()
        self._http_duration_buckets: Counter[tuple[str, str, float]] = Counter()
        self._worker_count: Counter[tuple[str, str]] = Counter()
        self._worker_duration_count: Counter[tuple[str, str]] = Counter()
        self._worker_duration_sum: Counter[tuple[str, str]] = Counter()
        self._worker_duration_buckets: Counter[tuple[str, str, float]] = Counter()
        self._worker_poll_failures = 0

    def observe_http(self, *, method: str, route: str, status: int, duration: float) -> None:
        method = method if method in {"GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"} else "OTHER"
        route = (
            route
            if route.startswith("/") and len(route) <= 160
            and "?" not in route and "#" not in route and "@" not in route
            and UUID_PATH.search(route) is None
            else "unmatched"
        )
        status_text = str(status if 100 <= status <= 599 else 500)
        duration = max(0.0, duration)
        with self._lock:
            self._http_count[(method, route, status_text)] += 1
            self._http_duration_count[(method, route)] += 1
            self._http_duration_sum[(method, route)] += duration
            if status >= 400:
                self._http_errors[(method, route)] += 1
            for bucket in HTTP_BUCKETS:
                if duration <= bucket:
                    self._http_duration_buckets[(method, route, bucket)] += 1

    def observe_worker(self, *, event_type: str, result: str, duration: float | None = None) -> None:
        if event_type not in PRODUCT_EVENT_TYPES or result not in WORKER_RESULTS:
            raise ValueError("Unsupported worker metric label")
        with self._lock:
            self._worker_count[(event_type, result)] += 1
            if duration is not None:
                duration = max(0.0, duration)
                self._worker_duration_count[(event_type, result)] += 1
                self._worker_duration_sum[(event_type, result)] += duration
                for bucket in WORKER_BUCKETS:
                    if duration <= bucket:
                        self._worker_duration_buckets[(event_type, result, bucket)] += 1

    def observe_worker_poll_failure(self) -> None:
        with self._lock:
            self._worker_poll_failures += 1

    def render(self, *, outbox: OutboxSnapshot | None = None, pool: object | None = None) -> str:
        with self._lock:
            http_count = self._http_count.copy()
            http_errors = self._http_errors.copy()
            http_duration_count = self._http_duration_count.copy()
            http_duration_sum = self._http_duration_sum.copy()
            http_duration_buckets = self._http_duration_buckets.copy()
            worker_count = self._worker_count.copy()
            worker_duration_count = self._worker_duration_count.copy()
            worker_duration_sum = self._worker_duration_sum.copy()
            worker_duration_buckets = self._worker_duration_buckets.copy()
            worker_poll_failures = self._worker_poll_failures
        lines = [
            "# HELP salus_http_requests_total HTTP requests by bounded route template.",
            "# TYPE salus_http_requests_total counter",
        ]
        for (method, route, status), value in sorted(http_count.items()):
            lines.append(f'salus_http_requests_total{{method="{method}",route="{_label(route)}",status="{status}"}} {value}')
        lines.extend(["# HELP salus_http_errors_total HTTP responses with status >= 400.", "# TYPE salus_http_errors_total counter"])
        for (method, route), value in sorted(http_errors.items()):
            lines.append(f'salus_http_errors_total{{method="{method}",route="{_label(route)}"}} {value}')
        lines.extend(["# HELP salus_http_request_duration_seconds HTTP request duration.", "# TYPE salus_http_request_duration_seconds histogram"])
        for key, count in sorted(http_duration_count.items()):
            method, route = key
            for bucket in HTTP_BUCKETS:
                value = http_duration_buckets[(method, route, bucket)]
                lines.append(f'salus_http_request_duration_seconds_bucket{{method="{method}",route="{_label(route)}",le="{bucket:g}"}} {value}')
            lines.append(f'salus_http_request_duration_seconds_bucket{{method="{method}",route="{_label(route)}",le="+Inf"}} {count}')
            lines.append(f'salus_http_request_duration_seconds_sum{{method="{method}",route="{_label(route)}"}} {http_duration_sum[key]:.9f}')
            lines.append(f'salus_http_request_duration_seconds_count{{method="{method}",route="{_label(route)}"}} {count}')
        lines.extend(["# HELP salus_outbox_worker_events_total Worker outcomes by Core event category.", "# TYPE salus_outbox_worker_events_total counter"])
        for (event_type, result), value in sorted(worker_count.items()):
            lines.append(f'salus_outbox_worker_events_total{{event_type="{event_type}",result="{result}"}} {value}')
        lines.extend(["# HELP salus_outbox_processing_duration_seconds Worker processing duration.", "# TYPE salus_outbox_processing_duration_seconds histogram"])
        for key, count in sorted(worker_duration_count.items()):
            event_type, result = key
            for bucket in WORKER_BUCKETS:
                value = worker_duration_buckets[(event_type, result, bucket)]
                lines.append(f'salus_outbox_processing_duration_seconds_bucket{{event_type="{event_type}",result="{result}",le="{bucket:g}"}} {value}')
            lines.append(f'salus_outbox_processing_duration_seconds_bucket{{event_type="{event_type}",result="{result}",le="+Inf"}} {count}')
            lines.append(f'salus_outbox_processing_duration_seconds_sum{{event_type="{event_type}",result="{result}"}} {worker_duration_sum[key]:.9f}')
            lines.append(f'salus_outbox_processing_duration_seconds_count{{event_type="{event_type}",result="{result}"}} {count}')
        lines.extend([
            "# HELP salus_outbox_worker_poll_failures_total Database/poll failures outside an event attempt.",
            "# TYPE salus_outbox_worker_poll_failures_total counter",
            f"salus_outbox_worker_poll_failures_total {worker_poll_failures}",
        ])
        if outbox is not None:
            lines.extend(["# HELP salus_outbox_events Current persistent outbox rows by bounded status.", "# TYPE salus_outbox_events gauge"])
            for status in OUTBOX_STATUSES:
                lines.append(f'salus_outbox_events{{status="{status}"}} {outbox.counts.get(status, 0)}')
            lines.append(f"salus_outbox_retry_pending {outbox.retry_pending}")
            lines.append(f"salus_outbox_oldest_pending_age_seconds {outbox.oldest_pending_age_seconds:.3f}")
        if pool is not None:
            try:
                lines.extend([
                    "# HELP salus_db_pool_connections SQLAlchemy pool size by bounded state.",
                    "# TYPE salus_db_pool_connections gauge",
                    f'salus_db_pool_connections{{state="size"}} {pool.size()}',
                    f'salus_db_pool_connections{{state="checked_out"}} {pool.checkedout()}',
                    f'salus_db_pool_connections{{state="overflow"}} {max(0, pool.overflow())}',
                ])
            except (AttributeError, TypeError):
                pass
        return "\n".join(lines) + "\n"


def collect_outbox_snapshot(session_factory, now: datetime | None = None) -> OutboxSnapshot:
    current = now or datetime.now(timezone.utc)
    with session_factory() as db:
        counts = dict(db.execute(select(OutboxEvent.status, func.count()).group_by(OutboxEvent.status)).all())
        retry_pending = db.scalar(
            select(func.count()).select_from(OutboxEvent).where(
                OutboxEvent.status.in_(("PENDING", "PROCESSING")), OutboxEvent.attempts > 1
            )
        ) or 0
        oldest = db.scalar(
            select(func.min(OutboxEvent.created_at)).where(
                OutboxEvent.status.in_(("PENDING", "PROCESSING"))
            )
        )
    age = max(0.0, (current - oldest).total_seconds()) if oldest else 0.0
    return OutboxSnapshot(counts=counts, retry_pending=retry_pending, oldest_pending_age_seconds=age)


class Timer:
    def __init__(self) -> None:
        self.started = perf_counter()

    def elapsed(self) -> float:
        return perf_counter() - self.started
