"""C04.1 F09: own password change and own sessions, for every role (shared «Sicurezza account» page).

Own account only: the acting user is the authenticated one, never a client-supplied id, so no capability is involved
(the same rule as the MFA factor endpoints). Application sessions only (the pending MFA sessions are refused by the
`authenticated_session` dependency). Lock order: the account row, then the session rows (MfaService._locked_session),
the same order as login, MFA, the administrative status change and the Reception link revocation (which locks the
account row first since the C04.1 review C041-S1); several sessions are always locked in id order. A session revoked
while the request is in flight is answered SESSION_REVOKED (C041-S3/S4).
"""

from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select, text, update
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.errors import (
    CurrentPasswordInvalidError,
    InvalidStateError,
    RateLimitedError,
    ResourceNotFoundError,
    SessionRevokedError,
)
from app.v2.identity.mfa import MFA_FAILURE_BUDGET, MFA_WINDOW, MfaService
from app.v2.identity.models import AuthThrottle, PasswordResetToken, Session, User
from app.v2.identity.security import hash_auth_throttle, issue_secret, validate_password

PASSWORD_CHANGE_BUDGET = MFA_FAILURE_BUDGET  # 5 wrong current passwords per 15 minutes and account, then the session ends
PASSWORD_CHANGE_WINDOW = MFA_WINDOW


@dataclass(frozen=True, slots=True)
class PasswordChanged:
    raw_session_token: str
    revoked_sessions: int


