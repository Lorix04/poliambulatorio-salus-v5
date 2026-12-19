from typing import Annotated, Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Request, Response, UploadFile, File, Form
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, WithJsonSchema
from sqlalchemy.orm import Session
from app.v2.identity.api import _db, authenticated_session, authenticated_mutation
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.http import strong_etag, require_if_match
from app.v2.shared.pagination import page_response
from app.v2.documents.storage import MAX_BYTES, StorageError
from app.v2.shared.idempotency import KEY_PATTERN, idempotency_request, mark_replay
from hashlib import sha256

# C05.1 FE-50: optional Idempotency-Key on report create and document upload (absent = unchanged behaviour).
IdempotencyKey = Header(default=None, alias="Idempotency-Key", pattern=KEY_PATTERN)

router = APIRouter(prefix="/api/v2", tags=["Reports and documents"])

class DraftInput(BaseModel):
    body: str = Field(max_length=100000)

class CreateInput(DraftInput):
    report_type: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")

class AmendmentInput(DraftInput):
    base_version: int = Field(ge=1)
    # C05 D-C05-01 (ADR-047): closed list of amendment reasons.
    reason_code: Literal["CLINICAL_CORRECTION", "ADDENDUM", "TRANSCRIPTION_ERROR"]

class ReasonInput(BaseModel):
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z0-9_]+$")

class ReportInvalidationInput(BaseModel):
    # C05 D-C05-01 (ADR-047): same closed list as encounter and observation invalidation.
    reason_code: Literal["WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD"]

def principal(request, db, authenticated, permission):
    return request.app.state.authorization_service.require(db, authenticated, permission, request_id=request.headers.get("X-Request-ID"))

def output(row, response, service):
    response.headers["ETag"] = strong_etag("report", row.public_id, row.version)
    response.headers["Cache-Control"] = "no-store"
    return {"data": service.summary(row)}

@router.post("/encounters/{public_id}/reports", status_code=201)
def create(public_id: UUID, payload: CreateInput, request: Request, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation), idempotency_key: str | None=IdempotencyKey):
    actor = principal(request, db, auth, "report.manage")
    service = request.app.state.report_service
    idem = idempotency_request("report.create", actor, idempotency_key, scope=(public_id,), payload=payload.model_dump(mode="json"))
    row = service.create(db, actor, encounter_public_id=public_id, **payload.model_dump(), request_id=request.headers.get("X-Request-ID"), idempotency=idem)
    mark_replay(response, idem)
    return output(row, response, service)

@router.get("/reports")
def listing(request: Request, page: int=Query(1, ge=1), page_size: int=Query(25, ge=1, le=100), encounter_public_id: UUID | None=Query(None), status: Literal["DRAFT", "FINAL", "AMENDED", "ENTERED_IN_ERROR"] | None=None, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_session)):
    actor = principal(request, db, auth, "report.read")
    rows, total = request.app.state.report_service.list(db, actor, page=page, page_size=page_size, encounter_public_id=encounter_public_id, status=status, request_id=request.headers.get("X-Request-ID"))
    return page_response(request, rows, page=page, page_size=page_size, total=total)

@router.get("/reports/{public_id}")
def read(public_id: UUID, request: Request, response: Response, version: int | None=Query(None, ge=1), db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_session)):
    actor = principal(request, db, auth, "report.read")
    data = request.app.state.report_service.read(db, actor, public_id, version_no=version, request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"] = strong_etag("report", public_id, data["version"])
    response.headers["Cache-Control"] = "no-store"
    return {"data": data}

def mutation(action, public_id, payload, request, response, db, auth):
    actor = principal(request, db, auth, "report.manage")
    service = request.app.state.report_service
    row = service.mutate(db, actor, public_id=public_id, expected_version=require_if_match(request.headers.get("If-Match"), "report", public_id), action=action, **payload, request_id=request.headers.get("X-Request-ID"))
    return output(row, response, service)

@router.patch("/reports/{public_id}/draft")
def edit(public_id: UUID, payload: DraftInput, request: Request, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation)):
    return mutation("draft", public_id, payload.model_dump(), request, response, db, auth)

