"""Cross-cutting public API models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel


class ErrorEnvelope(BaseModel):
    code: str
    message: str
    details: dict[str, Any]


ERROR_RESPONSES = {
    status: {"model": ErrorEnvelope, "description": description}
    for status, description in {
        400: "Invalid request",
        401: "Unauthenticated",
        403: "Forbidden",
        404: "Resource not found",
        409: "State or resource conflict",
        412: "Precondition failed",
        422: "Validation error",
        428: "Precondition required",
        500: "Internal error",
    }.items()
}
