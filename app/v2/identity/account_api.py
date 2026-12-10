"""C04.1 F09: own password change and own sessions (shared «Sicurezza account» page, all 7 roles).

Own-account endpoints, BY DESIGN without a capability: the acting account is the authenticated one and no client-supplied
account id exists (as the MFA factor endpoints). Application sessions only (`authenticated_session`), CSRF + origin on
every mutation (`authenticated_mutation`).
"""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.account_security import AccountSecurityService
from app.v2.identity.api import (
    _client_host,
    _db,
    _request_id,
    _set_session_cookie,
    _settings,
    authenticated_mutation,
    authenticated_session,
    session_payload,
)
from app.v2.identity.service import AuthenticatedSession

router = APIRouter(prefix="/api/v2/auth", tags=["identity-account"])


class PasswordChangeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: str = Field(min_length=1, max_length=512)
    new_password: str = Field(max_length=512)


def _service(request: Request) -> AccountSecurityService:
    return request.app.state.account_security


@router.post("/password/change")
def change_password(
    payload: PasswordChangeRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    """New password; every other session of the account ends; the current one continues with a new token and a new
    CSRF token (returned here, the previous one is no longer accepted)."""
    changed = _service(request).change_password(
        db, authenticated=authenticated, current_password=payload.current_password,
        new_password=payload.new_password, client_host=_client_host(request), request_id=_request_id(request),
    )
    _set_session_cookie(response, _settings(request), changed.raw_session_token)
    fresh = request.app.state.identity_service.authenticate(
        db, raw_token=changed.raw_session_token, touch=False
    )
    return {"data": session_payload(request, db, fresh)}


@router.get("/sessions")
def list_own_sessions(
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    return {"data": {"items": _service(request).sessions(db, authenticated=authenticated)}}


@router.post("/sessions/revoke-others")
def revoke_other_sessions(
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    count = _service(request).revoke_other_sessions(
        db, authenticated=authenticated, client_host=_client_host(request), request_id=_request_id(request)
    )
    return {"data": {"revoked_count": count}}


@router.delete("/sessions/{public_id}", status_code=204)
def revoke_own_session(
    public_id: UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> Response:
    _service(request).revoke_session(
        db, authenticated=authenticated, public_id=public_id,
        client_host=_client_host(request), request_id=_request_id(request),
    )
    response.status_code = 204
    return response
