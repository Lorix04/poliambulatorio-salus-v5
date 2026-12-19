"""Phase 9 Encounter and CareRelationship HTTP contracts."""

from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import Appointment
from app.v2.authorization.service import Principal
from app.v2.clinical.models import EncounterParticipant
from app.v2.clinical.service import ASSERTION_KINDS
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.service import AuthenticatedSession
from app.v2.organization.models import Location, Patient, StaffMember
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.pagination import PageParams, page_response
from app.v2.shared.idempotency import KEY_PATTERN, idempotency_request, mark_replay

# C05.1 FE-50: optional Idempotency-Key on the clinical create commands (absent = unchanged behaviour).
IdempotencyKey = Header(default=None, alias="Idempotency-Key", pattern=KEY_PATTERN)

router = APIRouter(prefix="/api/v2", tags=["Clinical V2"])

class ReasonInput(BaseModel): reason_code: str = Field(min_length=1, max_length=64)
# C05 D-C05-01 (user decision 2026-12-10, ADR-047): closed clinical reason lists. Free text (possibly clinical or
# identifying) never reaches audit metadata, Encounter.error_reason_code or observation provenance (SEC-F3).
ClinicalInvalidationReason = Literal["WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD"]
ObservationCorrectionReason = Literal["TRANSCRIPTION_ERROR", "MEASUREMENT_ERROR", "UNIT_ERROR"]
# C07 DEC-C07-03: closed list of reasons for creating a manual LONGITUDINAL relationship (revocation reasons are separate).
LongitudinalCreateReason = Literal["CONTINUITY_OF_CARE", "REFERRAL", "COVERAGE", "ADMINISTRATIVE_CORRECTION"]
# C07 final closure (user approval 2026-12-14, C07_DESIGN_DECISIONS.md §2): closed list of MANUAL revocation reasons of a
# LONGITUDINAL relationship (kept in step with LONGITUDINAL_REVOKE_REASONS). Administrative, never clinical; no free text,
# no OTHER. Automatic revocations (booking, check-in, reschedule) keep their internal codes and do not use this model.
LongitudinalRevokeReason = Literal["END_OF_CARE", "PATIENT_REQUEST", "PRACTITIONER_UNAVAILABLE", "CREATED_IN_ERROR",
                                   "DUPLICATE_RELATIONSHIP", "ADMINISTRATIVE_CORRECTION"]
class ClinicalInvalidationInput(BaseModel): reason_code: ClinicalInvalidationReason
class LongitudinalRevokeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason_code: LongitudinalRevokeReason
class LongitudinalInput(BaseModel):
    # C07 final closure (user approval 2026-12-14): explicit activation mode. NOW: the start is the server clock inside the
    # creation transaction (no valid_from in the body). SCHEDULED: valid_from required, with an explicit offset, strictly
    # later than the server clock (checked by the service after the pair lock). Breaking change, documented in
    # api-contracts.md: a body without `activation` is a 422.
    activation: Literal["NOW", "SCHEDULED"]
    patient_public_id: UUID
    practitioner_public_id: UUID
    location_public_id: UUID | None = None
    valid_from: AwareDatetime | None = None
    valid_until: AwareDatetime
    reason_code: LongitudinalCreateReason

    @model_validator(mode="after")
    def _interval(self):
        # C07 (care-relationship-policy.md:41, api-contracts.md C07 section): an empty, inverted or longer-than-365-days
        # interval is a 422 validation error, not a state conflict. For NOW the start is known only to the server, which
        # applies the same checks to it; the service keeps every check as a backstop.
        if self.activation == "NOW":
            if self.valid_from is not None:
                raise ValueError("valid_from must be omitted when activation is NOW")
            return self
        if self.valid_from is None:
            raise ValueError("valid_from is required when activation is SCHEDULED")
        if self.valid_until <= self.valid_from or self.valid_until - self.valid_from > timedelta(days=365):
            raise ValueError("valid_until must follow valid_from by at most 365 days")
        return self

