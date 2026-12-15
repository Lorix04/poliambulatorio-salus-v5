"""Privacy Core HTTP contracts."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.http import strong_etag
from app.v2.shared.pagination import page_response


router = APIRouter(prefix="/api/v2", tags=["Privacy V2"])


class NoticeInput(BaseModel):
    version_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9._-]+$")
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=50_000)


class PublishInput(BaseModel):
    # C07 DEC-C07-16: the notice the operator saw in force when confirming (null = none was published). Required.
    model_config = {"extra": "forbid"}
    expected_current_public_id: UUID | None = Field(...)


class ConsentInput(BaseModel):
    notice_public_id: UUID
    purpose_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")
    decision: str = Field(pattern=r"^(GRANTED|WITHDRAWN)$")
    # C03.1 F34 / review C1, C031-R3: staff record only in person or by phone; PORTAL is the Patient's own channel (422).
    collection_channel: str = Field(pattern=r"^(IN_PERSON|PHONE)$")
    correction_of: UUID | None = None
    reason_code: str | None = Field(default=None, max_length=64, pattern=r"^[A-Z0-9_]+$")


def _principal(request, db, authenticated, permission):
    return request.app.state.authorization_service.require(
        db, authenticated, permission, request_id=request.headers.get("X-Request-ID")
    )


def _page(request, items, page, page_size, total):
    return page_response(request, items, page=page, page_size=page_size, total=total)


@router.post("/privacy/notices", status_code=201)
def create_notice(payload: NoticeInput, request: Request, response: Response, db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "privacy.notice.manage")
    row = request.app.state.privacy_service.create_notice(db, principal, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("privacy-notice", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "version_code": row.version_code, "status": row.status, "version": row.version}}


@router.post("/privacy/notices/{public_id}/publish")
def publish_notice(public_id: UUID, payload: PublishInput, request: Request, response: Response, db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "privacy.notice.manage")
    row = request.app.state.privacy_service.publish_notice(db, principal, public_id=public_id, if_match=request.headers.get("If-Match"), expected_current_public_id=payload.expected_current_public_id, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("privacy-notice", row.public_id, row.version)
    return {"data": {"public_id": str(row.public_id), "version_code": row.version_code, "status": row.status, "version": row.version}}


@router.get("/privacy/notices/current")
def current_notice(request: Request, db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = request.app.state.authorization_service.principal(db, authenticated)
    row = request.app.state.privacy_service.current_notice(db, principal)
    if row is None:
        return {"data": None}
    return {"data": {"public_id": str(row.public_id), "version_code": row.version_code, "title": row.title, "body": row.body, "published_at": row.published_at.isoformat()}}


@router.post("/patients/{patient_public_id}/consents", status_code=201)
def record_consent(patient_public_id: UUID, payload: ConsentInput, request: Request, db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated, "privacy.consent.collect")
    row = request.app.state.privacy_service.record_consent(db, principal, patient_public_id=patient_public_id, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"))
    return {"data": {"public_id": str(row.public_id), "status": row.status, "decision": row.decision, "recorded_at": row.recorded_at.isoformat()}}


@router.get("/patients/me/consents")
def own_consents(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _principal(request, db, authenticated, "privacy.read.own")
    items, total = request.app.state.privacy_service.consent_history(db, principal, page=page, page_size=page_size, request_id=request.headers.get("X-Request-ID"))
    return _page(request, items, page, page_size, total)


@router.get("/patients/{patient_public_id}/consents")
def patient_consents(patient_public_id: UUID, request: Request, history_page: int = Query(1, ge=1, le=100_000),
                     history_page_size: int = Query(25, ge=1, le=100), db: Session = Depends(_db),
                     authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C03.1 F34: Reception view of a patient's consent state and history (organization scope, audited).
    C04 PD-11: the history is paginated server-side; the current state always covers every record.
    Security RR SEC-04: the page is bounded so the OFFSET can never overflow in the database."""
    principal = _principal(request, db, authenticated, "privacy.consent.collect")
    return {"data": request.app.state.privacy_service.patient_consents(db, principal, patient_public_id=patient_public_id,
                                                                       history_page=history_page,
                                                                       history_page_size=history_page_size,
                                                                       request_id=request.headers.get("X-Request-ID"))}


@router.get("/patients/me/access-log")
def own_access_log(request: Request, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100), actor: Literal["staff", "own", "all"] = Query("staff"), db: Session = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    """C04.1 F49: `actor` filters before count and paging: `staff` (default) the operators' accesses, `own` the patient's
    own reads, `all` both."""
    principal = _principal(request, db, authenticated, "privacy.read.own")
    items, total = request.app.state.privacy_service.access_log(db, principal, page=page, page_size=page_size, actor=actor, request_id=request.headers.get("X-Request-ID"))
    return _page(request, items, page, page_size, total)