@router.post("/reports/{public_id}/finalize")
def finalize(public_id: UUID, request: Request, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation)):
    return mutation("finalize", public_id, {}, request, response, db, auth)

@router.post("/reports/{public_id}/amendments", status_code=201)
def amend(public_id: UUID, payload: AmendmentInput, request: Request, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation)):
    return mutation("amendments", public_id, payload.model_dump(), request, response, db, auth)

@router.post("/reports/{public_id}/entered-in-error")
def invalidate(public_id: UUID, payload: ReportInvalidationInput, request: Request, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation)):
    return mutation("entered-in-error", public_id, payload.model_dump(), request, response, db, auth)

DocumentUploadFile = Annotated[UploadFile, File(), WithJsonSchema({"type": "string", "format": "binary"})]


@router.post("/documents", status_code=201)
async def upload(request: Request, *, target_type: Literal["Patient", "Encounter", "ReportVersion"]=Form(...), target_public_id: UUID=Form(...), kind: Literal["CLINICAL", "ADMINISTRATIVE"]=Form(...), category: str | None=Form(None, max_length=64), file: DocumentUploadFile, response: Response, db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_mutation), idempotency_key: str | None=IdempotencyKey):
    actor = principal(request, db, auth, "document.upload")
    data = await file.read(MAX_BYTES+1)
    if len(data)>MAX_BYTES:
        return JSONResponse(status_code=413, content={"code":"PAYLOAD_TOO_LARGE","message":"Document exceeds the size limit","details":{"max_bytes":MAX_BYTES}})
    # C05.1 FE-50: the fingerprint covers the target, kind, category, file name, declared type and the bytes' SHA-256.
    idem = idempotency_request("document.upload", actor, idempotency_key, scope=(target_type, target_public_id), payload={
        "kind": kind, "category": category, "filename": file.filename, "declared_mime": file.content_type, "sha256": sha256(data).hexdigest()})
    try:
        result = request.app.state.document_service.upload(db, actor, target_type=target_type, target_public_id=target_public_id, kind=kind, category=category, data=data, filename=file.filename, declared_mime=file.content_type, request_id=request.headers.get("X-Request-ID"), idempotency=idem)
    except StorageError:
        return JSONResponse(status_code=415, content={"code":"UNSUPPORTED_MEDIA_TYPE","message":"Document format or storage validation failed","details":{"allowed_types":["application/pdf","image/jpeg","image/png"]}})
    mark_replay(response, idem)
    return {"data": result}

@router.get("/documents/{public_id}/content")
def download(public_id: UUID, request: Request, acknowledge_invalidated: bool=Query(False, description="Explicit historical consultation of an attachment of an ENTERED_IN_ERROR report (Lotto 2 / MB-15)"), db: Session=Depends(_db), auth: AuthenticatedSession=Depends(authenticated_session)):
    actor = principal(request, db, auth, "document.read")
    data, mime, filename = request.app.state.document_service.download(db, actor, public_id, request_id=request.headers.get("X-Request-ID"), acknowledge_invalidated=acknowledge_invalidated)
    return Response(data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control":"private, no-store", "X-Content-Type-Options":"nosniff"})

@router.post("/admin/documents/{public_id}/{action}")
def document_lifecycle(
    public_id: UUID,
    action: Literal["archive", "restore"],
    payload: ReasonInput,
    request: Request,
    response: Response,
    db: Session = Depends(_db),
    auth: AuthenticatedSession = Depends(authenticated_mutation),
):
    actor = principal(request, db, auth, "document.lifecycle.manage")
    result = request.app.state.document_service.change_lifecycle(
        db,
        actor,
        public_id=public_id,
        action=action,
        expected_version=require_if_match(request.headers.get("If-Match"), "document", public_id),
        reason_code=payload.reason_code,
        request_id=request.headers.get("X-Request-ID"),
    )
    response.headers["ETag"] = strong_etag("document", public_id, result["version"])
    return {"data": result}