class ParticipantInput(BaseModel):
    staff_public_id: UUID
    task_scope: Literal["VITAL_SIGNS", "CLINICAL_RECORD"]

class ObservationInput(BaseModel):
    clinical_code_public_id: UUID
    value_type: str = Field(pattern="^(QUANTITY|TEXT|BOOLEAN)$")
    value_numeric: Decimal | None = None
    value_text: str | None = Field(default=None, max_length=4000)
    value_boolean: bool | None = None
    unit_code: str | None = Field(default=None, max_length=64)
    reference_low: Decimal | None = None
    reference_high: Decimal | None = None
    effective_at: AwareDatetime | None = None
    status: str = Field(default="FINAL", pattern="^(PRELIMINARY|FINAL)$")

    @model_validator(mode="after")
    def typed_value(self):
        values = {"QUANTITY": self.value_numeric, "TEXT": self.value_text, "BOOLEAN": self.value_boolean}
        if values[self.value_type] is None or sum(value is not None for value in values.values()) != 1:
            raise ValueError("exactly one value matching value_type is required")
        return self

class ObservationCorrectionInput(BaseModel):
    reason_code: ObservationCorrectionReason
    value_type: str = Field(pattern="^(QUANTITY|TEXT|BOOLEAN)$")
    value_numeric: Decimal | None = None
    value_text: str | None = Field(default=None, max_length=4000)
    value_boolean: bool | None = None
    unit_code: str | None = Field(default=None, max_length=64)
    reference_low: Decimal | None = None
    reference_high: Decimal | None = None

    @model_validator(mode="after")
    def typed_value(self):
        values = {"QUANTITY": self.value_numeric, "TEXT": self.value_text, "BOOLEAN": self.value_boolean}
        if values[self.value_type] is None or sum(value is not None for value in values.values()) != 1:
            raise ValueError("exactly one value matching value_type is required")
        return self

class AllergyInput(BaseModel):
    clinical_code_public_id: UUID | None = None
    assertion: str = Field(pattern="^(UNKNOWN|KNOWN_ABSENT|PRESENT)$")
    clinical_status: str = Field(default="ACTIVE", pattern="^(ACTIVE|RESOLVED)$")  # C05 SEC-F7
    note: str | None = Field(default=None, max_length=4000)

class MedicationInput(BaseModel):
    clinical_code_public_id: UUID
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|COMPLETED)$")  # C05 SEC-F7
    dosage_text: str | None = Field(default=None, max_length=4000)
    started_at: AwareDatetime | None = None
    ended_at: AwareDatetime | None = None

class ProblemInput(BaseModel):
    clinical_code_public_id: UUID
    status: str = Field(default="ACTIVE", pattern="^(ACTIVE|RESOLVED)$")  # C05 SEC-F7
    onset_at: AwareDatetime | None = None
    resolved_at: AwareDatetime | None = None
    note: str | None = Field(default=None, max_length=4000)

def _db_principal(request: Request, db: DbSession, authenticated: AuthenticatedSession, permissions: frozenset[str]) -> Principal:
    return request.app.state.authorization_service.require_any(db, authenticated, permissions, request_id=request.headers.get("X-Request-ID"))

