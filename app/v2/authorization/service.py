"""Active-role-only authorization and field projection policies."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import ForbiddenError
from app.v2.identity.models import Permission, Role, RolePermission, UserRole
from app.v2.identity.service import AuthenticatedSession
from app.v2.shared.clock import Clock


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: int
    user_public_id: object
    session_id: int
    active_user_role_id: int
    active_role_code: str
    permissions: frozenset[str]
    organization_id: int | None = None
    location_id: int | None = None

    def has(self, permission: str) -> bool:
        return permission in self.permissions

    @property
    def site_scope(self) -> int | None:
        """Site that confines the principal's patient-facing reads and bookings.

        A PATIENT is a person of the organization, never a site worker (migration 0015 treats a site-bound PATIENT role
        as an anomaly): own data stays scoped by organization and by the ACTIVE PatientAccountLink, never by site.
        Staff keep the site of their role. The transaction-time guard still compares the stored UserRole site.
        """
        return None if self.active_role_code == "PATIENT" else self.location_id


class AuthorizationService:
    """Resolve only the Session active role; inactive roles are never unioned."""

    def __init__(self, audit_writer: AuditWriter, clock: Clock) -> None:
        self.audit = audit_writer
        self.clock = clock

    @staticmethod
    def _permission_statement(user_role_id: int | UUID, now):
        target = (
            UserRole.public_id == user_role_id
            if isinstance(user_role_id, UUID)
            else UserRole.id == user_role_id
        )
        return (
            select(Permission.code)
            .join(RolePermission, RolePermission.permission_id == Permission.id)
            .join(UserRole, UserRole.role_id == RolePermission.role_id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                target,
                UserRole.is_current.is_(True),
                UserRole.active.is_(True),
                Role.active.is_(True),
                (UserRole.valid_from.is_(None) | (UserRole.valid_from <= now)),
                (UserRole.valid_until.is_(None) | (now < UserRole.valid_until)),
                Permission.active.is_(True),
            )
            .order_by(Permission.code)
        )

    def capabilities_for_user_role(
        self, db: DbSession, user_role_id: int | UUID
    ) -> frozenset[str]:
        return frozenset(
            db.scalars(self._permission_statement(user_role_id, self.clock.now()))
        )

    def principal(
        self, db: DbSession, authenticated: AuthenticatedSession
    ) -> Principal:
        permissions = self.capabilities_for_user_role(
            db, authenticated.session.active_user_role_id
        )
        active_link = db.get(UserRole, authenticated.session.active_user_role_id)
        return Principal(
            user_id=authenticated.user.id,
            user_public_id=authenticated.user.public_id,
            session_id=authenticated.session.id,
            active_user_role_id=authenticated.session.active_user_role_id,
            active_role_code=authenticated.role.code,
            permissions=permissions,
            organization_id=active_link.organization_id,
            # C04.1 F70: a PATIENT is a person of the organization; a legacy site on the stored role row is not carried
            # into the principal, so no site-filtered path applies to a Patient. The stored row is left unchanged.
            location_id=None if authenticated.role.code == "PATIENT" else active_link.location_id,
        )

    def require(
        self,
        db: DbSession,
        authenticated: AuthenticatedSession,
        permission: str,
        *,
        request_id: str | None = None,
    ) -> Principal:
        denied = False
        with db.begin():
            principal = self.principal(db, authenticated)
            if not principal.has(permission):
                self.audit.append(
                    db,
                    event_code="ACCESS_DENIED",
                    outcome="DENIED",
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session_id,
                    active_role_code=principal.active_role_code,
                    request_id=request_id,
                    metadata={"permission_code": permission},
                )
                denied = True
        if denied:
            raise ForbiddenError()
        db.info["salus_required_permissions"] = frozenset({permission})
        return principal

    def require_any(
        self,
        db: DbSession,
        authenticated: AuthenticatedSession,
        permissions: frozenset[str],
        *,
        request_id: str | None = None,
    ) -> Principal:
        denied = False
        with db.begin():
            principal = self.principal(db, authenticated)
            if not principal.permissions.intersection(permissions):
                self.audit.append(
                    db,
                    event_code="ACCESS_DENIED",
                    outcome="DENIED",
                    actor_user_id=principal.user_id,
                    actor_session_id=principal.session_id,
                    active_role_code=principal.active_role_code,
                    request_id=request_id,
                    metadata={"permission_code": "|".join(sorted(permissions))},
                )
                denied = True
        if denied:
            raise ForbiddenError()
        db.info["salus_required_permissions"] = permissions
        return principal


class FieldPolicy:
    """Explicit allowlisted projections; ORM objects are never serialized wholesale."""

    USER_ADMIN_FIELDS = frozenset(
        {"public_id", "email", "status", "version", "created_at", "updated_at",
         "display_name", "employee_code", "assignment", "last_access_at",
         "active_session_count"}
    )
    USER_AUDIT_FIELDS = frozenset({"public_id", "status"})

    @classmethod
    def user_fields(cls, principal: Principal) -> frozenset[str]:
        if principal.has("identity.user.manage"):
            return cls.USER_ADMIN_FIELDS
        if principal.has("identity.user.read"):
            return cls.USER_AUDIT_FIELDS
        return frozenset()

    @staticmethod
    def project(data: Mapping[str, object], allowed: frozenset[str]) -> dict[str, object]:
        return {key: data[key] for key in allowed if key in data}
