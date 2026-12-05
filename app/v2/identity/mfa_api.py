"""Second-factor HTTP API (C02, ADR-042). Every endpoint authenticates with the pending-capable dependencies of the identity
API (mfa_session / mfa_mutation): they accept a password-only session so that it can be completed, never anything else."""

from __future__ import annotations

from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.api import (
    EmptyBody,
    _client_host,
    _db,
    _request_id,
    _set_session_cookie,
    _settings,
    authenticated_mutation,
    authenticated_session,
    cookie_name,
    mfa_mutation,
    session_payload,
    webauthn_offered,
)
from app.v2.identity.mfa import MfaService
from app.v2.identity.service import AuthenticatedSession

router = APIRouter(prefix="/api/v2/auth/mfa", tags=["identity-mfa"])


class TotpEnrollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    label: str | None = Field(default=None, max_length=80)


class TotpConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    factor_public_id: UUID
    code: str = Field(min_length=6, max_length=12)


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method: Literal["TOTP", "RECOVERY_CODE"]
    code: str = Field(min_length=6, max_length=24)


class WebAuthnRegistrationRequest(BaseModel):
    """`credential` is the PublicKeyCredential JSON (W3C WebAuthn L3 toJSON); py_webauthn validates its structure."""

    model_config = ConfigDict(extra="forbid")
    credential: dict[str, Any]
    label: str | None = Field(default=None, max_length=80)


class WebAuthnAssertionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credential: dict[str, Any]


def _mfa(request: Request) -> MfaService:
    return request.app.state.mfa_service


def _fresh_session(request: Request, db: DbSession, raw_token: str | None = None) -> dict[str, object]:
    """Re-read the session after a state change so expiry and capabilities reflect the completed authentication."""
    authenticated = request.app.state.identity_service.authenticate(
        db, raw_token=raw_token or request.cookies.get(cookie_name(_settings(request))), touch=False, allow_pending=True
    )
    return session_payload(request, db, authenticated)


def _session_after(request: Request, response: Response, db: DbSession, new_token: str | None) -> dict[str, object]:
    """C02.1 (C02-EXT-02): a completed authentication regenerated the session token and CSRF token; the response sets the
    new cookie and returns the new CSRF token (the pending ones are no longer accepted anywhere)."""
    if new_token is not None:
        _set_session_cookie(response, _settings(request), new_token)
    return _fresh_session(request, db, new_token)


@router.post("/totp/enroll", status_code=201)
def enroll_totp(
    payload: TotpEnrollRequest,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    return {"data": _mfa(request).enroll_totp(db, authenticated=authenticated, label=payload.label)}


@router.post("/totp/confirm")
def confirm_totp(
    payload: TotpConfirmRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    result = _mfa(request).confirm_totp(
        db, authenticated=authenticated, factor_public_id=payload.factor_public_id, code=payload.code,
        client_host=_client_host(request), request_id=_request_id(request),
    )
    return {"data": {"session": _session_after(request, response, db, result.session_token),
                     "recovery_codes": result.recovery_codes}}


@router.post("/webauthn/registration/options")
def webauthn_registration_options(
    payload: EmptyBody,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    return {"data": {"public_key": _mfa(request).webauthn_registration_options(db, authenticated=authenticated)}}


@router.post("/webauthn/registration/verify")
def webauthn_register(
    payload: WebAuthnRegistrationRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    result = _mfa(request).webauthn_register(
        db, authenticated=authenticated, credential=payload.credential, label=payload.label,
        client_host=_client_host(request), request_id=_request_id(request),
    )
    return {"data": {"session": _session_after(request, response, db, result.session_token),
                     "recovery_codes": result.recovery_codes}}


@router.post("/webauthn/authentication/options")
def webauthn_authentication_options(
    payload: EmptyBody,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    return {"data": {"public_key": _mfa(request).webauthn_authentication_options(db, authenticated=authenticated)}}


@router.post("/webauthn/authentication/verify")
def webauthn_verify(
    payload: WebAuthnAssertionRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    token = _mfa(request).webauthn_verify(
        db, authenticated=authenticated, credential=payload.credential,
        client_host=_client_host(request), request_id=_request_id(request),
    )
    return {"data": _session_after(request, response, db, token)}


@router.get("/factors")
def list_factors(
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    data = _mfa(request).factors(db, authenticated=authenticated)
    data["webauthn_available"] = webauthn_offered(request)
    return {"data": data}


@router.delete("/factors/{factor_public_id}")
def revoke_factor(
    factor_public_id: UUID,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    service = _mfa(request)
    service.revoke_factor(db, authenticated=authenticated, factor_public_id=factor_public_id,
                          client_host=_client_host(request), request_id=_request_id(request))
    data = service.factors(db, authenticated=authenticated)
    data["webauthn_available"] = webauthn_offered(request)
    return {"data": data}


@router.post("/recovery-codes", status_code=201)
def regenerate_recovery_codes(
    payload: EmptyBody,
    request: Request,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    codes = _mfa(request).regenerate_recovery_codes(
        db, authenticated=authenticated, client_host=_client_host(request), request_id=_request_id(request))
    return {"data": {"recovery_codes": codes}}


@router.post("/verify")
def verify(
    payload: VerifyRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(mfa_mutation),
) -> dict[str, object]:
    token = _mfa(request).verify(
        db, authenticated=authenticated, method=payload.method, code=payload.code,
        client_host=_client_host(request), request_id=_request_id(request),
    )
    return {"data": _session_after(request, response, db, token)}
