"""Phase 2 Identity HTTP surface under /api/v2/auth."""

from __future__ import annotations

from collections.abc import Generator
from datetime import datetime
from urllib.parse import urlsplit
from typing import Any, Literal
from uuid import UUID

import secrets
from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, ConfigDict, model_validator
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.errors import InvalidCsrfError, InvalidOriginError, InvalidStateError
from app.v2.identity.service import (
    AuthenticatedSession,
    IdentityService,
    SessionContext,
)
from app.v2.platform.config import AppEnvironment, Settings
from app.v2.shared.lock_wait import answered_lock_waits, bound_request


router = APIRouter(prefix="/api/v2/auth", tags=["Identity V2"])


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str
    password: str
    account_context: Literal["PATIENT", "STAFF", "ADMINISTRATION"]


class VerifiedLoginRequest(BaseModel):
    """C02 / ADR-042 D6: password AND one strong factor in the same request; a password alone is a validation error."""

    model_config = ConfigDict(extra="forbid")
    email: str
    password: str
    account_context: Literal["PATIENT", "STAFF", "ADMINISTRATION"]
    method: Literal["WEBAUTHN", "TOTP", "RECOVERY_CODE"]
    challenge_id: UUID | None = None
    credential: dict[str, Any] | None = None
    code: str | None = Field(default=None, min_length=6, max_length=24)

    @model_validator(mode="after")
    def _exactly_one_strong_factor(self) -> "VerifiedLoginRequest":
        if self.method == "WEBAUTHN":
            if self.challenge_id is None or self.credential is None or self.code is not None:
                raise ValueError("WEBAUTHN requires challenge_id and credential")
        elif self.code is None or self.credential is not None or self.challenge_id is not None:
            raise ValueError("TOTP and RECOVERY_CODE require code")
        return self


class EmptyBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RecoveryRequest(BaseModel):
    email: str


class TokenPasswordRequest(BaseModel):
    token: str = Field(min_length=1)
    new_password: str


def _db(request: Request) -> Generator[DbSession, None, None]:
    with request.app.state.session_factory() as session, answered_lock_waits(session):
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
    context: SessionContext,
    capabilities: frozenset[str] = frozenset(),
    *,
    mfa_state: str = "SATISFIED",
    mfa_methods: tuple[str, ...] = (),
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
        # C02 / ADR-042 D4: no capability is disclosed before the required second factor is verified.
        "capabilities": sorted(capabilities) if mfa_state == "SATISFIED" else [],
        "mfa_state": mfa_state,
        "mfa_methods": list(mfa_methods),
    }


