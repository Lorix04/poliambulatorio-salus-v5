"""Request correlation without accepting log-injection or secret-like values."""

from __future__ import annotations

import re
from uuid import uuid4

from fastapi import Request
from fastapi.responses import JSONResponse


REQUEST_ID_HEADER = b"x-request-id"
REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")


def normalized_request_id(value: str | None) -> str:
    if value is None:
        return str(uuid4())
    if not REQUEST_ID_PATTERN.fullmatch(value):
        raise ValueError("invalid request id")
    return value


def replace_request_id_header(request: Request, request_id: str) -> None:
    headers = [
        (name, value)
        for name, value in request.scope["headers"]
        if name.lower() != REQUEST_ID_HEADER
    ]
    headers.append((REQUEST_ID_HEADER, request_id.encode("ascii")))
    request.scope["headers"] = headers


def invalid_request_id_response() -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "code": "INVALID_REQUEST_ID",
            "message": "The request correlation identifier is invalid",
            "details": {},
        },
    )
