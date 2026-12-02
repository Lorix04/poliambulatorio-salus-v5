"""Canonical bounded pagination response for V2 list endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import Request
from pydantic import BaseModel, Field


DEFAULT_PAGE_SIZE = 25
MAX_PAGE_SIZE = 100


class PageParams(BaseModel):
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=DEFAULT_PAGE_SIZE, ge=1, le=MAX_PAGE_SIZE)


def page_response(
    request: Request,
    items: list[Any],
    *,
    page: int,
    page_size: int,
    total: int,
) -> dict[str, object]:
    def url(target: int) -> str:
        # Lotto 4 / L3-BL-23: relative link (path + query); never derived from the client Host header.
        target_url = request.url.include_query_params(page=target, page_size=page_size)
        return target_url.path + (f"?{target_url.query}" if target_url.query else "")

    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "links": {
            "previous": url(page - 1) if page > 1 else None,
            "next": url(page + 1) if page * page_size < total else None,
        },
    }
