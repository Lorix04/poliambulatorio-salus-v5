"""Explicit, metadata-only AuditEvent search and bounded export."""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import false, func, select

from app.v2.audit import projection
from app.v2.audit.scope import auditor_scope
from app.v2.identity.errors import ForbiddenError
from app.v2.identity.models import AuditEvent, User

EXPORT_LIMIT = 1000

SECURITY_EVENT_CODES = frozenset(
    {
        "LOGIN_SUCCESS", "LOGIN_FAILED", "LOGOUT", "ROLE_CONTEXT_CHANGED",
        "AUTH_THROTTLE_ACTIVATED", "AUTH_THROTTLE_SUMMARY",
        "MFA_CHALLENGE_STARTED", "MFA_FACTOR_ENROLLED", "MFA_FACTOR_REVOKED", "MFA_CHALLENGE_SUCCEEDED", "MFA_CHALLENGE_FAILED",
        "MFA_RECOVERY_CODE_USED", "MFA_RECOVERY_CODES_REGENERATED", "MFA_FACTORS_RESET", "LOGIN_VERIFIED_ALTERNATIVE",
        "USER_CREATED", "USER_ACTIVATED", "USER_LOCKED", "USER_UNLOCKED",
        "USER_SUSPENDED", "USER_DISABLED", "USER_REENABLED", "SESSION_REVOKED",
        "INVITATION_CREATED", "INVITATION_USED", "PASSWORD_RESET_REQUESTED",
        "PASSWORD_RESET_COMPLETED", "PASSWORD_CHANGED", "PASSWORD_CHANGE_FAILED", "ACCESS_DENIED", "USER_ROLE_ASSIGNED",
        "USER_ROLE_REASSIGNED",
        "AUDIT_QUERY", "AUDIT_EXPORT_CREATED",
    }
)


class AuditQueryService:
    def __init__(self, clock, audit):
        self.clock = clock
        self.audit = audit

    @staticmethod
    def _base(principal, filters):
        columns = (
            AuditEvent.public_id,
            AuditEvent.occurred_at,
            AuditEvent.event_code,
            AuditEvent.outcome,
            User.public_id.label("actor_public_id"),
            AuditEvent.active_role_code,
            AuditEvent.target_type,
            AuditEvent.target_public_id,
            AuditEvent.request_id,
            AuditEvent.metadata_json,
            AuditEvent.schema_version,
        )
        statement = select(*columns).outerjoin(User, User.id == AuditEvent.actor_user_id)
        if principal.has("audit.read"):
            statement = statement.where(auditor_scope(principal))
        elif principal.has("audit.read.security"):
            statement = statement.where(AuditEvent.event_code.in_(SECURITY_EVENT_CODES))
            if principal.organization_id is not None:
                statement = statement.where(auditor_scope(principal))
            # C09: a filter never answers a question about a value the projection withholds.
            if filters.get("target_public_id") is not None:
                statement = statement.where(AuditEvent.target_type.in_(projection.TECHNICAL_TARGETS))
            if filters.get("request_id") is not None and not projection.is_server_request_id(filters["request_id"]):
                statement = statement.where(false())
        else:
            raise ForbiddenError()
        mapping = {
            "event_code": AuditEvent.event_code,
            "active_role_code": AuditEvent.active_role_code,
            "target_type": AuditEvent.target_type,
            "target_public_id": AuditEvent.target_public_id,
            "outcome": AuditEvent.outcome,
            "request_id": AuditEvent.request_id,
        }
        for name, column in mapping.items():
            value = filters.get(name)
            if value is not None:
                statement = statement.where(column == value)
        if filters.get("actor_public_id") is not None:
            statement = statement.where(User.public_id == filters["actor_public_id"])
        if filters.get("occurred_from") is not None:
            statement = statement.where(AuditEvent.occurred_at >= filters["occurred_from"])
        if filters.get("occurred_to") is not None:
            statement = statement.where(AuditEvent.occurred_at < filters["occurred_to"])
        return statement

    @staticmethod
    def _read(db, principal, statement, *, offset, limit):
        """Rows and total of ONE statement, so of one snapshot: an event committed meanwhile is in both or in neither."""
        total = select(func.count()).select_from(statement.subquery()).scalar_subquery()
        rows = db.execute(
            statement.add_columns(total.label("total_matching"))
            .order_by(AuditEvent.occurred_at.desc(), AuditEvent.public_id.desc())
            .offset(offset).limit(limit)
        ).all()
        if rows:
            matching = rows[0].total_matching
        else:
            matching = (db.scalar(select(total)) or 0) if offset else 0      # a page after the last one
        security_only = not principal.has("audit.read")
        return [projection.event(row, security_only=security_only) for row in rows], matching

    def search(self, db, principal, *, page=1, page_size=50, audit_request_id=None, **filters):
        with db.begin():
            items, total = self._read(db, principal, self._base(principal, filters), offset=(page - 1) * page_size, limit=page_size)
            self.audit.append(
                db,
                event_code="AUDIT_QUERY",
                outcome="SUCCESS",
                actor_user_id=principal.user_id,
                actor_session_id=principal.session_id,
                active_role_code=principal.active_role_code,
                request_id=audit_request_id,
            )
        return items, total

    def export(self, db, principal, *, reason_code, audit_request_id=None, **filters):
        if not principal.has("audit.export"):
            raise ForbiddenError()
        with db.begin():
            items, total = self._read(db, principal, self._base(principal, filters), offset=0, limit=EXPORT_LIMIT)
            canonical = json.dumps(items, sort_keys=True, separators=(",", ":")).encode()
            manifest = {
                "format": "SALUS_AUDIT_JSON_V1",
                "created_at": self.clock.now().isoformat(),
                "row_count": len(items),
                # C09: an export that stops at the limit says so (the most recent events are kept).
                "limit": EXPORT_LIMIT,
                "total_matching": total,
                "truncated": total > len(items),
                "sha256": hashlib.sha256(canonical).hexdigest(),
                "filters": {
                    key: value.isoformat() if hasattr(value, "isoformat") else str(value)
                    for key, value in sorted(filters.items())
                    if value is not None
                },
            }
            self.audit.append(
                db,
                event_code="AUDIT_EXPORT_CREATED",
                outcome="SUCCESS",
                actor_user_id=principal.user_id,
                actor_session_id=principal.session_id,
                active_role_code=principal.active_role_code,
                request_id=audit_request_id,
                metadata={"reason_code": reason_code},
            )
        return {"manifest": manifest, "items": items}