def _encounter(row, db: DbSession, principal: Principal):
    """Return the authoritative, access-checked clinical header projection."""
    patient = db.get(Patient, row.patient_id)
    appointment = db.get(Appointment, row.appointment_id)
    location = db.get(Location, row.location_id)
    task_scope = None
    if principal.active_role_code == "NURSE":
        task_scope = db.scalar(
            select(EncounterParticipant.task_scope)
            .join(StaffMember, StaffMember.id == EncounterParticipant.staff_member_id)
            .where(
                EncounterParticipant.encounter_id == row.id,
                EncounterParticipant.status == "ACTIVE",
                StaffMember.user_id == principal.user_id,
            )
            .limit(1)
        )
    return {
        "public_id": str(row.public_id),
        "status": row.status,
        "started_at": row.started_at.isoformat() if row.started_at else None,
        "completed_at": row.completed_at.isoformat() if row.completed_at else None,
        "version": row.version,
        "patient": {
            "public_id": str(patient.public_id),
            "display_name": f"{patient.first_name} {patient.last_name}",
            "date_of_birth": patient.date_of_birth.isoformat(),
        },
        "appointment": {
            "public_id": str(appointment.public_id),
            "service_name": appointment.service_name_snapshot,
            "starts_at": appointment.starts_at.isoformat(),
            "ends_at": appointment.ends_at.isoformat(),
            "status": appointment.status,
        },
        "location": {"name": location.name},
        "task_scope": task_scope,
    }

def _preload_encounter_headers(db: DbSession, rows) -> list:
    """C05.1 review PF-01: load the page's patients, appointments and locations with one query each, so `_encounter`
    finds them in the session identity map instead of issuing three lookups per row. Rows were already authorized.
    The identity map holds weak references: the caller must keep the returned list alive while it projects the page."""
    loaded: list = []
    if not rows:
        return loaded
    for model, ids in ((Patient, {row.patient_id for row in rows}), (Appointment, {row.appointment_id for row in rows}),
                       (Location, {row.location_id for row in rows})):
        loaded.extend(db.scalars(select(model).where(model.id.in_(ids))))
    return loaded

@router.post("/appointments/{appointment_public_id}/check-in")
def check_in(appointment_public_id: UUID, request: Request, response: Response, db: DbSession=Depends(_db), authenticated: AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"appointment.check_in"})); expected=require_if_match(request.headers.get("If-Match"),"appointment",appointment_public_id)
    appointment,encounter=request.app.state.encounter_service.check_in(db,principal,appointment_public_id=appointment_public_id,expected_version=expected,request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("encounter",encounter.public_id,encounter.version)
    return {"data":{"appointment":{"public_id":str(appointment.public_id),"status":appointment.status,"late":request.app.state.appointment_service.late_status(db,appointment),"version":appointment.version},"encounter":_encounter(encounter,db,principal)}}

class CheckInRectificationInput(BaseModel):
    """ADR-044 D1: closed reason list; patient_public_id binds the command to the appointment the operator is looking at."""
    reason_code: Literal["WRONG_APPOINTMENT_SELECTED", "WRONG_PATIENT_IDENTIFIED", "PATIENT_NOT_PRESENT", "DUPLICATE_ARRIVAL_REGISTRATION"]
    patient_public_id: UUID


@router.post("/appointments/{appointment_public_id}/check-in-rectification")
def rectify_check_in(appointment_public_id: UUID, payload: CheckInRectificationInput, request: Request, response: Response, db: DbSession=Depends(_db), authenticated: AuthenticatedSession=Depends(authenticated_mutation)):
    """ADR-044: Reception rectifies a check-in registered by mistake (appointment back to BOOKED, encounter CANCELLED).
    The response is the staff appointment detail; no encounter header or ETag is returned."""
    from app.v2.appointments.api import _detail  # local import: the staff appointment projection lives in appointments
    principal=_db_principal(request,db,authenticated,frozenset({"appointment.check_in"})); expected=require_if_match(request.headers.get("If-Match"),"appointment",appointment_public_id)
    service=request.app.state.encounter_service
    row=service.rectify_check_in(db,principal,appointment_public_id=appointment_public_id,expected_version=expected,patient_public_id=payload.patient_public_id,reason_code=payload.reason_code,request_id=request.headers.get("X-Request-ID"))
    response.headers["ETag"]=strong_etag("appointment",row.public_id,row.version)
    return {"data":_detail(db,row,principal,request.app.state.appointment_service)}

@router.get("/encounters")
def list_encounters(request:Request,page:int=Query(1,ge=1),page_size:int=Query(25,ge=1,le=100),
                    local_date:date|None=Query(None,ge=date(1900,1,1),le=date(2999,12,31),description="C05.1 FE-69: appointment local day (organization timezone); review C051-S1: 1900-01-01..2999-12-31, else 422"),
                    status:list[Literal["PLANNED","IN_PROGRESS","COMPLETED","ENTERED_IN_ERROR"]]|None=Query(None,description="C05.1 FE-69: encounter statuses"),
                    location_public_id:UUID|None=Query(None,description="C05.1 FE-69: narrows to one site, never widens"),
                    order:Literal["created","starts_at","-starts_at"]=Query("created",description="C05.1 FE-69: default unchanged"),
                    db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_session)):
    principal=_db_principal(request,db,authenticated,frozenset({"encounter.manage","clinical.dossier.read"})); rows,total=request.app.state.encounter_service.list(db,principal,page=page,page_size=page_size,local_date=local_date,statuses=tuple(status) if status else None,location_public_id=location_public_id,order=order,timezone_name=request.app.state.settings.organization_timezone,request_id=request.headers.get("X-Request-ID")); headers=_preload_encounter_headers(db,rows); items=[_encounter(x,db,principal) for x in rows]; del headers; return page_response(request,items,page=page,page_size=page_size,total=total)

