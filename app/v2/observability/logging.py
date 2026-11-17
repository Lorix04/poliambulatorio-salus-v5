"""Small structured logger with an explicit, non-clinical field contract."""

from __future__ import annotations

import json
import logging
import sys
from datetime import datetime, timezone


SAFE_FIELDS = frozenset(
    {
        "request_id",
        "method",
        "route",
        "status",
        "duration_ms",
        "event_public_id",
        "event_type",
        "attempt",
        "result",
        "error_category",
        "batch_size",
    }
)


class StructuredEventLogger:
    def __init__(self, logger: logging.Logger, *, component: str, environment: str):
        self._logger = logger
        self.component = component
        self.environment = environment

    def emit(self, level: int, event: str, **fields: object) -> None:
        unknown = set(fields) - SAFE_FIELDS
        if unknown:
            raise ValueError("Unsupported operational log field")
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": logging.getLevelName(level),
            "service": "salus-v2",
            "component": self.component,
            "environment": self.environment,
            "event": event,
            **{key: value for key, value in fields.items() if value is not None},
        }
        self._logger.log(
            level,
            json.dumps(record, ensure_ascii=True, separators=(",", ":"), sort_keys=True),
        )


def configure_structured_logger(*, component: str, environment: str) -> StructuredEventLogger:
    name = f"salus.v2.{component}"
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.disabled = False
    logger.propagate = False
    if not any(getattr(handler, "_salus_json", False) for handler in logger.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(logging.Formatter("%(message)s"))
        handler._salus_json = True  # type: ignore[attr-defined]
        logger.addHandler(handler)
    # Raw access paths may contain patient/resource identifiers. Application
    # middleware emits the safe route-template event instead.
    logging.getLogger("uvicorn.access").disabled = True
    return StructuredEventLogger(logger, component=component, environment=environment)