def authenticated_session(
    request: Request,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
) -> AuthenticatedSession:
    raw_token = request.cookies.get(cookie_name(settings))
    # C03.1 / ADR-045 D6 (review SEC-C031-01): an unattended background read (unread badge refresh) opts out of the idle
    # extension; a client can only shorten its own session this way, never extend it.
    background = request.headers.get("X-Salus-Background") == "1"
    authenticated = service.authenticate(
        db, raw_token=raw_token, touch=request.method == "GET" and not background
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


def bounded_write(db: DbSession = Depends(_db)) -> None:
    """C08 Q05: every authenticated write of V2 waits a bounded time for each lock."""
    bound_request(db)


def authenticated_mutation(
    request: Request,
    _bounded: None = Depends(bounded_write),  # first: the check of the session is already a possible wait (RV3-1)
    authenticated: AuthenticatedSession = Depends(authenticated_session),
    _origin: None = Depends(enforce_origin),
) -> AuthenticatedSession:
    supplied = request.headers.get("X-CSRF-Token")
    if supplied is None or not secrets.compare_digest(
        supplied, authenticated.session.csrf_token
    ):
        raise InvalidCsrfError()
    return authenticated


def mfa_session(
    request: Request,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
) -> AuthenticatedSession:
    """C02 / ADR-042 D4: also accepts a password-only (pending) session. Used ONLY by GET /auth/session, logout and the
    /auth/mfa/* endpoints; it never binds the per-transaction authorization guard."""
    raw_token = request.cookies.get(cookie_name(settings))
    return service.authenticate(db, raw_token=raw_token, touch=request.method == "GET", allow_pending=True)


def mfa_mutation(
    request: Request,
    authenticated: AuthenticatedSession = Depends(mfa_session),
    _origin: None = Depends(enforce_origin),
) -> AuthenticatedSession:
    supplied = request.headers.get("X-CSRF-Token")
    if supplied is None or not secrets.compare_digest(supplied, authenticated.session.csrf_token):
        raise InvalidCsrfError()
    return authenticated


def webauthn_offered(request: Request) -> bool:
    """Passkeys are offered only when a relying party exists AND this page is served from its host (ADR-042 D1).

    A browser refuses a ceremony whose RP ID is not the page host (or a parent domain): offering it elsewhere would be a
    non-functional control. This only filters what is offered; every ceremony is still verified against the RP origins.
    """
    party = request.app.state.mfa_service.webauthn
    if party is None:
        return False
    origin = request.headers.get("Origin")
    host = urlsplit(origin).hostname if origin else urlsplit(f"//{request.headers.get('Host', '')}").hostname
    host = (host or "").lower()
    return host == party.rp_id or host.endswith("." + party.rp_id)


def offered_mfa_methods(request: Request, methods: tuple[str, ...]) -> tuple[str, ...]:
    """WEBAUTHN is offered only where it can work (ADR-042 D1, fail closed)."""
    if not webauthn_offered(request):
        return tuple(method for method in methods if method != "WEBAUTHN")
    return methods


def _workplace(db: DbSession, active_user_role_id: int) -> dict[str, object]:
    """C03-F01: who and where the staff operator is working (one query). location_name None = every site of the
    organization (UserRole.location_id NULL). Display only: authorization stays server-side on the same UserRole."""
    from sqlalchemy import and_, select

    from app.v2.identity.models import UserRole
    from app.v2.organization.models import Location, Organization, StaffMember  # local: organization depends on identity

    row = db.execute(
        select(Organization.name, Location.name, StaffMember.first_name, StaffMember.last_name)
        .select_from(UserRole)
        .outerjoin(Organization, Organization.id == UserRole.organization_id)
        .outerjoin(Location, Location.id == UserRole.location_id)
        .outerjoin(StaffMember, and_(StaffMember.user_id == UserRole.user_id,
                                     StaffMember.organization_id == UserRole.organization_id))
        .where(UserRole.id == active_user_role_id)
    ).first()
    organization_name, location_name, first_name, last_name = row if row is not None else (None, None, None, None)
    display_name = " ".join(part for part in (first_name, last_name) if part) or None
    return {"display_name": display_name, "organization_name": organization_name, "location_name": location_name}


def _patient_display(db: DbSession, user_public_id) -> dict[str, object]:
    """C04 D1 (C04-F11): the Patient's own name for the header, from the ACTIVE PatientAccountLink only (display only;
    every data read stays on the audited /patients/me). No link: both values are None."""
    from sqlalchemy import select

    from app.v2.identity.models import User
    from app.v2.organization.models import Patient  # local: organization depends on identity
    from app.v2.patients.models import PatientAccountLink

    row = db.execute(
        select(Patient.first_name, Patient.last_name)
        .join(PatientAccountLink, PatientAccountLink.patient_id == Patient.id)
        .join(User, User.id == PatientAccountLink.user_id)
        .where(User.public_id == user_public_id, PatientAccountLink.status == "ACTIVE")
    ).first()
    first_name, last_name = row if row is not None else (None, None)
    display_name = " ".join(part for part in (first_name, last_name) if part) or None
    return {"display_name": display_name, "first_name": first_name or None}


def session_payload(request: Request, db: DbSession, authenticated: AuthenticatedSession) -> dict[str, object]:
    state = authenticated.session.mfa_state
    if state == "SATISFIED":
        capabilities = request.app.state.authorization_service.capabilities_for_user_role(
            db, authenticated.session.active_user_role_id
        )
        data = _context_data(authenticated.context, capabilities)
        if authenticated.context.active_role.role_code != "PATIENT":
            data["workplace"] = _workplace(db, authenticated.session.active_user_role_id)
        else:
            data["patient"] = _patient_display(db, authenticated.context.user_public_id)
        return data
    methods = request.app.state.identity_service.mfa_methods_for(db, authenticated)
    return _context_data(authenticated.context, mfa_state=state, mfa_methods=offered_mfa_methods(request, methods))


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
    service.end_presented_session(db, raw_token=request.cookies.get(cookie_name(settings)),
                                  request_id=_request_id(request), client_host=_client_host(request))
    _set_session_cookie(response, settings, result.raw_session_token)
    if result.mfa_state != "SATISFIED":
        return {"data": _context_data(result.context, mfa_state=result.mfa_state,
                                      mfa_methods=offered_mfa_methods(request, result.mfa_methods))}
    return {"data": _satisfied_login_data(request, db, result.context)}


def _satisfied_login_data(request: Request, db: DbSession, context) -> dict[str, object]:
    capabilities = request.app.state.authorization_service.capabilities_for_user_role(
        db, context.active_role.user_role_public_id
    )
    data = _context_data(context, capabilities)
    if context.active_role.role_code == "PATIENT":
        data["patient"] = _patient_display(db, context.user_public_id)  # C04-F11: same shape as GET /auth/session
    return data


def _application_login_response(request: Request, response: Response, db: DbSession, settings: Settings,
                                result) -> dict[str, object]:
    _set_session_cookie(response, settings, result.raw_session_token)
    return {"data": _satisfied_login_data(request, db, result.context)}


@router.post("/login/verified/options", dependencies=[Depends(enforce_pre_auth)])
def verified_login_options(
    payload: EmptyBody,
    request: Request,
    db: DbSession = Depends(_db),
) -> dict[str, object]:
    if not webauthn_offered(request):
        raise InvalidStateError()  # no challenge for a page whose host cannot be the relying party (ADR-042 D1)
    return {"data": request.app.state.alternative_login.passkey_options(db)}


@router.post("/login/verified", dependencies=[Depends(enforce_pre_auth)])
def verified_login(
    payload: VerifiedLoginRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    settings: Settings = Depends(_settings),
) -> dict[str, object]:
    """Alternative path while the password throttle blocks the account (ADR-040, ADR-042 D6, L3-BL-LOCK)."""
    service = request.app.state.alternative_login
    common = {"email": payload.email, "password": payload.password, "requested_context": payload.account_context,
              "client_host": _client_host(request), "request_id": _request_id(request)}
    if payload.method == "WEBAUTHN":
        result = service.login_with_passkey(db, challenge_id=payload.challenge_id, credential=payload.credential, **common)
    else:
        result = service.login_with_code(db, method=payload.method, code=payload.code, **common)
    request.app.state.identity_service.end_presented_session(
        db, raw_token=request.cookies.get(cookie_name(settings)), request_id=common["request_id"],
        client_host=common["client_host"])
    return _application_login_response(request, response, db, settings, result)


@router.get("/session")
def restore_session(
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_session),
) -> dict[str, object]:
    return {"data": session_payload(request, db, authenticated)}


@router.post("/logout", status_code=204)
def logout(
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    service: IdentityService = Depends(_service),
    settings: Settings = Depends(_settings),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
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
        db, email=payload.email, request_id=_request_id(request), client_host=_client_host(request)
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