@router.get("/encounters/{public_id}")
def get_encounter(public_id:UUID,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_session)):
    principal=_db_principal(request,db,authenticated,frozenset({"encounter.manage","clinical.dossier.read"})); row=request.app.state.encounter_service.read(db,principal,public_id,request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("encounter",row.public_id,row.version); return {"data":_encounter(row,db,principal)}

def _transition(name, public_id, request, response, db, authenticated, reason=None):
    # C07 (permission-matrix.md:61, audit-policy.md «Un denial è ACCESS_DENIED», ADR-037): only encounter.manage (DOCTOR, NURSE) passes; a Health Manager is refused by the
    # permission gate, which writes ACCESS_DENIED, instead of passing it and being refused unaudited in the service.
    principal=_db_principal(request,db,authenticated,frozenset({"encounter.manage"})); expected=require_if_match(request.headers.get("If-Match"),"encounter",public_id); service=request.app.state.encounter_service
    result=getattr(service,name)(db,principal,public_id=public_id,expected_version=expected,request_id=request.headers.get("X-Request-ID"),**({"reason_code":reason} if reason else {})); row=result[0] if isinstance(result,tuple) else result; response.headers["ETag"]=strong_etag("encounter",row.public_id,row.version); return {"data":_encounter(row,db,principal)}

@router.post("/encounters/{public_id}/start")
def start(public_id:UUID,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)): return _transition("start",public_id,request,response,db,authenticated)
@router.post("/encounters/{public_id}/complete")
def complete(public_id:UUID,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)): return _transition("complete",public_id,request,response,db,authenticated)
@router.post("/encounters/{public_id}/entered-in-error")
def error(public_id:UUID,payload:ClinicalInvalidationInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)): return _transition("entered_in_error",public_id,request,response,db,authenticated,payload.reason_code)

@router.post("/care-relationships/longitudinal",status_code=201)
def longitudinal(payload:LongitudinalInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"care_relationship.manage"})); row=request.app.state.care_relationship_service.create_longitudinal(db,principal,**payload.model_dump(),request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("care-relationship",row.public_id,row.version); return {"data":{"public_id":str(row.public_id),"scope":row.scope,"status":row.status,"version":row.version}}

@router.post("/care-relationships/{public_id}/revoke")
def revoke_longitudinal(public_id:UUID,payload:LongitudinalRevokeInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"care_relationship.manage"})); row=request.app.state.care_relationship_service.revoke_longitudinal(db,principal,public_id=public_id,expected_version=require_if_match(request.headers.get("If-Match"),"care-relationship",public_id),reason_code=payload.reason_code,request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("care-relationship",row.public_id,row.version); return {"data":{"public_id":str(row.public_id),"scope":row.scope,"status":row.status,"version":row.version}}

@router.get("/patients/{patient_public_id}/dossier")
def dossier(patient_public_id:UUID,request:Request,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_session)):
    principal=_db_principal(request,db,authenticated,frozenset({"clinical.dossier.read"})); return {"data":request.app.state.clinical_record_service.dossier(db,principal,patient_public_id,request_id=request.headers.get("X-Request-ID"))}

