"""C05.2-final EXT-C051-01 / EXT-C052-02 (ADR-049): server-issued operation tokens and server-side reconciliation.

One token = the identity of ONE logical clinical operation, issued BEFORE the mutation and bound to the caller (user,
organization), the operation name and its target. The secret key (``op_`` + 256 random bits, base64url) is returned once
and sent as Idempotency-Key; the database keeps only its SHA-256 digest. ``operation_id`` (public_id) is the handle used to
read the outcome, cancel an unused token or acknowledge a settled one. The token alone grants nothing: every execution and
every status read re-checks the caller's authorization (session, active role, permission, care relationship and scope);
the token, its status and its listing carry no clinical content.

Status (read-only, computed): NOT_EXECUTED (issued, usable, no write holds it) / IN_PROGRESS (a write holds the row lock) /
COMPLETED (consumed; result reference only while the target is still visible to the caller) / NOT_RECONCILABLE (consumed,
target no longer visible) / EXPIRED (unused past usable_until: can never execute) / CANCELLED (can never execute).
A refused write (4xx) rolls back with the token, which stays NOT_EXECUTED: nothing was written (the live response carries
the refusal; the server does not persist failed attempts).

Scope: DOCTOR, the seven protected Doctor creates; NURSE (C06, ADR-049 Rev2) the vital-sign create only. Reception may
reuse the same contract later by adding its role and operations; no permission code is added (each operation keeps its own).
Rev2 (C06): issuance is atomic per (organization, user, operation, target): 409 OPERATION_PENDING while an unsettled token
of the caller exists for them (see issue()).
C08 (OT-01): optional limits per user on the open tokens and on the tokens issued in one hour (429 RATE_LIMITED), OFF unless
configured. They stop only the preparation of a NEW operation: executing, reading, cancelling and acknowledging are never limited.
"""
from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.orm import Session as DbSession

from app.v2.appointments.models import OperationToken
from app.v2.clinical.models import Encounter
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import InvalidStateError, OperationPendingError, RateLimitedError, ReasonNotAllowedError, ResourceNotFoundError
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.idempotency import TOKEN_PREFIX, key_digest
from app.v2.shared.pagination import page_response
from app.v2.shared.scope_denial import deny_role

USABLE = timedelta(hours=12)      # an unused token is refused afterwards (the client limit is the server limit)
RETENTION = timedelta(days=30)    # owner purge after this (C08); a purged op_ key is OPERATION_UNKNOWN, never a write
ISSUING_ROLES = frozenset({"DOCTOR", "NURSE"})
# C06 ADR-049 Rev2 (user decision PD-01): the operations each issuing role may obtain a token for (None = every operation).
# NURSE: the vital-sign create only, the single Nurse write of the UI; its own permission (observation.create) is still
# required below. No permission code is added.
ROLE_OPERATIONS: dict[str, frozenset[str] | None] = {"DOCTOR": None, "NURSE": frozenset({"clinical.observation.create"})}
# operation -> (permission required to issue, target types). The same names as the idempotency operations of the APIs.
OPERATIONS: dict[str, tuple[str, frozenset[str]]] = {
    "clinical.observation.create": ("observation.create", frozenset({"Encounter"})),
    "clinical.allergy.create": ("observation.create", frozenset({"Encounter"})),
    "clinical.medication.create": ("observation.create", frozenset({"Encounter"})),
    "clinical.problem.create": ("observation.create", frozenset({"Encounter"})),
    "clinical.participant.assign": ("encounter.manage", frozenset({"Encounter"})),
    "report.create": ("report.manage", frozenset({"Encounter"})),
    "document.upload": ("document.upload", frozenset({"Encounter", "ReportVersion"})),
}
READ_PERMISSIONS = frozenset(permission for permission, _targets in OPERATIONS.values())

OperationName = Literal["clinical.observation.create", "clinical.allergy.create", "clinical.medication.create", "clinical.problem.create",
                        "clinical.participant.assign", "report.create", "document.upload"]


