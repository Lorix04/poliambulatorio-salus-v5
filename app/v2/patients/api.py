"""Phase 8 Reception portal-link and own-profile contracts."""

from __future__ import annotations

import re
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.organization.models import Patient
from app.v2.shared.http import strong_etag


router = APIRouter(prefix="/api/v2", tags=["Patient Portal V2"])


class PortalRelinkInput(BaseModel):
    """C04.2 review L40 S1 (ADR-046 D1): a relink follows an identity check at the desk; no other reason is accepted."""

    reason_code: Literal["IDENTITY_VERIFIED_AT_DESK"]


class PortalInvitationInput(BaseModel):
    # C08 RV2-1: a code, never free text: it stays in the audit and is read with the security events of the accounts.
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")


_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
_PHONE = re.compile(r"\+?[0-9 ()./-]+")


def _printable(value: str, field: str) -> str:
    """Security RR SEC-03 (C04): control characters never belong to a contact; NUL would also be a database error."""
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"invalid {field}")
    return value


class OwnProfileUpdate(BaseModel):
    """C04 D8 (C04-F36): contacts are trimmed and validated. The e-mail cannot be removed by the patient because the
    portal invitation needs it (PatientService.invite); blank phone and address mean "not provided"."""

    email: str | None = Field(default=None, max_length=320)
    phone: str | None = Field(default=None, max_length=64)
    address: str | None = Field(default=None, max_length=320)

    @field_validator("email")
    @classmethod
    def _email(cls, value: str | None) -> str:
        value = _printable((value or "").strip(), "e-mail")
        if not _EMAIL.fullmatch(value):
            raise ValueError("invalid e-mail")
        return value

    @field_validator("phone")
    @classmethod
    def _phone(cls, value: str | None) -> str | None:
        value = (value or "").strip()
        if not value:
            return None
        if not _PHONE.fullmatch(value) or not any(char.isdigit() for char in value):
            raise ValueError("invalid phone")
        return value

    @field_validator("address")
    @classmethod
    def _address(cls, value: str | None) -> str | None:
        return _printable((value or "").strip(), "address") or None


def _service(request: Request):
    return request.app.state.patient_service


def _principal(request: Request, db: DbSession, authenticated: AuthenticatedSession, permission: str) -> Principal:
    return request.app.state.authorization_service.require(db, authenticated, permission, request_id=request.headers.get("X-Request-ID"))


def _data(patient: Patient) -> dict[str, object]:
    return {
        "public_id": str(patient.public_id),
        "first_name": patient.first_name,
        "last_name": patient.last_name,
        "date_of_birth": patient.date_of_birth.isoformat(),
        "fiscal_code": patient.normalized_fiscal_code,
        "email": patient.email,
        "phone": patient.phone,
        "address": patient.address,
        "status": patient.status,
        "version": patient.version,
    }


@router.post("/patients/{patient_public_id}/portal-invitations", status_code=202)
def invite_portal(patient_public_id: UUID, payload: PortalInvitationInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "patient.portal.invite")
    result = _service(request).invite(db, principal, patient_public_id=patient_public_id, reason_code=payload.reason_code, request_id=request.headers.get("X-Request-ID"))
    return {"data": {"patient_account_link_public_id": str(result.link.public_id), "status": result.link.status, "delivery_succeeded": result.delivery_succeeded}}


@router.post("/patients/{patient_public_id}/portal-link/revoke")
def revoke_portal(patient_public_id: UUID, payload: PortalInvitationInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "patient.portal.invite")
    link = _service(request).revoke(db, principal, patient_public_id=patient_public_id, reason_code=payload.reason_code, request_id=request.headers.get("X-Request-ID"))
    return {"data": {"patient_account_link_public_id": str(link.public_id), "status": link.status}}


@router.post("/patients/{patient_public_id}/portal-link/relink", status_code=202)
def relink_portal(patient_public_id: UUID, payload: PortalRelinkInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    """C04.2 F34 / ADR-046: give the patient back the portal account previously unlinked from THIS patient."""
    principal = _principal(request, db, authenticated, "patient.portal.invite")
    result = _service(request).relink(db, principal, patient_public_id=patient_public_id, reason_code=payload.reason_code, request_id=request.headers.get("X-Request-ID"))
    return {"data": {"patient_account_link_public_id": str(result.link.public_id), "status": result.link.status, "delivery_succeeded": result.delivery_succeeded}}


@router.get("/patients/me")
def own_profile(request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _principal(request, db, authenticated, "patient.read.own")
    patient = _service(request).read_own(db, principal, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("patient", patient.public_id, patient.version)
    return {"data": _data(patient)}


@router.patch("/patients/me")
def update_own_profile(payload: OwnProfileUpdate, request: Request, response: Response, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "patient.update.own")
    patient = _service(request).update_own(
        db,
        principal,
        changes=payload.model_dump(exclude_unset=True),
        if_match=request.headers.get("If-Match"),
        request_id=request.headers.get("X-Request-ID"),
    )
    response.headers["ETag"] = strong_etag("patient", patient.public_id, patient.version)
    return {"data": _data(patient)}