@router.get("/encounters/{public_id}/participant-options")
def nurse_participant_options(public_id: UUID, request: Request, pagination: PageParams = Depends(),
                              db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _db_principal(request, db, authenticated, frozenset({"encounter.manage"}))
    items, total = request.app.state.clinical_record_service.nurse_options(
        db, principal, public_id=public_id, page=pagination.page, page_size=pagination.page_size,
        request_id=request.headers.get("X-Request-ID"),
    )
    return page_response(request, items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.get("/encounters/{public_id}/participants")
def list_nurse_participants(public_id: UUID, request: Request, pagination: PageParams = Depends(),
                            db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _db_principal(request, db, authenticated, frozenset({"encounter.manage"}))
    items, total = request.app.state.clinical_record_service.nurse_assignments(
        db, principal, public_id=public_id, page=pagination.page, page_size=pagination.page_size,
        request_id=request.headers.get("X-Request-ID"),
    )
    return page_response(request, items, page=pagination.page, page_size=pagination.page_size, total=total)


@router.post("/encounters/{public_id}/participants",status_code=201)
def assign_participant(public_id:UUID,payload:ParticipantInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation),idempotency_key:str|None=IdempotencyKey):
    principal=_db_principal(request,db,authenticated,frozenset({"encounter.manage"})); idem=idempotency_request("clinical.participant.assign",principal,idempotency_key,scope=(public_id,),payload=payload.model_dump(mode="json")); row=request.app.state.clinical_record_service.assign_nurse(db,principal,encounter_public_id=public_id,**payload.model_dump(),request_id=request.headers.get("X-Request-ID"),idempotency=idem); mark_replay(response,idem); response.headers["ETag"]=strong_etag("encounter-participant",row.public_id,row.version); return {"data":{"public_id":str(row.public_id),"role_code":row.role_code,"task_scope":row.task_scope,"status":row.status,"version":row.version}}

@router.post("/encounter-participants/{public_id}/end")
def end_participant(public_id:UUID,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"encounter.manage"})); row=request.app.state.clinical_record_service.end_participation(db,principal,participant_public_id=public_id,expected_version=require_if_match(request.headers.get("If-Match"),"encounter-participant",public_id),request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("encounter-participant",row.public_id,row.version); return {"data":{"public_id":str(row.public_id),"status":row.status,"version":row.version}}

@router.post("/encounters/{public_id}/observations",status_code=201)
def create_observation(public_id:UUID,payload:ObservationInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation),idempotency_key:str|None=IdempotencyKey):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); idem=idempotency_request("clinical.observation.create",principal,idempotency_key,scope=(public_id,),payload=payload.model_dump(mode="json")); row=request.app.state.clinical_record_service.create_observation(db,principal,encounter_public_id=public_id,**payload.model_dump(),request_id=request.headers.get("X-Request-ID"),idempotency=idem); mark_replay(response,idem); response.headers["ETag"]=strong_etag("observation",row.public_id,row.version); return {"data":request.app.state.clinical_record_service.observation_dict(row,db)}

