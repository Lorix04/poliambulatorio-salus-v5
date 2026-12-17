"""C05.1 FE-50: idempotent create commands for clinical writes.

Reuses the booking infrastructure (no second table, no second lock scheme): the idempotency_records table (unique
(user_id, endpoint, idempotency_key), migration 0006 + 0025) and the transaction-scoped advisory lock of
SchedulingLockManager. The service owns the transaction: it calls ``claim`` first inside its ``with db.begin()``; a
replay is then re-authorized by the service against the target in the URL (masked 404 when no longer visible), and a
first execution runs the normal authorization before writing. Reviews C051-S3 / DB I-2: because ``claim`` runs first, a
reused key with a different body is refused with 409 IDEMPOTENCY_CONFLICT before any visibility check; this is not an
existence oracle (records are per caller and the target is part of the caller's own fingerprint). ``complete`` runs after
the clinical row and its audit event are flushed, so the record and the clinical write commit or roll back together.

No clinical content is stored: the record keeps the key, a SHA-256 fingerprint of the request, the organization, the
resource type and the resource public id. TTL: ``RETENTION`` (24 h) sets ``expires_at``; a record is never treated as
absent while it exists (a late retry is still deduplicated). Expired records are deleted only by the owner-run
maintenance call ``purge_expired_idempotency_records`` (the runtime role has no DELETE on the table); booking records
are not touched by it. C08 OT-01: the owner-run command ``python -m app.v2.operations.retention`` removes expired operation
tokens and, only when asked, these records (docs/v2/operations-plan.md); no scheduler runs either of them yet.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.v2.appointments.models import IdempotencyRecord, OperationToken
from app.v2.identity.errors import (IdempotencyConflictError, IdempotencyInProgressError, OperationCancelledError, OperationExpiredError,
                                    OperationUnknownError)
from app.v2.scheduling.locks import SchedulingLockManager
from app.v2.shared.lock_wait import same_key_in_progress

RETENTION = timedelta(hours=24)
KEY_PATTERN = r"^[A-Za-z0-9_-]{16,128}$"
# C05.2-final ADR-049: a key with this prefix is a server-issued operation token, always resolved through operation_tokens.
TOKEN_PREFIX = "op_"


def key_digest(key: str) -> bytes:
    return sha256(key.encode("utf-8")).digest()


@dataclass
class IdempotencyRequest:
    """One logical create command. ``replayed`` is set by the service when the stored result is returned.
    ``target`` is the (target_type, target public id) of the path, checked against an operation token's binding."""

    key: str
    fingerprint: bytes
    operation: str
    replayed: bool = False
    target: tuple[str, str] | None = None
    token: OperationToken | None = None

    @property
    def is_token(self) -> bool:
        return self.key.startswith(TOKEN_PREFIX)