class AccountSecurityService:
    def __init__(self, identity, mfa: MfaService) -> None:
        self.identity = identity
        self.mfa = mfa
        self.clock = identity.clock
        self.audit = identity.audit

    # ----- password ----------------------------------------------------------------------------------------------
    def _bucket(self, db: DbSession, user: User):
        bucket = hash_auth_throttle(f"password-change:{user.public_id}", None, key=self.mfa._throttle_key)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(bucket[:8], "big", signed=True)})
        row = db.scalar(select(AuthThrottle).where(AuthThrottle.bucket_hash == bucket).with_for_update())
        return bucket, row

    def change_password(self, db: DbSession, *, authenticated, current_password: str, new_password: str,
                        client_host: str | None, request_id: str | None) -> PasswordChanged:
        validate_password(new_password)  # policy first: no state is read for a password that can never be accepted
        failure: Exception | None = None
        result: PasswordChanged | None = None
        with db.begin():
            session = self.mfa._locked_session(db, authenticated)
            if session.revoked_at is not None:
                raise SessionRevokedError()  # C041-S3: revoked in flight (not «choose another password»)
            user = db.get(User, authenticated.user.id)
            if user is None or user.status != "ACTIVE" or not user.password_hash:
                raise InvalidStateError()
            self.mfa.require_recent_authentication(session)
            now = self.clock.now()
            bucket, row = self._bucket(db, user)
            if row is not None and row.window_end > now and row.attempt_count >= PASSWORD_CHANGE_BUDGET:
                session.revoked_at = now
                failure = RateLimitedError()
            elif not self.identity.passwords.verify(current_password, user.password_hash):
                failure = self._record_failure(db, bucket=bucket, row=row, session=session, user=user,
                                               client_host=client_host, request_id=request_id)
            elif self.identity.passwords.verify(new_password, user.password_hash):
                failure = InvalidStateError()  # the same password is not a change (as the reset, service.reset_password)
            else:
                user.password_hash = self.identity.passwords.hash(new_password)
                user.credential_version += 1
                user.version += 1
                user.updated_at = now
                db.execute(update(PasswordResetToken).where(
                    PasswordResetToken.user_id == user.id, PasswordResetToken.status == "ISSUED"
                ).values(status="REVOKED"))
                revoked = self.mfa._end_other_sessions(db, user=user, keep=session)
                # the current session continues with a new token and a new CSRF token (session fixation defence)
                raw_token, session.token_hash = issue_secret()
                session.csrf_token, _ = issue_secret()
                session.last_seen_at = now
                if row is not None:
                    db.delete(row)
                self.audit.append(
                    db, event_code="PASSWORD_CHANGED", outcome="SUCCESS", actor_user_id=user.id,
                    actor_session_id=session.id, active_role_code=authenticated.role.code, target_type="User",
                    target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                )
                if revoked:
                    self.audit.append(
                        db, event_code="SESSION_REVOKED", outcome="SUCCESS", actor_user_id=user.id,
                        actor_session_id=session.id, active_role_code=authenticated.role.code, target_type="User",
                        target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                        metadata={"reason_code": "PASSWORD_CHANGED", "session_count": revoked},
                    )
                result = PasswordChanged(raw_token, revoked)
        if failure is not None:
            raise failure
        assert result is not None
        return result

    def _record_failure(self, db, *, bucket, row, session, user, client_host, request_id) -> Exception:
        now = self.clock.now()
        if row is None:
            row = AuthThrottle(bucket_hash=bucket, attempt_count=1, window_started_at=now,
                               window_end=now + PASSWORD_CHANGE_WINDOW)
            db.add(row)
        elif row.window_end <= now:
            row.attempt_count, row.window_started_at, row.window_end = 1, now, now + PASSWORD_CHANGE_WINDOW
            row.blocked_count, row.first_blocked_at, row.last_blocked_at = 0, None, None
        else:
            row.attempt_count += 1
        self.audit.append(
            db, event_code="PASSWORD_CHANGE_FAILED", outcome="FAILURE", actor_user_id=user.id,
            actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
            request_id=request_id, source_ip=client_host, metadata={"reason_code": "CURRENT_PASSWORD_INVALID"},
        )
        db.flush()
        if row.attempt_count >= PASSWORD_CHANGE_BUDGET:
            session.revoked_at = now
            self.audit.append(
                db, event_code="AUTH_THROTTLE_ACTIVATED", outcome="DENIED", actor_user_id=user.id,
                actor_session_id=session.id, target_type="User", target_public_id=user.public_id,
                request_id=request_id, source_ip=client_host,
                metadata={"blocking_layer": "PASSWORD_CHANGE", "reason_code": "PASSWORD_CHANGE_BUDGET"},
            )
            return RateLimitedError()
        return CurrentPasswordInvalidError()

    # ----- sessions ----------------------------------------------------------------------------------------------
    def sessions(self, db: DbSession, *, authenticated) -> list[dict[str, object]]:
        """The account's live sessions: timestamps and a current marker only (no token, CSRF, address or device)."""
        now = self.clock.now()
        with db.begin():
            rows = db.scalars(select(Session).where(
                Session.user_id == authenticated.user.id, Session.revoked_at.is_(None),
                Session.idle_expires_at > now, Session.absolute_expires_at > now,
            ).order_by(Session.created_at.desc(), Session.id.desc())).all()
            return [{
                "public_id": str(row.public_id),
                "created_at": row.created_at.isoformat(),
                "last_seen_at": row.last_seen_at.isoformat(),
                "idle_expires_at": row.idle_expires_at.isoformat(),
                "absolute_expires_at": row.absolute_expires_at.isoformat(),
                "current": row.id == authenticated.session.id,
                "mfa_pending": row.mfa_state != "SATISFIED",
            } for row in rows]

    def revoke_session(self, db: DbSession, *, authenticated, public_id: UUID,
                       client_host: str | None, request_id: str | None) -> None:
        with db.begin():
            current = self.mfa._locked_session(db, authenticated)
            if current.revoked_at is not None:
                raise SessionRevokedError()  # C041-S4
            target = db.scalar(select(Session).where(
                Session.public_id == public_id, Session.user_id == authenticated.user.id,
                Session.revoked_at.is_(None),
            ).with_for_update())
            if target is None:
                raise ResourceNotFoundError()  # another account's session is indistinguishable from a missing one
            if target.id == current.id:
                raise InvalidStateError()  # the current session ends through logout
            target.revoked_at = self.clock.now()
            self.audit.append(
                db, event_code="SESSION_REVOKED", outcome="SUCCESS", actor_user_id=authenticated.user.id,
                actor_session_id=current.id, active_role_code=authenticated.role.code, target_type="Session",
                target_public_id=target.public_id, request_id=request_id, source_ip=client_host,
                metadata={"reason_code": "OWNER_REVOKED", "session_count": 1},
            )

    def revoke_other_sessions(self, db: DbSession, *, authenticated,
                              client_host: str | None, request_id: str | None) -> int:
        with db.begin():
            current = self.mfa._locked_session(db, authenticated)
            if current.revoked_at is not None:
                raise SessionRevokedError()  # C041-S4
            user = db.get(User, authenticated.user.id)
            revoked = self.mfa._end_other_sessions(db, user=user, keep=current)
            if revoked:
                self.audit.append(
                    db, event_code="SESSION_REVOKED", outcome="SUCCESS", actor_user_id=user.id,
                    actor_session_id=current.id, active_role_code=authenticated.role.code, target_type="User",
                    target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                    metadata={"reason_code": "OWNER_REVOKED_OTHERS", "session_count": revoked},
                )
            return revoked