@router.patch("/observations/{public_id}", status_code=200)
def correct_observation(public_id:UUID,payload:ObservationCorrectionInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); row=request.app.state.clinical_record_service.correct_observation(db,principal,public_id=public_id,expected_version=require_if_match(request.headers.get("If-Match"),"observation",public_id),**payload.model_dump(),request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("observation",row.public_id,row.version); return {"data":request.app.state.clinical_record_service.observation_dict(row,db)}

@router.post("/observations/{public_id}/entered-in-error")
def observation_error(public_id:UUID,payload:ClinicalInvalidationInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation)):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); row=request.app.state.clinical_record_service.enter_observation_in_error(db,principal,public_id=public_id,expected_version=require_if_match(request.headers.get("If-Match"),"observation",public_id),reason_code=payload.reason_code,request_id=request.headers.get("X-Request-ID")); response.headers["ETag"]=strong_etag("observation",row.public_id,row.version); return {"data":request.app.state.clinical_record_service.observation_dict(row,db)}

# C05.2 ADR-048: assertion lifecycle (A verify, B correct, C invalidate, D resolve). Closed lists only: no free text reaches
# the assessment history or audit. The If-Match tag names the target kind; the acting encounter must be IN_PROGRESS.
AssertionKind = Literal["allergies", "problems", "medications"]
ASSERTION_TAGS = {"allergies": "allergy", "problems": "problem", "medications": "medication"}
class AssertionVerificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    method_code: Literal["CLINICAL_HISTORY_REVIEW", "PATIENT_CONFIRMATION", "DOCUMENT_REVIEW"]
    outcome: Literal["CONFIRMED", "REFUTED"]
class AssertionCorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason_code: Literal["TRANSCRIPTION_ERROR"]
    clinical_code_public_id: UUID | None = None
    assertion: Literal["UNKNOWN", "KNOWN_ABSENT", "PRESENT"] | None = None
    note: str | None = Field(default=None, max_length=4000)
    dosage_text: str | None = Field(default=None, max_length=4000)
    onset_at: AwareDatetime | None = None
    started_at: AwareDatetime | None = None
class AssertionInvalidationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reason_code: ClinicalInvalidationReason
class AssertionResolutionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    effective_at: AwareDatetime

def _assess(kind: str, public_id: UUID, encounter_public_id: UUID, operation: str, request: Request, response: Response,
            db: DbSession, authenticated: AuthenticatedSession, **values):
    principal = _db_principal(request, db, authenticated, frozenset({"observation.create"}))
    if kind not in ASSERTION_TAGS:
        raise ResourceNotFoundError()
    expected = require_if_match(request.headers.get("If-Match"), ASSERTION_TAGS[kind], public_id)
    service = request.app.state.clinical_record_service
    target, replacement = service.assess_assertion(db, principal, acting_encounter_public_id=encounter_public_id, kind=kind,
                                                   public_id=public_id, operation=operation, expected_version=expected,
                                                   request_id=request.headers.get("X-Request-ID"), **values)
    response.headers["ETag"] = strong_etag(ASSERTION_TAGS[kind], target.public_id, target.version)
    return {"data": {"target": service.assertion_dict(target, db, viewer_user_id=principal.user_id),
                     "replacement": service.assertion_dict(replacement, db, viewer_user_id=principal.user_id) if replacement is not None else None}}

