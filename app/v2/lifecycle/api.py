"""Explicit governance endpoints for Core archive/inactivation controls."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictInt
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.http import require_if_match, strong_etag


router = APIRouter(prefix="/api/v2/admin/lifecycle", tags=["Lifecycle V2"])


ResourceType = Literal[
    "organizations", "locations", "rooms", "specialties", "services",
    "patients", "staff", "practitioners",
]
Action = Literal["activate", "inactivate", "archive", "restore", "mark-deceased"]


class ExpectedCounts(BaseModel):
    """R01-C: the five counts of GET …/impact exactly as the operator confirmed them (all required, integers, not negative)."""
    model_config = ConfigDict(extra="forbid")
    future_appointments: StrictInt = Field(ge=0)
    open_encounters: StrictInt = Field(ge=0)
    active_care_relationships: StrictInt = Field(ge=0)
    nurse_assignments: StrictInt = Field(ge=0)
    own_participations: StrictInt = Field(ge=0)


class LifecycleInput(BaseModel):
    """reason_code: closed lists for the deactivation of a practitioner (and of a StaffMember linked to one, or of a Nurse) and
    for the archive, restore and activation of a practitioner or a StaffMember (422 REASON_NOT_ALLOWED). expected_counts:
    required for those deactivations, checked when sent for any other StaffMember, refused (422) for every other operation."""
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")
    expected_counts: ExpectedCounts | None = None


def _permission(resource_type: str) -> str:
    if resource_type in {"organizations", "locations", "rooms"}:
        return "organization.manage"
    if resource_type in {"specialties", "services"}:
        return "catalog.manage"
    if resource_type in {"staff", "practitioners"}:
        return "staff.manage"
    return "patient.update"


def _etag_kind(resource_type: str) -> str:
    return {
        "organizations": "organization",
        "locations": "location",
        "rooms": "room",
        "specialties": "specialty",
        "services": "service",
        "patients": "patient",
        "staff": "staff",
        "practitioners": "practitioner",
    }[resource_type]


@router.get("/{resource_type}/{public_id}/impact")
def lifecycle_impact(
    resource_type: Literal["practitioners", "staff"],
    public_id: UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    """C07 DEC-C07-06: counts-only preview before inactivating a practitioner or a staff member; nothing is changed."""
    request_id = request.headers.get("X-Request-ID")
    principal: Principal = request.app.state.authorization_service.require(
        db, authenticated, _permission(resource_type), request_id=request_id)
    result = request.app.state.lifecycle_service.impact(
        db, principal, resource_type=resource_type, public_id=public_id, request_id=request_id)
    response.headers["ETag"] = strong_etag(_etag_kind(resource_type), result.public_id, result.version)
    response.headers["Cache-Control"] = "no-store"
    return {"data": {"resource_type": result.resource_type, "public_id": str(result.public_id), "status": result.status,
                     "version": result.version, "counts": dict(result.counts)}}


@router.post("/{resource_type}/{public_id}/{action}")
def change_lifecycle(
    resource_type: ResourceType,
    public_id: UUID,
    action: Action,
    payload: LifecycleInput,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    authz = request.app.state.authorization_service
    principal: Principal = authz.require(
        db,
        authenticated,
        _permission(resource_type),
        request_id=request.headers.get("X-Request-ID"),
    )
    result = request.app.state.lifecycle_service.transition(
        db,
        principal,
        resource_type=resource_type,
        public_id=public_id,
        action=action,
        expected_version=require_if_match(
            request.headers.get("If-Match"), _etag_kind(resource_type), public_id
        ),
        reason_code=payload.reason_code,
        expected_counts=payload.expected_counts.model_dump() if payload.expected_counts is not None else None,
        request_id=request.headers.get("X-Request-ID"),
    )
    response.headers["ETag"] = strong_etag(
        _etag_kind(resource_type), result.public_id, result.version
    )
    return {
        "data": {
            "resource_type": result.resource_type,
            "public_id": str(result.public_id),
            "status": result.status,
            "version": result.version,
        }
    }
