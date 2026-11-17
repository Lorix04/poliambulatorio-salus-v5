"""Phase 2 Identity HTTP surface under /api/v2/auth."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime
from urllib.parse import urlsplit
from typing import Literal

import secrets
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.errors import InvalidCsrfError, InvalidOriginError
from app.v2.identity.service import (
    AuthenticatedSession,
    IdentityService,
    SessionContext,
)
from app.v2.platform.config import AppEnvironment, Settings


router = APIRouter(prefix="/api/v2/auth", tags=["Identity V2"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str
    account_context: Literal["PATIENT", "STAFF", "ADMINISTRATION"]


class RecoveryRequest(BaseModel):
    email: str


class TokenPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    new_password: str


def _db(request: Request) -> Generator[DbSession, None, None]:
    with request.app.state.session_factory() as session:
        yield session


def _service(request: Request) -> IdentityService:
    return request.app.state.identity_service


def _settings(request: Request) -> Settings:
    return request.app.state.settings


def _client_host(request: Request) -> str | None:
    return getattr(request.state, "client_address", None)


def _request_id(request: Request) -> str | None:
    return request.headers.get("X-Request-ID")


def _origin_from_referer(referer: str) -> str | None:
    parsed = urlsplit(referer)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def enforce_origin(request: Request, settings: Settings = Depends(_settings)) -> None:
    if request.headers.get("Sec-Fetch-Site", "").lower() == "cross-site":
        raise InvalidOriginError()
    trusted = settings.trusted_origin_set()
    origin = request.headers.get("Origin")
    if origin:
        candidate = origin.rstrip("/")
    else:
        referer = request.headers.get("Referer")
        candidate = _origin_from_referer(referer) if referer else None
    if candidate is None or candidate not in trusted:
        raise InvalidOriginError()


def enforce_json(request: Request) -> None:
    content_type = request.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise InvalidOriginError()


def enforce_pre_auth(
    request: Request,
    _json: None = Depends(enforce_json),
    _origin: None = Depends(enforce_origin),
) -> None:
    return None


def cookie_name(settings: Settings) -> str:
    return (
        "__Host-salus_session"
        if settings.app_env in {AppEnvironment.DEMO, AppEnvironment.PRODUCTION_LIKE}
        else "salus_session"
    )


def _set_session_cookie(response: Response, settings: Settings, raw_token: str) -> None:
    secure = settings.app_env in {AppEnvironment.DEMO, AppEnvironment.PRODUCTION_LIKE}
    response.set_cookie(
        key=cookie_name(settings),
        value=raw_token,
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _clear_session_cookie(response: Response, settings: Settings) -> None:
    secure = settings.app_env in {AppEnvironment.DEMO, AppEnvironment.PRODUCTION_LIKE}
    response.delete_cookie(
        key=cookie_name(settings),
        httponly=True,
        secure=secure,
        samesite="lax",
        path="/",
    )


def _context_data(
    context: SessionContext, capabilities: frozenset[str] = frozenset()
) -> dict[str, object]:
    def role_data(role):
        return {
            "user_role_public_id": str(role.user_role_public_id),
            "role_code": role.role_code,
            "role_display_name": role.role_display_name,
        }

    return {
        "principal": {
            "public_id": str(context.user_public_id),
            "email": context.email,
        },
        "active_role": role_data(context.active_role),
        "account_context": context.account_context,
        "idle_expires_at": context.idle_expires_at.isoformat(),
        "absolute_expires_at": context.absolute_expires_at.isoformat(),
        "csrf_token": context.csrf_token,
        "capabilities": sorted(capabilities),
    }


def authenticated_session(
    request: Request,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
) -> AuthenticatedSession:
    raw_token = request.cookies.get(cookie_name(settings))
    authenticated = service.authenticate(
        db, raw_token=raw_token, touch=request.method == "GET"
    )
    db.info["salus_authenticated_binding"] = (
        authenticated.user.id,
        authenticated.session.id,
        authenticated.session.active_user_role_id,
        authenticated.role.id,
        authenticated.organization_id,
        authenticated.location_id,
        service.clock,
    )
    return authenticated


def authenticated_mutation(
    request: Request,
    authenticated: AuthenticatedSession = Depends(authenticated_session),
    _origin: None = Depends(enforce_origin),
) -> AuthenticatedSession:
    supplied = request.headers.get("X-CSRF-Token")
    if supplied is None or not secrets.compare_digest(
        supplied, authenticated.session.csrf_token
    ):
        raise InvalidCsrfError()
    return authenticated


@router.post("/login", dependencies=[Depends(enforce_pre_auth)])
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
) -> dict[str, object]:
    result = service.login(
        db,
        email=payload.email,
        password=payload.password,
        requested_context=payload.account_context,
        client_host=_client_host(request),
        request_id=_request_id(request),
    )
    _set_session_cookie(response, settings, result.raw_session_token)
    capabilities = request.app.state.authorization_service.capabilities_for_user_role(
        db, result.context.active_role.user_role_public_id
    )
    return {"data": _context_data(result.context, capabilities)}


@router.get("/session")
def restore_session(
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    capabilities = request.app.state.authorization_service.capabilities_for_user_role(
        db, authenticated.session.active_user_role_id
    )
    return {"data": _context_data(authenticated.context, capabilities)}


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> Response:
    service.logout(
        db,
        authenticated=authenticated,
        request_id=_request_id(request),
        client_host=_client_host(request),
    )
    _clear_session_cookie(response, settings)
    response.status_code = 204
    return response


@router.post("/password-recovery", status_code=202, dependencies=[Depends(enforce_pre_auth)])
def password_recovery(
    payload: RecoveryRequest,
    request: Request,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
) -> dict[str, dict[str, str]]:
    service.request_password_reset(
        db, email=payload.email, request_id=_request_id(request)
    )
    return {"data": {"status": "ACCEPTED"}}


@router.post("/password-reset", status_code=204, dependencies=[Depends(enforce_pre_auth)])
def password_reset(
    payload: TokenPasswordRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
) -> Response:
    service.reset_password(
        db,
        raw_token=payload.token,
        new_password=payload.new_password,
        request_id=_request_id(request),
    )
    response.status_code = 204
    return response


@router.post("/invitations/activate", status_code=204, dependencies=[Depends(enforce_pre_auth)])
def activate_invitation(
    payload: TokenPasswordRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
) -> Response:
    handled = request.app.state.patient_service.activate_portal_invitation(
        db, raw_token=payload.token, new_password=payload.new_password, request_id=_request_id(request)
    )
    if not handled:
        service.activate_invitation(
            db,
            raw_token=payload.token,
            new_password=payload.new_password,
            request_id=_request_id(request),
        )
    response.status_code = 204
    return response