def issue_lock_key(organization_id, user_id, operation: str, target_type: str, target_public_id) -> int:
    """C06 ADR-049 Rev2: the signed 64-bit key of the transaction-scoped advisory lock that serializes issuance for one
    (organization, user, operation, target) in every application process (stable: SHA-256 of the tuple, first 8 bytes)."""
    digest = hashlib.sha256(f"operation-issue|{organization_id}|{user_id}|{operation}|{target_type}|{target_public_id}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def issuer_lock_key(user_id) -> int:
    """C08 OT-01: serializes every issue of one user, so that two requests on different targets cannot both take the last place."""
    return int.from_bytes(hashlib.sha256(f"operation-issuer|{user_id}".encode()).digest()[:8], "big", signed=True)


class IssueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")  # RV22 OT-04: no mass assignment of state, user or key
    operation: OperationName
    target_type: Literal["Encounter", "ReportVersion"]
    target_public_id: UUID


class OperationTokenService:
    def __init__(self, clock, encounters, documents, *, max_open: int | None = None, max_per_hour: int | None = None) -> None:
        self.clock, self.encounters, self.documents = clock, encounters, documents
        self.max_open, self.max_per_hour = max_open, max_per_hour

    def _within_limits(self, db, principal, now) -> bool:
        """Counted under the per-user lock and in the transaction of the insert."""
        own = select(func.count()).select_from(OperationToken).where(OperationToken.user_id == principal.user_id)
        if self.max_open is not None and db.scalar(own.where(OperationToken.status == "ISSUED", OperationToken.usable_until > now)) >= self.max_open:
            return False
        return self.max_per_hour is None or db.scalar(own.where(OperationToken.created_at > now - timedelta(hours=1))) < self.max_per_hour

    def issue(self, db: DbSession, principal, *, operation: str, target_type: str, target_public_id: UUID,
              request_id: str | None = None) -> tuple[OperationToken, str]:
        permission, targets = OPERATIONS[operation]
        allowed = ROLE_OPERATIONS[principal.active_role_code] if principal.active_role_code in ISSUING_ROLES else frozenset()
        if (allowed is not None and operation not in allowed) or (target_type in targets and not principal.has(permission)):
            # C09: refused by role or grant, before any read: the same 403 and the same record for every target.
            deny_role(self.encounters.audit, db, principal, permission_code=permission, target_type=target_type,
                      target_public_id=target_public_id, request_id=request_id)
        if target_type not in targets:
            raise ReasonNotAllowedError()
        key = TOKEN_PREFIX + secrets.token_urlsafe(32)
        with db.begin():
            # C06 ADR-049 Rev2 (EXT-C052F-01): issuance is atomic per (organization, user, operation, target). The
            # transaction-scoped advisory lock serializes issuers in every application process on this database; under it,
            # an UNSETTLED token of this caller for the same operation and target (issued and still usable, or consumed and
            # not acknowledged) refuses the issue with its opaque ids, so two tabs can never hold two live tokens for one
            # logical operation. No token row is locked here: an in-flight write is never waited for (no deadlock).
            limited = self.max_open is not None or self.max_per_hour is not None
            if limited:                              # always before the tuple lock: one order, no deadlock between two issues
                db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": issuer_lock_key(principal.user_id)})
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"),
                       {"key": issue_lock_key(principal.organization_id, principal.user_id, operation, target_type, target_public_id)})
            now = self.clock.now()
            pending = db.scalars(select(OperationToken.public_id).where(
                OperationToken.user_id == principal.user_id, OperationToken.organization_id == principal.organization_id,
                OperationToken.operation == operation, OperationToken.target_type == target_type,
                OperationToken.target_public_id == target_public_id, OperationToken.retain_until > now,
                or_(and_(OperationToken.status == "ISSUED", OperationToken.usable_until > now),
                    and_(OperationToken.status == "CONSUMED", OperationToken.acknowledged_at.is_(None))),
            ).order_by(OperationToken.created_at, OperationToken.id)).all()
            if pending:
                raise OperationPendingError([str(value) for value in pending])
            if limited and not self._within_limits(db, principal, now):
                raise RateLimitedError()
            # No visibility check of the target here (no existence oracle): the binding is checked at execution, where
            # the normal authorization runs, and the result is shown only while the target is visible (status reads).
            token = OperationToken(user_id=principal.user_id, organization_id=principal.organization_id, operation=operation,
                                   target_type=target_type, target_public_id=target_public_id, key_digest=key_digest(key), status="ISSUED",
                                   created_at=now, usable_until=now + USABLE, retain_until=now + RETENTION)
            db.add(token); db.flush()
        return token, key

    def _own(self, db, principal, operation_id, *, lock=False):
        statement = select(OperationToken).where(OperationToken.public_id == operation_id, OperationToken.user_id == principal.user_id,
                                                 OperationToken.organization_id == principal.organization_id)
        token = db.scalar(statement.with_for_update() if lock else statement)
        if token is None:
            raise ResourceNotFoundError()
        return token

    def _target_visible(self, db, principal, token) -> bool:
        try:
            if token.target_type == "ReportVersion":
                self.documents.target(db, principal, "ReportVersion", token.target_public_id, "CLINICAL", upload=False)
                return True
            return db.scalar(self.encounters._visible_statement(db, principal).where(Encounter.public_id == token.target_public_id)
                             .with_only_columns(Encounter.id)) is not None
        except ResourceNotFoundError:
            return False

    def _status(self, db, principal, token) -> dict[str, object]:
        out: dict[str, object] = {"operation_id": str(token.public_id), "operation": token.operation, "target_type": token.target_type,
                                  "target_public_id": str(token.target_public_id), "created_at": token.created_at.isoformat(),
                                  "usable_until": token.usable_until.isoformat()}
        if token.status == "CANCELLED":
            out["status"] = "CANCELLED"
        elif token.status == "CONSUMED":
            if self._target_visible(db, principal, token):
                out.update(status="COMPLETED", result_resource_type=token.result_resource_type, result_public_id=str(token.result_public_id))
            else:
                out["status"] = "NOT_RECONCILABLE"
        else:
            # A write holding the token row (FOR UPDATE until its commit) makes it IN_PROGRESS; KEY SHARE + SKIP LOCKED never
            # waits and never writes.
            free = db.scalar(select(OperationToken.id).where(OperationToken.id == token.id).with_for_update(key_share=True, skip_locked=True))
            if free is None:
                out["status"] = "IN_PROGRESS"
            else:
                current = db.scalar(select(OperationToken.status).where(OperationToken.id == token.id).execution_options(populate_existing=True))
                out["status"] = "EXPIRED" if current == "ISSUED" and self.clock.now() >= token.usable_until else (
                    "NOT_EXECUTED" if current == "ISSUED" else "IN_PROGRESS")
        return out

    def status(self, db, principal, operation_id: UUID) -> dict[str, object]:
        with db.begin():
            return self._status(db, principal, self._own(db, principal, operation_id))

    def pending(self, db, principal, target_public_id: UUID) -> list[dict[str, object]]:
        """This caller's unsettled operations on one target (not cancelled, not acknowledged, still retained)."""
        with db.begin():
            rows = db.scalars(select(OperationToken).where(
                OperationToken.user_id == principal.user_id, OperationToken.organization_id == principal.organization_id,
                OperationToken.target_public_id == target_public_id, OperationToken.status != "CANCELLED",
                OperationToken.acknowledged_at.is_(None), OperationToken.retain_until > self.clock.now(),
            ).order_by(OperationToken.created_at, OperationToken.id)).all()
            return [self._status(db, principal, row) for row in rows]

    def cancel(self, db, principal, operation_id: UUID) -> dict[str, object]:
        with db.begin():
            token = self._own(db, principal, operation_id, lock=True)  # waits for an in-flight write holding the row
            if token.status != "ISSUED":
                raise InvalidStateError()
            token.status, token.cancelled_at = "CANCELLED", self.clock.now()
            db.flush()
            return self._status(db, principal, token)

    def acknowledge(self, db, principal, operation_id: UUID) -> dict[str, object]:
        with db.begin():
            token = self._own(db, principal, operation_id, lock=True)
            if token.status == "ISSUED" and self.clock.now() < token.usable_until:
                raise InvalidStateError()  # still executable: cancel it instead of hiding it
            if token.acknowledged_at is None:
                token.acknowledged_at = self.clock.now()
                db.flush()
            return self._status(db, principal, token)


