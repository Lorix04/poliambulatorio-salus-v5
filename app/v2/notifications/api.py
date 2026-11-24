"""Phase 12 in-app notification API."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session

from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.pagination import page_response


router = APIRouter(prefix="/api/v2/notifications", tags=["Notifications V2"])


def _principal(request, db, authenticated):
    return request.app.state.authorization_service.require(
        db,
        authenticated,
        "notification.read",
        request_id=request.headers.get("X-Request-ID"),
    )


@router.get("")
def listing(
    request: Request,
    state: Literal["UNREAD", "READ", "ARCHIVED"] | None = None,
    q: str | None = Query(None, max_length=160),
    sort: Literal["asc", "desc"] = "desc",
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: Session = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
):
    principal = _principal(request, db, authenticated)
    rows, total = request.app.state.notification_service.list(
        db, principal, state=state, q=q, sort=sort, page=page, page_size=page_size
    )
    return page_response(request, rows, page=page, page_size=page_size, total=total)


@router.post("/read-all")
def mark_all_read(
    request: Request,
    db: Session = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
):
    principal = _principal(request, db, authenticated)
    updated = request.app.state.notification_service.mark_all_read(db, principal)
    return {"data": {"updated": updated}}


@router.post("/{public_id}/read")
def mark_read(
    public_id: UUID,
    request: Request,
    response: Response,
    db: Session = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
):
    principal = _principal(request, db, authenticated)
    row = request.app.state.notification_service.mark_read(
        db,
        principal,
        public_id=public_id,
        expected_version=require_if_match(
            request.headers.get("If-Match"), "notification", public_id
        ),
    )
    response.headers["ETag"] = strong_etag("notification", row.public_id, row.version)
    return {"data": request.app.state.notification_service.output(row)}
