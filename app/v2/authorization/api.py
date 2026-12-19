"""Protected Identity administration surfaces introduced in Phase 3."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, StrictBool, field_validator
from sqlalchemy import exists, func, or_, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import AuthorizationService, FieldPolicy, Principal
from app.v2.identity.api import _db, authenticated_mutation, authenticated_session
from app.v2.identity.errors import (
    ForbiddenError,
    InvalidStateError,
    LockWaitTimeoutError,
    PreconditionFailedError,
    ReauthenticationRequiredError,
    ResourceNotFoundError,
)
from app.v2.identity.models import Invitation, PasswordResetToken, Role, Session, User, UserRole
from app.v2.identity.service import AuthenticatedSession, STAFF_ROLE_CODES, _current_role_statement
from app.v2.organization.models import Location, Organization, StaffMember
from app.v2.shared.http import require_if_match, strong_etag
from app.v2.shared.lock_wait import nothing_registered
from app.v2.shared.pagination import page_response
from app.v2.shared.scope_denial import record_denial


router = APIRouter(prefix="/api/v2/admin", tags=["Authorization V2"])


class UserStatusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: str
    # C08: a code, like the role reassignment: the value is kept in the audit, where free text would be personal data.
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")


class MfaResetRequest(BaseModel):
    """Assisted recovery of a lost second factor: the administrator records why the factors are reset and attests that
    the account holder's identity was verified out of band."""

    # C02.1 (C02-EXT-01): the out-of-band identity check cannot be verified by the server; the administrator must attest
    # it explicitly (strict `true`), so an MFA_FACTORS_RESET event never exists without that attestation. The docstring
    # above is the public OpenAPI description, hence no internal references there.
    model_config = ConfigDict(extra="forbid")
    reason_code: Literal["DEVICE_LOST", "FACTOR_COMPROMISED"]
    identity_verified: StrictBool

    @field_validator("identity_verified")
    @classmethod
    def _attested(cls, value: bool) -> bool:
        if value is not True:
            raise ValueError("the out-of-band identity check must be attested")
        return value


class UserRoleRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_code: str = Field(min_length=1, max_length=64)
    organization_public_id: UUID | None = None
    location_public_id: UUID | None = None
    reason_code: str = Field(min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$")
    valid_until: AwareDatetime | None = None


def _authorization(request: Request) -> AuthorizationService:
    return request.app.state.authorization_service


def _request_id(request: Request) -> str | None:
    return request.headers.get("X-Request-ID")


def _live_sessions(user_id, now):
    return select(Session).where(Session.user_id == user_id, Session.revoked_at.is_(None),
        Session.idle_expires_at > now, Session.absolute_expires_at > now)


def _invitation_state(db: DbSession, user_id: int, now) -> dict[str, str] | None:
    """C08: the latest staff invitation, so that the administrator sees an expired one; never its secret nor its issuer."""
    row = db.execute(select(Invitation.status, Invitation.expires_at).where(Invitation.user_id == user_id, Invitation.purpose == "STAFF_ACCOUNT")
                     .order_by(Invitation.created_at.desc(), Invitation.id.desc()).limit(1)).first()
    if row is None:
        return None
    return {"status": "EXPIRED" if row.status == "ISSUED" and row.expires_at <= now else row.status, "expires_at": row.expires_at.isoformat()}


def _user_data(user: User, db: DbSession | None = None, include_administration: bool = False, now=None) -> dict[str, object]:
    data = {
        "public_id": str(user.public_id),
        "email": user.email,
        "status": user.status,
        "version": user.version,
        "created_at": user.created_at.isoformat(),
        "updated_at": user.updated_at.isoformat(),
    }
    if not include_administration or db is None:
        return data
    assignment = db.execute(
        select(UserRole, Role, Organization, Location)
        .join(Role, Role.id == UserRole.role_id)
        .outerjoin(Organization, Organization.id == UserRole.organization_id)
        .outerjoin(Location, Location.id == UserRole.location_id)
        .where(UserRole.user_id == user.id, UserRole.is_current.is_(True))
        .limit(1)
    ).first()
    staff = db.scalar(select(StaffMember).where(StaffMember.user_id == user.id))
    active_session_query = _live_sessions(user.id, now)
    last_access_at = db.scalar(
        select(func.max(Session.last_seen_at)).where(
            Session.user_id == user.id
        )
    )
    active_session_count = db.scalar(
        select(func.count()).select_from(active_session_query.subquery())
    ) or 0
    data.update({
        "display_name": f"{staff.first_name} {staff.last_name}" if staff else None,
        "employee_code": staff.employee_code if staff else None,
        "assignment": None if assignment is None else {
            "role_code": assignment[1].code, "role_name": assignment[1].display_name,
            "organization": assignment[2].name if assignment[2] else None,
            "organization_code": assignment[2].code if assignment[2] else None,
            "organization_public_id": str(assignment[2].public_id) if assignment[2] else None,
            "location": assignment[3].name if assignment[3] else None,
            "location_code": assignment[3].code if assignment[3] else None,
            "location_public_id": str(assignment[3].public_id) if assignment[3] else None,
        },
        "last_access_at": last_access_at.isoformat() if last_access_at else None,
        "active_session_count": active_session_count,
    })
    return data


class _UnknownTarget(ResourceNotFoundError):
    """Unknown account or account outside the administrator's scope: the same answer and the same audit record."""


def _require_target_scope(db: DbSession, principal: Principal, user_id: int) -> None:
    """Keep scoped identity administrators inside their active assignment."""

    if principal.organization_id is None:
        return
    statement = select(UserRole.id).where(
        UserRole.user_id == user_id,
        UserRole.is_current.is_(True),
        UserRole.organization_id == principal.organization_id,
    )
    if principal.location_id is not None:
        statement = statement.where(UserRole.location_id == principal.location_id)
    if db.scalar(statement.limit(1)) is None:
        raise _UnknownTarget()


class _SelfTarget(ForbiddenError):
    """An administrator never acts on the own account through the administrative path."""


class _OutsideScope(ForbiddenError):
    """The requested assignment is outside the administrator's own scope."""


@contextmanager
def _administering(request: Request, db: DbSession, authenticated: AuthenticatedSession, target: UUID, permission_code: str,
                   *, self_reason: str = "SELF_TARGET") -> Iterator[None]:
    """``with _administering(...), db.begin():`` around one command on another account (the transaction is the inner block).

    A refusal decided on the target is audited as ACCESS_DENIED (C08; audit-policy.md). Two administrators acting on each
    other hold their own account (authorization guard) and wait for the other's: PostgreSQL ends one transaction with a
    deadlock, entirely rolled back, so its answer is the same «nothing was registered» as an exhausted wait."""
    try:
        yield
    except _SelfTarget:
        _audit_refused_command(request, db, authenticated, target, self_reason, permission_code)
        raise
    except (_UnknownTarget, _OutsideScope):
        _audit_refused_command(request, db, authenticated, target, "OUT_OF_SCOPE", permission_code)
        raise
    except OperationalError as error:
        if getattr(error.orig, "sqlstate", None) == "40P01" and nothing_registered(db):
            raise LockWaitTimeoutError() from error
        raise


def _target_account(db: DbSession, principal: Principal, user_public_id: UUID) -> User:
    """The account to change, locked: never the own one, never one outside the administrator's scope."""
    user = db.scalar(select(User).where(User.public_id == user_public_id).with_for_update())
    if user is None:
        raise _UnknownTarget()
    if user.id == principal.user_id:
        raise _SelfTarget()
    _require_target_scope(db, principal, user.id)
    return user


@router.get("/users")
def list_users(
    request: Request,
    q: str | None = Query(None, max_length=160),
    status: str | None = Query(None, max_length=32),
    role_code: str | None = Query(None, max_length=64),
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    authz = _authorization(request)
    principal = authz.require(db, authenticated, "identity.user.read", request_id=_request_id(request))
    if q or role_code:      # the search belongs to the management of the accounts; a refusal is audited (C09)
        principal = authz.require(db, authenticated, "identity.user.manage", request_id=_request_id(request))
    allowed = FieldPolicy.user_fields(principal)
    statement = select(User)
    if q and (needle := q.strip()):
        pattern = f"%{needle}%"
        staff_match = exists().where(
            StaffMember.user_id == User.id,
            or_(StaffMember.first_name.ilike(pattern), StaffMember.last_name.ilike(pattern), StaffMember.employee_code.ilike(pattern)),
        )
        statement = statement.where(
            or_(User.email.ilike(pattern), staff_match)
        )
    if status:
        statement = statement.where(User.status == status)
    if role_code:
        statement = statement.where(exists().where(UserRole.user_id == User.id, UserRole.is_current.is_(True), UserRole.role_id == Role.id, Role.code == role_code))
    if principal.organization_id is not None:
        scope_match = exists().where(
            UserRole.user_id == User.id,
            UserRole.organization_id == principal.organization_id,
            UserRole.is_current.is_(True),
        )
        if principal.location_id is not None:
            scope_match = scope_match.where(UserRole.location_id == principal.location_id)
        statement = statement.where(scope_match)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    users = db.scalars(
        statement.order_by(User.public_id).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return page_response(
        request,
        [FieldPolicy.project(_user_data(user, db, principal.has("identity.user.manage"), request.app.state.clock.now()), allowed) for user in users],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/users/{user_public_id}")
def get_user(
    user_public_id: UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _authorization(request).require(
        db, authenticated, "identity.user.read", request_id=_request_id(request)
    )
    user = db.scalar(select(User).where(User.public_id == user_public_id))
    if user is None:
        raise ResourceNotFoundError()
    _require_target_scope(db, principal, user.id)
    response.headers["ETag"] = strong_etag("user", user.public_id, user.version)
    manage, now = principal.has("identity.user.manage"), request.app.state.clock.now()
    data = FieldPolicy.project(_user_data(user, db, manage, now), FieldPolicy.user_fields(principal))
    if manage:
        data["invitation"] = _invitation_state(db, user.id, now)
    return {"data": data}


@router.get("/users/{user_public_id}/sessions")
def list_user_sessions(
    user_public_id: UUID,
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    principal = _authorization(request).require(
        db, authenticated, "identity.session.manage", request_id=_request_id(request)
    )
    user = db.scalar(select(User).where(User.public_id == user_public_id))
    if user is None:
        raise ResourceNotFoundError()
    _require_target_scope(db, principal, user.id)
    statement = _live_sessions(user.id, request.app.state.clock.now())
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    sessions = db.scalars(
        statement.order_by(Session.last_seen_at.desc(), Session.public_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return page_response(
        request,
        [{
            "public_id": str(session.public_id),
            "last_seen_at": session.last_seen_at.isoformat(),
            "idle_expires_at": session.idle_expires_at.isoformat(),
            "absolute_expires_at": session.absolute_expires_at.isoformat(),
        } for session in sessions],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.get("/roles")
def list_roles(
    request: Request,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_session),
) -> dict[str, object]:
    _authorization(request).require(
        db, authenticated, "identity.role.read", request_id=_request_id(request)
    )
    statement = select(Role).where(Role.active.is_(True))
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    roles = db.scalars(
        statement.order_by(Role.code, Role.public_id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return page_response(
        request,
        [{"public_id": str(role.public_id), "code": role.code, "display_name": role.display_name} for role in roles],
        page=page,
        page_size=page_size,
        total=total,
    )


@router.patch("/users/{user_public_id}/status")
def change_user_status(
    user_public_id: UUID,
    payload: UserStatusRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    authz = _authorization(request)
    principal = authz.require(db, authenticated, "identity.user.manage", request_id=_request_id(request))
    transitions = {
        "ACTIVE": {"LOCKED", "SUSPENDED", "DISABLED"},
        "LOCKED": {"ACTIVE", "SUSPENDED", "DISABLED"},
        "SUSPENDED": {"ACTIVE", "DISABLED"},
        "INVITED": {"DISABLED"},
    }
    with _administering(request, db, authenticated, user_public_id, "identity.user.manage"), db.begin():
        user = _target_account(db, principal, user_public_id)
        expected_version = require_if_match(
            request.headers.get("If-Match"), "user", user_public_id
        )
        if user.version != expected_version:
            raise PreconditionFailedError()
        if payload.status not in transitions.get(user.status, set()):
            raise InvalidStateError()
        current_roles = list(
            db.execute(_current_role_statement(user.id, request.app.state.clock.now()))
        )
        if payload.status == "ACTIVE" and len(current_roles) != 1:
            raise InvalidStateError()
        unlocked = user.status == "LOCKED" and payload.status == "ACTIVE"
        user.status = payload.status
        user.version += 1
        user.updated_at = request.app.state.clock.now()
        if payload.status in {"LOCKED", "SUSPENDED", "DISABLED"}:
            sessions = db.scalars(
                select(Session).where(Session.user_id == user.id, Session.revoked_at.is_(None)).with_for_update()
            ).all()
            for session in sessions:
                session.revoked_at = user.updated_at
            # ADR-042 D7: a reset token issued before the status change can never be redeemed afterwards.
            db.execute(
                update(PasswordResetToken)
                .where(PasswordResetToken.user_id == user.id, PasswordResetToken.status == "ISSUED")
                .values(status="REVOKED", revoked_at=user.updated_at)
            )
            if payload.status == "DISABLED":  # C08: no invitation stays open for an account that cannot use it
                db.execute(
                    update(Invitation)
                    .where(Invitation.user_id == user.id, Invitation.status == "ISSUED")
                    .values(status="REVOKED", revoked_at=user.updated_at)
                )
            if sessions:  # F8: the revocation itself is audited, like the other revocation paths
                request.app.state.identity_service.audit.append(
                    db, event_code="SESSION_REVOKED", outcome="SUCCESS",
                    actor_user_id=authenticated.user.id, actor_session_id=authenticated.session.id,
                    active_role_code=authenticated.role.code, target_type="User",
                    target_public_id=user.public_id, request_id=_request_id(request),
                    metadata={"reason_code": "STATUS_CHANGE", "session_count": len(sessions)},
                )
        code = {
            "LOCKED": "USER_LOCKED",
            "SUSPENDED": "USER_SUSPENDED",
            "DISABLED": "USER_DISABLED",
            "ACTIVE": "USER_UNLOCKED" if unlocked else "USER_REENABLED",  # state-machines.md, User
        }[payload.status]
        request.app.state.identity_service.audit.append(
            db,
            event_code=code,
            outcome="SUCCESS",
            actor_user_id=authenticated.user.id,
            actor_session_id=authenticated.session.id,
            active_role_code=authenticated.role.code,
            target_type="User",
            target_public_id=user.public_id,
            request_id=_request_id(request),
            metadata={"reason_code": payload.reason_code},
        )
    response.headers["ETag"] = strong_etag("user", user.public_id, user.version)
    return {"data": _user_data(user)}


@router.post("/users/{user_public_id}/roles", status_code=201)
def assign_role(
    user_public_id: UUID,
    payload: UserRoleRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> dict[str, object]:
    principal = _authorization(request).require(
        db, authenticated, "identity.user_role.manage", request_id=_request_id(request)
    )
    with _administering(request, db, authenticated, user_public_id, "identity.user_role.manage"), db.begin():
        user = _target_account(db, principal, user_public_id)
        role = db.scalar(select(Role).where(Role.code == payload.role_code, Role.active.is_(True)))
        if role is None:
            raise ResourceNotFoundError()
        if role.code not in STAFF_ROLE_CODES:
            raise InvalidStateError()
        organization_id = None
        location_id = None
        if payload.organization_public_id is None:
            raise InvalidStateError()
        organization = db.scalar(
            select(Organization).where(
                Organization.public_id == payload.organization_public_id,
                Organization.status == "ACTIVE",
            )
        )
        if organization is None:
            raise ResourceNotFoundError()
        organization_id = organization.id
        if principal.organization_id is not None and principal.organization_id != organization_id:
            raise _OutsideScope()
        if payload.location_public_id is not None:
            location = db.scalar(
                select(Location).where(
                    Location.public_id == payload.location_public_id,
                    Location.organization_id == organization_id,
                    Location.status == "ACTIVE",
                )
            )
            if location is None:
                raise ResourceNotFoundError()
            location_id = location.id
        if principal.location_id is not None and principal.location_id != location_id:
            raise _OutsideScope()
        expected = require_if_match(request.headers.get("If-Match"), "user", user_public_id)
        if user.version != expected:
            raise PreconditionFailedError()
        old = db.scalar(
            select(UserRole)
            .where(UserRole.user_id == user.id, UserRole.is_current.is_(True))
            .with_for_update()
        )
        old_role = db.get(Role, old.role_id) if old else None
        if old is None or old_role.code not in STAFF_ROLE_CODES:
            raise InvalidStateError()
        now = request.app.state.clock.now()
        if payload.valid_until and payload.valid_until <= now:
            raise InvalidStateError()
        old.is_current = False
        old.active = False
        # Close lifecycle without extending an expired period or overwriting scope.
        old.valid_until = min(old.valid_until, now) if old.valid_until else now
        db.flush()
        link = UserRole(
            user_id=user.id, role_id=role.id, active=True, is_current=True,
            organization_id=organization_id, location_id=location_id,
            valid_from=now, valid_until=payload.valid_until,
        )
        db.add(link)
        user.version += 1
        user.updated_at = now
        sessions = db.scalars(
            select(Session)
            .where(Session.user_id == user.id, Session.revoked_at.is_(None))
            .with_for_update()
        ).all()
        for session in sessions:
            session.revoked_at = now
        db.flush()
        request.app.state.identity_service.audit.append(
            db, event_code="USER_ROLE_REASSIGNED", outcome="SUCCESS",
            actor_user_id=authenticated.user.id, actor_session_id=authenticated.session.id,
            active_role_code=authenticated.role.code, target_type="UserRole",
            target_public_id=link.public_id, request_id=_request_id(request),
            metadata={
                "role_code": role.code,
                "reason_code": payload.reason_code,
                "session_count": len(sessions),
            },
        )
    response.status_code = 201
    response.headers["ETag"] = strong_etag("user", user.public_id, user.version)
    return {"data": {"public_id": str(link.public_id), "role_code": role.code}}


@router.post("/users/{user_public_id}/sessions/revoke", status_code=204)
def revoke_user_sessions(
    user_public_id: UUID,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> Response:
    principal = _authorization(request).require(
        db, authenticated, "identity.session.manage", request_id=_request_id(request)
    )
    with _administering(request, db, authenticated, user_public_id, "identity.session.manage"), db.begin():
        user = _target_account(db, principal, user_public_id)
        sessions = db.scalars(
            select(Session)
            .where(Session.user_id == user.id, Session.revoked_at.is_(None))
            .with_for_update()
        ).all()
        now = request.app.state.clock.now()
        for session in sessions:
            session.revoked_at = now
        request.app.state.identity_service.audit.append(
            db, event_code="SESSION_REVOKED", outcome="SUCCESS",
            actor_user_id=authenticated.user.id, actor_session_id=authenticated.session.id,
            active_role_code=authenticated.role.code, target_type="User",
            target_public_id=user.public_id, request_id=_request_id(request),
            metadata={"session_count": len(sessions), "reason_code": "ADMIN_REQUEST"},
        )
    response.status_code = 204
    return response


def _audit_refused_command(request: Request, db: DbSession, authenticated: AuthenticatedSession, target: UUID,
                           reason_code: str, permission_code: str = "identity.user.manage") -> None:
    """C02.1 (security review C021-SR-05; audit-policy.md: a refused privileged action is ACCESS_DENIED). Written in its
    own transaction because the refusal rolls the request's transaction back. Only the requested identifier is stored,
    and an unknown target gives the same record as one outside the administrator's scope (no existence oracle)."""
    record_denial(request.app.state.identity_service.audit, db, SimpleNamespace(user_id=authenticated.user.id, session_id=authenticated.session.id, active_role_code=authenticated.role.code),
                  permission_code=permission_code,
                  target_type="User", target_public_id=target, request_id=_request_id(request), reason_code=reason_code)


@router.post("/users/{user_public_id}/mfa/reset", status_code=204)
def reset_user_mfa(
    user_public_id: UUID,
    payload: MfaResetRequest,
    request: Request,
    response: Response,
    db: DbSession = Depends(_db),
    authenticated: AuthenticatedSession = Depends(authenticated_mutation),
) -> Response:
    """C02 / ADR-042: revoke every second factor, recovery code and session of another account (assisted recovery)."""
    principal = _authorization(request).require(
        db, authenticated, "identity.user.manage", request_id=_request_id(request)
    )
    # C02.1 (C02-EXT-01): the ADMINISTRATOR must have authenticated strongly in the last 10 minutes (ADR-042 D8), checked
    # before the target is looked up so that a stale session learns nothing about it.
    try:
        request.app.state.mfa_service.require_recent_authentication(authenticated.session)
    except ReauthenticationRequiredError:
        _audit_refused_command(request, db, authenticated, user_public_id, "REAUTHENTICATION_REQUIRED")
        raise
    with _administering(request, db, authenticated, user_public_id, "identity.user.manage", self_reason="SELF_RESET"), db.begin():
        # no self-service bypass of the second factor through the administrative path (the own account is refused)
        user = _target_account(db, principal, user_public_id)
        target_role = db.scalar(select(Role.code).join(UserRole, UserRole.role_id == Role.id)
                                .where(UserRole.user_id == user.id, UserRole.is_current.is_(True)))
        session_count = request.app.state.mfa_service.reset_user_factors(db, user=user)
        metadata = {"reason_code": payload.reason_code, "session_count": session_count}
        if target_role is not None:  # C02.1: a reset of a privileged account (e.g. another SYSADMIN) is distinct
            metadata["role_code"] = target_role
        request.app.state.identity_service.audit.append(
            db, event_code="MFA_FACTORS_RESET", outcome="SUCCESS",
            actor_user_id=authenticated.user.id, actor_session_id=authenticated.session.id,
            active_role_code=authenticated.role.code, target_type="User",
            target_public_id=user.public_id, request_id=_request_id(request),
            metadata=metadata,
        )
    response.status_code = 204
    return response