def request_fingerprint(operation: str, *, organization_id: int | None, user_id: int, scope: tuple[object, ...], payload: Any) -> bytes:
    """SHA-256 of the operation, tenant, caller, path parameters and canonical body (never stored in clear)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    parts = [operation, str(organization_id), str(user_id), *(str(part) for part in scope), canonical]
    return sha256("\n".join(parts).encode("utf-8")).digest()


class IdempotencyGuard:
    def __init__(self, clock, locks: SchedulingLockManager | None = None) -> None:
        self.clock = clock
        self.locks = locks or SchedulingLockManager()

    def claim(self, db: Session, principal, request: IdempotencyRequest | None, *, resource_type: str) -> UUID | None:
        """Serialize the key; return the stored result public id for a replay, None for a first execution."""
        if request is None:
            return None
        db.connection()                              # begins here: a wait of the authorization guard is not a wait on the key
        with same_key_in_progress():
            return self._claim(db, principal, request, resource_type=resource_type)

    def _claim(self, db: Session, principal, request: IdempotencyRequest, *, resource_type: str) -> UUID | None:
        if request.is_token:
            return self._claim_token(db, principal, request, resource_type=resource_type)
        self.locks.acquire(db, {("idempotency", principal.user_id, request.operation, request.key)})
        record = db.scalar(
            select(IdempotencyRecord)
            .where(
                IdempotencyRecord.user_id == principal.user_id,
                IdempotencyRecord.endpoint == request.operation,
                IdempotencyRecord.idempotency_key == request.key,
            )
            .with_for_update()
        )
        if record is None:
            return None
        if record.request_fingerprint != request.fingerprint or record.organization_id != principal.organization_id:
            raise IdempotencyConflictError()
        if record.status != "COMPLETED" or record.result_public_id is None or record.result_resource_type != resource_type:
            raise IdempotencyInProgressError()
        request.replayed = True
        return record.result_public_id

    def _claim_token(self, db: Session, principal, request: IdempotencyRequest, *, resource_type: str) -> UUID | None:
        """C05.2-final ADR-049: the token row (this caller's only) is locked FOR UPDATE, which serializes concurrent uses of
        the key (two tabs, a late retry). Unknown / other user's / purged -> OPERATION_UNKNOWN; never a first execution."""
        token = db.scalar(select(OperationToken).where(OperationToken.key_digest == key_digest(request.key),
                                                       OperationToken.user_id == principal.user_id).with_for_update())
        if token is None:
            raise OperationUnknownError()
        if (token.organization_id != principal.organization_id or token.operation != request.operation
                or request.target is None or (token.target_type, str(token.target_public_id)) != request.target):
            raise IdempotencyConflictError()
        if token.status == "CANCELLED":
            raise OperationCancelledError()
        if token.status == "CONSUMED":
            if token.request_fingerprint != request.fingerprint:
                raise IdempotencyConflictError()
            if token.result_resource_type != resource_type or token.result_public_id is None:
                raise IdempotencyInProgressError()
            request.replayed = True
            return token.result_public_id
        if self.clock.now() >= token.usable_until:
            raise OperationExpiredError()
        request.token = token
        return None

    def complete(self, db: Session, principal, request: IdempotencyRequest | None, *, resource_type: str, public_id: UUID, response_status: int = 201) -> None:
        if request is None:
            return
        now = self.clock.now()
        if request.is_token:
            # Consumed in the transaction of the clinical row and its audit event: both commit or roll back together.
            token = request.token
            token.status, token.request_fingerprint, token.consumed_at = "CONSUMED", request.fingerprint, now
            token.result_resource_type, token.result_public_id = resource_type, public_id
            db.flush()
            return
        db.add(IdempotencyRecord(
            user_id=principal.user_id,
            organization_id=principal.organization_id,
            endpoint=request.operation,
            idempotency_key=request.key,
            request_fingerprint=request.fingerprint,
            status="COMPLETED",
            result_resource_type=resource_type,
            result_public_id=public_id,
            response_status=response_status,
            created_at=now,
            completed_at=now,
            expires_at=now + RETENTION,
        ))
        db.flush()


def purge_expired_idempotency_records(db: Session, *, now: datetime) -> int:
    """Owner-run maintenance: delete expired clinical records (booking records keep their own unchanged policy)."""
    result = db.execute(delete(IdempotencyRecord).where(IdempotencyRecord.expires_at < now, IdempotencyRecord.result_resource_type.is_not(None)))
    return int(result.rowcount or 0)


def idempotency_request(operation: str, principal, key: str | None, *, scope: tuple[object, ...], payload: Any) -> IdempotencyRequest | None:
    """API helper: None without a key (unchanged legacy behaviour), otherwise the fingerprinted request. The target is
    (target_type, id) for the upload scope and ("Encounter", id) for the encounter-scoped creates (ADR-049 binding)."""
    if key is None:
        return None
    fingerprint = request_fingerprint(operation, organization_id=principal.organization_id, user_id=principal.user_id, scope=scope, payload=payload)
    target = (str(scope[0]), str(scope[1])) if len(scope) == 2 else ("Encounter", str(scope[0]))
    return IdempotencyRequest(key=key, fingerprint=fingerprint, operation=operation, target=target)


def mark_replay(response, request: IdempotencyRequest | None) -> None:
    if request is not None and request.replayed:
        response.headers["Idempotency-Replayed"] = "true"