router = APIRouter(prefix="/api/v2/operations", tags=["Operation tokens V2"])


def _principal(request: Request, db: DbSession, authenticated: AuthenticatedSession):
    return request.app.state.authorization_service.require_any(db, authenticated, READ_PERMISSIONS, request_id=request.headers.get("X-Request-ID"))


@router.post("", status_code=201)
def issue(payload: IssueInput, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated)
    service = request.app.state.operation_token_service
    token, key = service.issue(db, principal, operation=payload.operation, target_type=payload.target_type, target_public_id=payload.target_public_id,
                               request_id=request.headers.get("X-Request-ID"))
    return {"data": {"operation_id": str(token.public_id), "key": key, "operation": token.operation, "target_type": token.target_type,
                     "target_public_id": str(token.target_public_id), "status": "NOT_EXECUTED", "created_at": token.created_at.isoformat(),
                     "usable_until": token.usable_until.isoformat()}}


@router.get("")
def pending(request: Request, target_public_id: UUID = Query(...), db: DbSession = Depends(_db),
            authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _principal(request, db, authenticated)
    items = request.app.state.operation_token_service.pending(db, principal, target_public_id)
    return page_response(request, items, page=1, page_size=max(len(items), 1), total=len(items))


@router.get("/{operation_id}")
def status(operation_id: UUID, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_session)):
    principal = _principal(request, db, authenticated)
    return {"data": request.app.state.operation_token_service.status(db, principal, operation_id)}


@router.post("/{operation_id}/cancel")
def cancel(operation_id: UUID, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated)
    return {"data": request.app.state.operation_token_service.cancel(db, principal, operation_id)}


@router.post("/{operation_id}/acknowledge")
def acknowledge(operation_id: UUID, request: Request, db: DbSession = Depends(_db), authenticated: AuthenticatedSession = Depends(authenticated_mutation)):
    principal = _principal(request, db, authenticated)
    return {"data": request.app.state.operation_token_service.acknowledge(db, principal, operation_id)}
