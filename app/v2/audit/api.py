"""Auditor metadata query/export HTTP contracts."""

from datetime import datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import AfterValidator, BaseModel, Field
from sqlalchemy.orm import Session

from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.pagination import page_response


router = APIRouter(prefix="/api/v2", tags=["Audit V2"])


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone-aware timestamp required")
    return value


AwareDateTime = Annotated[datetime, AfterValidator(_aware)]


class ExportInput(BaseModel):
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")
    occurred_from: AwareDateTime | None = None
    occurred_to: AwareDateTime | None = None
    event_code: str | None = Field(None, max_length=64)
    actor_public_id: UUID | None = None
    active_role_code: str | None = Field(None, max_length=64)
    target_type: str | None = Field(None, max_length=64)
    target_public_id: UUID | None = None
    outcome: str | None = Field(None, pattern=r"^(SUCCESS|FAILURE|DENIED)$")
    request_id: str | None = Field(None, max_length=128)


def _principal(request, db, authenticated, permissions=frozenset({"audit.read", "audit.read.security"})):
    return request.app.state.authorization_service.require_any(
        db,
        authenticated,
        permissions,
        request_id=request.headers.get("X-Request-ID"),
    )


@router.get("/audit-events")
def search(
    request: Request,
    occurred_from: AwareDateTime | None = None,
    occurred_to: AwareDateTime | None = None,
    event_code: str | None = Query(None, max_length=64),
    actor_public_id: UUID | None = None,
    active_role_code: str | None = Query(None, max_length=64),
    target_type: str | None = Query(None, max_length=64),
    target_public_id: UUID | None = None,
    outcome: str | None = Query(None, pattern=r"^(SUCCESS|FAILURE|DENIED)$"),
    request_id: str | None = Query(None, max_length=128),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
):
    principal = _principal(request, db, authenticated)
    filters = locals().copy()
    for key in ("request", "page", "page_size", "db", "authenticated", "principal"):
        filters.pop(key, None)
    service = request.app.state.audit_query_service
    # Every page, the first one included, stops at this instant: sent back as occurred_to it gives the next pages the same end.
    # An event already dated but not yet committed may still appear in a later page (api-contracts.md).
    as_of = service.clock.now() + timedelta(microseconds=1)      # the bound is exclusive: what is dated now is included
    filters["occurred_to"] = min(occurred_to, as_of) if occurred_to else as_of
    rows, total = service.search(
        db,
        principal,
        page=page,
        page_size=page_size,
        audit_request_id=request.headers.get("X-Request-ID"),
        **filters,
    )
    return {**page_response(request, rows, page=page, page_size=page_size, total=total), "as_of": as_of.isoformat()}


@router.post("/audit-exports")
def export(
    payload: ExportInput,
    request: Request,
    db: Session = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
):
    principal = _principal(request, db, authenticated, frozenset({"audit.export"}))     # C09: a refused export is audited
    data = payload.model_dump()
    reason = data.pop("reason_code")
    return {
        "data": request.app.state.audit_query_service.export(
            db,
            principal,
            reason_code=reason,
            audit_request_id=request.headers.get("X-Request-ID"),
            **data,
        )
    }