@router.post("/encounters/{public_id}/assertions/{kind}/{assertion_public_id}/verification")
def verify_assertion(public_id: UUID, kind: str, assertion_public_id: UUID, payload: AssertionVerificationInput, request: Request, response: Response,
                     db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    return _assess(kind, assertion_public_id, public_id, "VERIFY", request, response, db, authenticated, **payload.model_dump())

@router.post("/encounters/{public_id}/assertions/{kind}/{assertion_public_id}/correction")
def correct_assertion(public_id: UUID, kind: str, assertion_public_id: UUID, payload: AssertionCorrectionInput, request: Request, response: Response,
                      db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    values = payload.model_dump()
    reason, code = values.pop("reason_code"), values.pop("clinical_code_public_id")
    # Replace semantics: the replacement carries exactly the kind's content fields sent here; a field of another kind
    # is a validation error, never silently dropped.
    allowed = ASSERTION_KINDS[kind][9] if kind in ASSERTION_KINDS else ()
    foreign = sorted(name for name, value in values.items() if value is not None and name not in allowed)
    if foreign:
        raise RequestValidationError([{"type": "extra_forbidden", "loc": ("body", name), "msg": "Field not allowed for this assertion kind", "input": values[name]} for name in foreign])
    values = {name: values[name] for name in allowed}
    return _assess(kind, assertion_public_id, public_id, "CORRECT", request, response, db, authenticated,
                   reason_code=reason, clinical_code_public_id=code, content=values)

@router.post("/encounters/{public_id}/assertions/{kind}/{assertion_public_id}/entered-in-error")
def invalidate_assertion(public_id: UUID, kind: str, assertion_public_id: UUID, payload: AssertionInvalidationInput, request: Request, response: Response,
                         db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    return _assess(kind, assertion_public_id, public_id, "ENTER_IN_ERROR", request, response, db, authenticated, reason_code=payload.reason_code)

@router.post("/encounters/{public_id}/assertions/{kind}/{assertion_public_id}/resolution")
def resolve_assertion(public_id: UUID, kind: str, assertion_public_id: UUID, payload: AssertionResolutionInput, request: Request, response: Response,
                      db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    return _assess(kind, assertion_public_id, public_id, "RESOLVE", request, response, db, authenticated, effective_at=payload.effective_at)

@router.post("/encounters/{public_id}/allergies",status_code=201)
def create_allergy(public_id:UUID,payload:AllergyInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation),idempotency_key:str|None=IdempotencyKey):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); idem=idempotency_request("clinical.allergy.create",principal,idempotency_key,scope=(public_id,),payload=payload.model_dump(mode="json")); values=payload.model_dump(); code=values.pop("clinical_code_public_id"); row=request.app.state.clinical_record_service.create_assertion(db,principal,kind="allergy",encounter_public_id=public_id,clinical_code_public_id=code,payload=values,request_id=request.headers.get("X-Request-ID"),idempotency=idem); mark_replay(response,idem); return {"data":request.app.state.clinical_record_service.assertion_dict(row,db)}

@router.post("/encounters/{public_id}/medications",status_code=201)
def create_medication(public_id:UUID,payload:MedicationInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation),idempotency_key:str|None=IdempotencyKey):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); idem=idempotency_request("clinical.medication.create",principal,idempotency_key,scope=(public_id,),payload=payload.model_dump(mode="json")); values=payload.model_dump(); code=values.pop("clinical_code_public_id"); row=request.app.state.clinical_record_service.create_assertion(db,principal,kind="medication",encounter_public_id=public_id,clinical_code_public_id=code,payload=values,request_id=request.headers.get("X-Request-ID"),idempotency=idem); mark_replay(response,idem); return {"data":request.app.state.clinical_record_service.assertion_dict(row,db)}

@router.post("/encounters/{public_id}/problems",status_code=201)
def create_problem(public_id:UUID,payload:ProblemInput,request:Request,response:Response,db:DbSession=Depends(_db),authenticated:AuthenticatedSession=Depends(authenticated_mutation),idempotency_key:str|None=IdempotencyKey):
    principal=_db_principal(request,db,authenticated,frozenset({"observation.create"})); idem=idempotency_request("clinical.problem.create",principal,idempotency_key,scope=(public_id,),payload=payload.model_dump(mode="json")); values=payload.model_dump(); code=values.pop("clinical_code_public_id"); row=request.app.state.clinical_record_service.create_assertion(db,principal,kind="problem",encounter_public_id=public_id,clinical_code_public_id=code,payload=values,request_id=request.headers.get("X-Request-ID"),idempotency=idem); mark_replay(response,idem); return {"data":request.app.state.clinical_record_service.assertion_dict(row,db)}
