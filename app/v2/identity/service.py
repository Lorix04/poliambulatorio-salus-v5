"""Transactional Identity application service for Phase 2."""

from __future__ import annotations

import hashlib
import hmac

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, event, select, text, update
from sqlalchemy.orm import Session as DbSession

from app.v2.identity.audit import AuditWriter
from app.v2.identity.delivery import IdentityDelivery
from app.v2.identity.errors import (
    InvalidStateError,
    InvalidTokenError,
    MfaRequiredError,
    PortalAccessUnavailableError,
    RateLimitedError,
    SessionExpiredError,
    SessionRevokedError,
    UnauthenticatedError,
)
from app.v2.identity.models import (
    AuthThrottle,
    Invitation,
    MfaFactor,
    PasswordResetToken,
    Role,
    Session,
    User,
    UserRole,
)
from app.v2.identity.security import (
    EmailPolicyError,
    PasswordService,
    digest_secret,
    hash_auth_throttle,
    issue_secret,
    normalize_email,
    validate_password,
)
from app.v2.shared.clock import Clock


ROLE_CODES = (
    "PATIENT",
    "RECEPTION",
    "DOCTOR",
    "NURSE",
    "HEALTH_MANAGER",
    "AUDITOR",
    "SYSADMIN",
)
STAFF_ROLE_CODES = frozenset(set(ROLE_CODES) - {"PATIENT", "SYSADMIN"})
# identity-policy.md "Throttle autenticazione" / ADR-039: 5 failures per (identifier, client) bucket in 15 minutes.
LOGIN_FAILURE_BUDGET = 5
# C02 / ADR-042 D5 (L3-BL-18): password-recovery requests per account and client, and per account, in 15 minutes.
RECOVERY_BUDGET_PER_CLIENT = 3
RECOVERY_BUDGET_PER_ACCOUNT = 10
RECOVERY_WINDOW = timedelta(minutes=15)
# C02 / ADR-040, ADR-042 D3/D4: roles that always need a second factor, lifetime of a password-only (pending) session.
MFA_REQUIRED_ROLE_CODES = frozenset({"SYSADMIN", "HEALTH_MANAGER", "DOCTOR", "NURSE", "RECEPTION", "AUDITOR"})
PENDING_MFA_LIFETIME = timedelta(minutes=10)
ENROLLABLE_MFA_METHODS = ("TOTP", "WEBAUTHN")


def mfa_state_for(role_code: str, has_active_factor: bool) -> str:
    """SATISFIED (no second factor needed now), CHALLENGE (verify an active factor) or ENROLLMENT (enrol a first one)."""
    if has_active_factor:
        return "CHALLENGE"
    return "ENROLLMENT" if role_code in MFA_REQUIRED_ROLE_CODES else "SATISFIED"
THROTTLE_ATTEMPT_CEILING = 32767  # auth_throttles.attempt_count is SMALLINT; blocked attempts saturate here
THROTTLE_CLEANUP_BATCH = 500
THROTTLE_BLOCKED_CEILING = 2_000_000_000  # auth_throttles.blocked_count is INTEGER


def _utc_iso(instant: datetime) -> str:
    return instant.astimezone(timezone.utc).isoformat()


def _bucket_ref(bucket_hash: bytes, window_started_at: datetime, *, key: bytes) -> str:
    """Keyed, per-window pseudonym of a throttle bucket for audit correlation (ADR-039 §2).

    Activation and summary of the same window share it; different windows never do, so the audit trail cannot be used
    to link one (identifier, client) pair across days (as the daily-rotated source_ip_hash).
    """
    message = b"salus:throttle-bucket-ref:v2|" + bucket_hash + b"|" + _utc_iso(window_started_at).encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def _storable_identifier(identifier: str) -> bool:
    """Control characters (NUL included) can never belong to an account and PostgreSQL rejects NUL in text."""
    return not any(ord(character) < 32 or ord(character) == 127 for character in identifier)


def session_lifetimes(role_code: str) -> tuple[timedelta, timedelta]:
    """(idle, absolute) lifetime of an application session: staff 30 min / 8 h, Patient 60 min / 24 h."""
    staff_capable = role_code != "PATIENT"
    return timedelta(minutes=30 if staff_capable else 60), timedelta(hours=8 if staff_capable else 24)


def account_context(role_code: str) -> str:
    if role_code == "PATIENT":
        return "PATIENT"
    if role_code == "SYSADMIN":
        return "ADMINISTRATION"
    if role_code in STAFF_ROLE_CODES:
        return "STAFF"
    raise UnauthenticatedError()


PATIENT_LINK_NOT_ACTIVE = "PATIENT_LINK_NOT_ACTIVE"


def patient_portal_link_active(db: DbSession, user_id: int, role_code: str) -> bool:
    """C04.1 F34 (ADR-003, IDN-INV-01): a PATIENT role is usable only with an ACTIVE PatientAccountLink of the same user.
    Other roles are not concerned. Plain read (no lock): the transaction-time guard takes the share lock."""
    if role_code != "PATIENT":
        return True
    return bool(db.execute(
        text("SELECT EXISTS (SELECT 1 FROM patient_account_links WHERE user_id=:user_id AND status='ACTIVE')"),
        {"user_id": user_id},
    ).scalar())


@event.listens_for(DbSession, "after_begin")
def _guard_authenticated_transaction(db, transaction, connection) -> None:
    """Lock and revalidate the Session assignment for every protected transaction."""
    binding = db.info.get("salus_authenticated_binding")
    if binding is None or transaction.nested:
        return
    required_permissions = db.info.get("salus_required_permissions")
    if not required_permissions:
        return
    user_id, session_id, assignment_id, role_id, organization_id, location_id, clock = binding
    status = connection.execute(
        text("SELECT status FROM users WHERE id=:user_id FOR SHARE"),
        {"user_id": user_id},
    ).scalar_one_or_none()
    # C04.1 F34: a PATIENT assignment needs an ACTIVE portal link at transaction time too. Lock order users -> link ->
    # sessions, the same as the Reception revocation (link FOR UPDATE, then the sessions).
    portal_ok = True
    if connection.execute(text("SELECT code FROM roles WHERE id=:role_id"), {"role_id": role_id}).scalar() == "PATIENT":
        portal_ok = connection.execute(
            text("SELECT id FROM patient_account_links WHERE user_id=:user_id AND status='ACTIVE' FOR SHARE"),
            {"user_id": user_id},
        ).first() is not None
    valid = connection.execute(
        text(
            "SELECT s.idle_expires_at, s.absolute_expires_at, ur.valid_from, ur.valid_until "
            "FROM sessions s "
            "JOIN user_roles ur ON ur.id=s.active_user_role_id AND ur.user_id=s.user_id "
            "JOIN roles r ON r.id=ur.role_id "
            "JOIN role_permissions rp ON rp.role_id=r.id "
            "JOIN permissions p ON p.id=rp.permission_id "
            "WHERE s.id=:session_id AND s.user_id=:user_id "
            "AND s.active_user_role_id=:assignment_id AND s.revoked_at IS NULL AND s.mfa_state='SATISFIED' "
            "AND ur.is_current AND ur.active AND r.active "
            "AND ur.role_id=:role_id "
            "AND ur.organization_id IS NOT DISTINCT FROM :organization_id "
            "AND ur.location_id IS NOT DISTINCT FROM :location_id "
            "AND p.active AND p.code=ANY(CAST(:permission_codes AS varchar[])) "
            "FOR SHARE OF s, ur, r, rp, p"
        ),
        {
            "session_id": session_id,
            "user_id": user_id,
            "assignment_id": assignment_id,
            "role_id": role_id,
            "organization_id": organization_id,
            "location_id": location_id,
            "permission_codes": sorted(required_permissions),
        },
    ).first()
    # Session/assignment/catalog locks may wait too. Validate time only after
    # all authorization rows are locked, and retain those locks until commit.
    now = clock.now()
    if (
        status != "ACTIVE"
        or not portal_ok
        or valid is None
        or now >= valid.idle_expires_at
        or now >= valid.absolute_expires_at
        or (valid.valid_from is not None and now < valid.valid_from)
        or (valid.valid_until is not None and now >= valid.valid_until)
    ):
        raise SessionRevokedError()


@dataclass(frozen=True, slots=True)
class RoleView:
    user_role_public_id: UUID
    role_code: str
    role_display_name: str


@dataclass(frozen=True, slots=True)
class SessionContext:
    user_public_id: UUID
    email: str
    active_role: RoleView
    account_context: str
    idle_expires_at: datetime
    absolute_expires_at: datetime
    csrf_token: str


@dataclass(frozen=True, slots=True)
class LoginResult:
    context: SessionContext
    raw_session_token: str
    mfa_state: str = "SATISFIED"
    mfa_methods: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AuthenticatedSession:
    session: Session
    user: User
    role: Role
    context: SessionContext
    organization_id: int | None
    location_id: int | None
    # C02.1 (C02-EXT-02): digest of the token THIS request presented. A later locked re-read of the session row refreshes
    # `session` in place, so a rotation committed meanwhile is detected by comparing the row with this value.
    presented_token_digest: bytes


@dataclass(frozen=True, slots=True)
class BootstrapResult:
    raw_token: str | None
    delivered: bool
    reissued: bool


@dataclass(frozen=True, slots=True)
class ProvisionedUserResult:
    user: User
    delivered: bool
    reissued: bool


@dataclass(frozen=True, slots=True)
class _PendingDelivery:
    kind: str
    recipient: str
    token: str
    expires_at: datetime


def _current_role_statement(user_id: int, now: datetime):
    return (
        select(UserRole, Role)
        .join(Role, Role.id == UserRole.role_id)
        .where(
            UserRole.user_id == user_id,
            UserRole.is_current.is_(True),
            UserRole.active.is_(True),
            Role.active.is_(True),
            (UserRole.valid_from.is_(None) | (UserRole.valid_from <= now)),
            (UserRole.valid_until.is_(None) | (UserRole.valid_until > now)),
        )
        .order_by(Role.code, UserRole.public_id)
    )


class IdentityService:
    def __init__(
        self,
        *,
        clock: Clock,
        delivery: IdentityDelivery,
        auth_throttle_hmac_key: bytes,
        password_service: PasswordService | None = None,
        audit_writer: AuditWriter | None = None,
        audit_ip_hmac_key: bytes | None = None,
    ) -> None:
        self.clock = clock
        self.delivery = delivery
        self.auth_throttle_hmac_key = auth_throttle_hmac_key
        self.passwords = password_service or PasswordService()
        if audit_writer is None:
            if audit_ip_hmac_key is None:
                raise ValueError("audit_ip_hmac_key is required")
            audit_writer = AuditWriter(clock, audit_ip_hmac_key=audit_ip_hmac_key)
        self.audit = audit_writer

    def _roles(self, db: DbSession, user_id: int, now: datetime) -> list[tuple[UserRole, Role]]:
        return list(db.execute(_current_role_statement(user_id, now)).tuples())

    def _session_context(
        self,
        session: Session,
        user: User,
        active_link: UserRole,
        role: Role,
        rows: list[tuple[UserRole, Role]],
    ) -> SessionContext:
        return SessionContext(
            user_public_id=user.public_id,
            email=user.email,
            active_role=RoleView(
                active_link.public_id,
                role.code,
                role.display_name,
            ),
            account_context=account_context(role.code),
            idle_expires_at=session.idle_expires_at,
            absolute_expires_at=session.absolute_expires_at,
            csrf_token=session.csrf_token,
        )

    @staticmethod
    def lock_email(db: DbSession, normalized_email: str) -> None:
        # Serialize absent-row creation across Patient redemption and provisioning.
        from hashlib import sha256
        key = int.from_bytes(
            sha256(("salus-email:" + normalized_email).encode()).digest()[:8],
            "big",
            signed=True,
        )
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})

    def _throttle_key(self, identifier: str, client_host: str | None) -> bytes:
        return hash_auth_throttle(
            identifier,
            client_host,
            key=self.auth_throttle_hmac_key,
        )

    def _deliver_after_commit(self, pending: _PendingDelivery) -> bool:
        try:
            self.delivery.deliver(
                kind=pending.kind,
                recipient=pending.recipient,
                token=pending.token,
                expires_at=pending.expires_at,
            )
        except Exception:
            return False
        return True

    def _locked_throttle(
        self, db: DbSession, *, identifier: str, client_host: str | None
    ) -> tuple[bytes, AuthThrottle | None]:
        """Serialize every login attempt of one (identifier, client) bucket and read its state first."""
        bucket_hash = self._throttle_key(identifier, client_host)
        lock_key = int.from_bytes(bucket_hash[:8], "big", signed=True)
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})
        throttle = db.scalar(
            select(AuthThrottle)
            .where(AuthThrottle.bucket_hash == bucket_hash)
            .with_for_update()
        )
        return bucket_hash, throttle

    def _record_failure(
        self,
        db: DbSession,
        *,
        bucket_hash: bytes,
        throttle: AuthThrottle | None,
        client_host: str | None,
        actor_user: User | None,
        request_id: str | None,
        reason: str,
    ) -> bool:
        now = self.clock.now()
        # Opportunistic, bounded cleanup of stale buckets; rows locked by concurrent logins are skipped, never awaited.
        stale = (
            select(AuthThrottle)
            .where(
                AuthThrottle.window_end < now - timedelta(days=1),
                AuthThrottle.bucket_hash != bucket_hash,
            )
            .limit(THROTTLE_CLEANUP_BATCH)
            .with_for_update(skip_locked=True)
        )
        # Two steps on purpose: PostgreSQL may re-evaluate an IN (SELECT ... LIMIT ... SKIP LOCKED) subquery, so a
        # single DELETE is not guaranteed to stay within the batch (observed in the full suite).
        stale_rows = list(db.scalars(stale))
        if stale_rows:
            for stale_row in stale_rows:
                self._summarize_window(db, stale_row)
            db.flush()
            db.execute(delete(AuthThrottle).where(AuthThrottle.bucket_hash.in_([r.bucket_hash for r in stale_rows])))
            for stale_row in stale_rows:
                db.expunge(stale_row)
        if throttle is None:
            throttle = AuthThrottle(
                bucket_hash=bucket_hash,
                attempt_count=1,
                window_started_at=now,
                window_end=now + timedelta(minutes=15),
            )
            db.add(throttle)
        elif throttle.window_end <= now:
            self._summarize_window(db, throttle)  # close the previous window before reusing the bucket
            throttle.attempt_count = 1
            throttle.window_started_at = now
            throttle.window_end = now + timedelta(minutes=15)
            throttle.blocked_count = 0
            throttle.first_blocked_at = None
            throttle.last_blocked_at = None
        else:
            throttle.attempt_count += 1
        self.audit.append(
            db,
            event_code="LOGIN_FAILED",
            outcome="FAILURE",
            actor_user_id=actor_user.id if actor_user else None,
            target_type="User" if actor_user else None,
            target_public_id=actor_user.public_id if actor_user else None,
            request_id=request_id,
            source_ip=client_host,
            metadata={"failure_category": reason},
        )
        if throttle.attempt_count == LOGIN_FAILURE_BUDGET:
            # Individual event for the activation of the rate limit (this request already answers 429).
            self.audit.append(
                db,
                event_code="AUTH_THROTTLE_ACTIVATED",
                outcome="DENIED",
                actor_user_id=actor_user.id if actor_user else None,
                target_type="User" if actor_user else None,
                target_public_id=actor_user.public_id if actor_user else None,
                request_id=request_id,
                source_ip=client_host,
                metadata={
                    "failure_category": "RATE_LIMITED",
                    "blocking_layer": "backend",
                    "bucket_ref": self._bucket_ref(bucket_hash, throttle.window_started_at),
                    "window_started_at": _utc_iso(throttle.window_started_at),
                    "window_end": _utc_iso(throttle.window_end),
                },
            )
        db.flush()
        return throttle.attempt_count >= LOGIN_FAILURE_BUDGET

    def _bucket_ref(self, bucket_hash: bytes, window_started_at: datetime) -> str:
        # Keyed with the audit pseudonymisation key (same purpose as source_ip_hash); throttle key as fallback.
        key = getattr(self.audit, "audit_ip_hmac_key", None) or self.auth_throttle_hmac_key
        return _bucket_ref(bucket_hash, window_started_at, key=key)

    def _summarize_window(self, db: DbSession, throttle: AuthThrottle) -> None:
        """Append one AUTH_THROTTLE_SUMMARY for a closing window that rejected requests (ADR-039 §2)."""
        if not throttle.blocked_count:
            return
        self.audit.append(
            db,
            event_code="AUTH_THROTTLE_SUMMARY",
            outcome="DENIED",
            metadata={
                "failure_category": "RATE_LIMITED",
                "blocking_layer": "backend",
                "bucket_ref": self._bucket_ref(throttle.bucket_hash, throttle.window_started_at),
                "blocked_count": throttle.blocked_count,
                "first_blocked_at": _utc_iso(throttle.first_blocked_at) if throttle.first_blocked_at else None,
                "last_blocked_at": _utc_iso(throttle.last_blocked_at) if throttle.last_blocked_at else None,
                "window_started_at": _utc_iso(throttle.window_started_at),
                "window_end": _utc_iso(throttle.window_end),
            },
        )

    def _record_blocked(
        self,
        db: DbSession,
        *,
        throttle: AuthThrottle,
        identifier: str,
        client_host: str | None,
        request_id: str | None,
    ) -> None:
        """Count a request rejected by an active lockout; it is aggregated, not audited one by one (ADR-039 §2)."""
        del identifier, client_host, request_id  # aggregated: no per-request audit row
        now = self.clock.now()
        if throttle.attempt_count < THROTTLE_ATTEMPT_CEILING:
            throttle.attempt_count += 1
        if throttle.blocked_count < THROTTLE_BLOCKED_CEILING:
            throttle.blocked_count += 1
        if throttle.first_blocked_at is None:
            throttle.first_blocked_at = now
        throttle.last_blocked_at = now
        db.flush()

    def login(
        self,
        db: DbSession,
        *,
        email: str,
        password: str,
        requested_context: str,
        client_host: str | None,
        request_id: str | None,
    ) -> LoginResult:
        try:
            normalized = normalize_email(email)
            lookup = normalized.lookup_key
        except EmailPolicyError:
            lookup = email.strip().casefold()
        failure: Exception | None = None
        result: LoginResult | None = None
        with db.begin():
            # SEC-03 (ADR-039): the bucket is locked and read BEFORE any credential check. While it is over the
            # threshold every attempt - correct password included - gets the generic 429 without password hashing,
            # is aggregated in the bucket (count, first/last) and summarised when the window closes (ADR-039 §2).
            bucket_hash, throttle = self._locked_throttle(db, identifier=lookup, client_host=client_host)
            if (
                throttle is not None
                and throttle.window_end > self.clock.now()
                and throttle.attempt_count >= LOGIN_FAILURE_BUDGET
            ):
                self._record_blocked(
                    db, throttle=throttle, identifier=lookup, client_host=client_host, request_id=request_id
                )
                failure = RateLimitedError()
            else:
                user = (
                    db.scalar(select(User).where(User.normalized_email == lookup).with_for_update())
                    if _storable_identifier(lookup)
                    else None  # review L3-S4: generic counted failure, not a 500
                )
                verified = False
                replacement_hash: str | None = None
                if user is not None and user.password_hash:
                    verified, replacement_hash = self.passwords.verify_and_update(
                        password, user.password_hash
                    )
                if user is None or not user.password_hash:
                    self.passwords.dummy_verify(password)
                if not verified or user is None or user.status != "ACTIVE":
                    limited = self._record_failure(
                        db,
                        bucket_hash=bucket_hash,
                        throttle=throttle,
                        client_host=client_host,
                        actor_user=user,
                        request_id=request_id,
                        reason="INVALID_CREDENTIALS",
                    )
                    failure = RateLimitedError() if limited else UnauthenticatedError()
                else:
                    now = self.clock.now()
                    if replacement_hash is not None:
                        user.password_hash = replacement_hash
                        user.version += 1
                        user.updated_at = now
                    rows = self._roles(db, user.id, now)
                    if len(rows) != 1 or account_context(rows[0][1].code) != requested_context:
                        limited = self._record_failure(
                            db, bucket_hash=bucket_hash, throttle=throttle, client_host=client_host,
                            actor_user=user, request_id=request_id,
                            reason="INVALID_CREDENTIALS",
                        )
                        failure = RateLimitedError() if limited else UnauthenticatedError()
                    else:
                        selected_link, selected_role = rows[0]

                    if failure is None:
                        active_kinds = sorted(set(db.scalars(
                            select(MfaFactor.kind).where(MfaFactor.user_id == user.id, MfaFactor.status == "ACTIVE")
                        )))
                        mfa_state = mfa_state_for(selected_role.code, bool(active_kinds))
                        if mfa_state == "SATISFIED" and not patient_portal_link_active(
                            db, user.id, selected_role.code
                        ):
                            # C04.1 F34: verified password, no ACTIVE link. Neither counted nor reset in the throttle
                            # bucket; a second-factor account is checked when the factor completes the login instead.
                            self.audit.append(
                                db, event_code="LOGIN_FAILED", outcome="DENIED", actor_user_id=user.id,
                                active_role_code=selected_role.code, target_type="User",
                                target_public_id=user.public_id, request_id=request_id, source_ip=client_host,
                                metadata={"reason_code": PATIENT_LINK_NOT_ACTIVE},
                            )
                            failure = PortalAccessUnavailableError()
                    if failure is None:
                        if mfa_state == "SATISFIED":
                            if throttle is not None:
                                self._summarize_window(db, throttle)  # success after an expired window
                            # ADR-042 D5: the bucket is reset only by a complete authentication.
                            db.execute(
                                delete(AuthThrottle).where(
                                    AuthThrottle.bucket_hash == bucket_hash
                                )
                            )
                        raw_token, token_hash = issue_secret()
                        csrf_token, _csrf_hash = issue_secret()
                        idle_delta, absolute_delta = session_lifetimes(selected_role.code)
                        if mfa_state != "SATISFIED":
                            idle_delta = absolute_delta = PENDING_MFA_LIFETIME
                        identity_session = Session(
                            user_id=user.id,
                            active_user_role_id=selected_link.id,
                            token_hash=token_hash,
                            csrf_token=csrf_token,
                            created_at=now,
                            last_seen_at=now,
                            idle_expires_at=now + idle_delta,
                            absolute_expires_at=now + absolute_delta,
                            mfa_state=mfa_state,
                        )
                        db.add(identity_session)
                        db.flush()
                        if mfa_state != "SATISFIED":
                            # review S-03: the correct password of a second-factor account leaves a trace even when
                            # the second factor is never attempted (LOGIN_SUCCESS only follows the second factor)
                            self.audit.append(
                                db, event_code="MFA_CHALLENGE_STARTED", outcome="SUCCESS", actor_user_id=user.id,
                                actor_session_id=identity_session.id, active_role_code=selected_role.code,
                                target_type="User", target_public_id=user.public_id, request_id=request_id,
                                source_ip=client_host, metadata={"reason_code": mfa_state},
                            )
                            methods = (
                                tuple(active_kinds) + ("RECOVERY_CODE",) if mfa_state == "CHALLENGE"
                                else ENROLLABLE_MFA_METHODS
                            )
                            context = self._session_context(identity_session, user, selected_link, selected_role, rows)
                            result = LoginResult(context=context, raw_session_token=raw_token,
                                                 mfa_state=mfa_state, mfa_methods=methods)
                    if failure is None and result is None:
                        self.audit.append(
                            db,
                            event_code="LOGIN_SUCCESS",
                            outcome="SUCCESS",
                            actor_user_id=user.id,
                            actor_session_id=identity_session.id,
                            active_role_code=selected_role.code,
                            target_type="User",
                            target_public_id=user.public_id,
                            request_id=request_id,
                            source_ip=client_host,
                        )
                        context = self._session_context(
                            identity_session,
                            user,
                            selected_link,
                            selected_role,
                            rows,
                        )
                        result = LoginResult(context=context, raw_session_token=raw_token, mfa_state="SATISFIED")
        if failure is not None:
            raise failure
        assert result is not None
        return result

    def mfa_methods_for(self, db: DbSession, authenticated: AuthenticatedSession) -> tuple[str, ...]:
        """Methods offered to a pending session: enrolment choices, or the active factor kinds plus recovery codes."""
        if authenticated.session.mfa_state == "ENROLLMENT":
            return ENROLLABLE_MFA_METHODS
        with db.begin():
            kinds = sorted(set(db.scalars(
                select(MfaFactor.kind).where(
                    MfaFactor.user_id == authenticated.user.id, MfaFactor.status == "ACTIVE"
                )
            )))
        return tuple(kinds) + ("RECOVERY_CODE",)

    def authenticate(
        self, db: DbSession, *, raw_token: str | None, touch: bool, allow_pending: bool = False
    ) -> AuthenticatedSession:
        if not raw_token:
            raise UnauthenticatedError()
        failure: Exception | None = None
        authenticated: AuthenticatedSession | None = None
        with db.begin():
            candidate = db.scalar(
                select(Session)
                .where(Session.token_hash == digest_secret(raw_token))
            )
            if candidate is None:
                raise UnauthenticatedError()
            user = db.get(User, candidate.user_id, with_for_update={"read": True})
            identity_session = db.scalar(
                select(Session)
                .where(
                    Session.id == candidate.id,
                    Session.token_hash == digest_secret(raw_token),
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            if identity_session is None:
                raise UnauthenticatedError()
            if identity_session.revoked_at is not None:
                raise SessionRevokedError()
            now = self.clock.now()
            if now >= identity_session.absolute_expires_at or now >= identity_session.idle_expires_at:
                identity_session.revoked_at = now
                failure = SessionExpiredError()
            else:
                rows = self._roles(db, user.id, now) if user is not None else []
                active = next(
                    (
                        (link, role)
                        for link, role in rows
                        if link.id == identity_session.active_user_role_id
                    ),
                    None,
                )
                portal_closed = (
                    active is not None
                    and identity_session.mfa_state == "SATISFIED"
                    and not patient_portal_link_active(db, user.id, active[1].code)
                )  # C04.1 F34: pending sessions are checked when the second factor completes the login
                if user is None or user.status != "ACTIVE" or len(rows) != 1 or active is None or portal_closed:
                    identity_session.revoked_at = now
                    self.audit.append(
                        db,
                        event_code="SESSION_REVOKED",
                        outcome="SUCCESS",
                        actor_user_id=user.id if user is not None else None,
                        actor_session_id=identity_session.id,
                        target_type="Session",
                        target_public_id=identity_session.public_id,
                        metadata={
                            "reason_code": PATIENT_LINK_NOT_ACTIVE if portal_closed
                            else "ACTIVE_ROLE_NO_LONGER_ELIGIBLE"
                        },
                    )
                    failure = SessionRevokedError()
                else:
                    link, role = active
                    if touch:
                        staff_capable = role.code != "PATIENT"
                        idle_delta = timedelta(minutes=30 if staff_capable else 60)
                        identity_session.last_seen_at = now
                        identity_session.idle_expires_at = min(
                            now + idle_delta, identity_session.absolute_expires_at
                        )
                    context = self._session_context(
                        identity_session,
                        user,
                        link,
                        role,
                        rows,
                    )
                    if identity_session.mfa_state != "SATISFIED" and not allow_pending:
                        # ADR-042 D4: a password-only session reaches nothing but the MFA endpoints and logout.
                        failure = MfaRequiredError()
                    else:
                        authenticated = AuthenticatedSession(
                            identity_session, user, role, context,
                            link.organization_id, link.location_id,
                            digest_secret(raw_token),
                        )
        if failure is not None:
            raise failure
        assert authenticated is not None
        return authenticated

    def end_presented_session(
        self, db: DbSession, *, raw_token: str | None, request_id: str | None, client_host: str | None
    ) -> None:
        """F9 (ADR-042 D8): after a successful login, the session the browser was still presenting is ended.

        The browser replaces the cookie anyway; without this the abandoned session (application or pending MFA) would
        stay usable by whoever copied the old cookie until it expires."""
        if not raw_token:
            return
        with db.begin():
            previous = db.scalar(
                select(Session)
                .where(Session.token_hash == digest_secret(raw_token), Session.revoked_at.is_(None))
                .with_for_update()
            )
            if previous is None:
                return
            previous.revoked_at = self.clock.now()
            self.audit.append(
                db, event_code="SESSION_REVOKED", outcome="SUCCESS", actor_user_id=previous.user_id,
                actor_session_id=previous.id, target_type="Session", target_public_id=previous.public_id,
                request_id=request_id, source_ip=client_host,
                metadata={"reason_code": "NEW_LOGIN", "session_count": 1},
            )

    def logout(
        self,
        db: DbSession,
        *,
        authenticated: AuthenticatedSession,
        request_id: str | None,
        client_host: str | None,
    ) -> None:
        with db.begin():
            identity_session = db.get(Session, authenticated.session.id, with_for_update=True, populate_existing=True)
            # C02.1 (security review C021-SR-06): a logout that authenticated with a pending token the session no longer
            # has (rotated by a completion committed meanwhile) is rejected like any other use of the old cookie.
            if identity_session is None or not hmac.compare_digest(
                identity_session.token_hash, authenticated.presented_token_digest
            ):
                raise UnauthenticatedError()
            identity_session.revoked_at = self.clock.now()
            self.audit.append(
                db,
                event_code="LOGOUT",
                outcome="SUCCESS",
                actor_user_id=authenticated.user.id,
                actor_session_id=identity_session.id,
                active_role_code=authenticated.role.code,
                target_type="Session",
                target_public_id=identity_session.public_id,
                request_id=request_id,
                source_ip=client_host,
            )

    def activate_invitation(
        self, db: DbSession, *, raw_token: str, new_password: str, request_id: str | None
    ) -> None:
        validate_password(new_password)
        with db.begin():
            # C08 RV2-4: the account before its invitation, like the administrative commands that withdraw both (no deadlock).
            found = db.execute(select(Invitation.id, Invitation.user_id).where(Invitation.token_hash == digest_secret(raw_token))).one_or_none()
            if found is None:
                raise InvalidTokenError()
            user = db.get(User, found.user_id, with_for_update=True)
            invitation = db.get(Invitation, found.id, with_for_update=True, populate_existing=True)
            now = self.clock.now()
            if invitation is None or invitation.status != "ISSUED" or invitation.expires_at <= now:
                raise InvalidTokenError()
            if user is None or user.status != "INVITED" or user.password_hash is not None:
                raise InvalidStateError()
            if len(self._roles(db, user.id, now)) != 1:
                raise InvalidStateError()
            user.password_hash = self.passwords.hash(new_password)
            user.status = "ACTIVE"
            user.credential_version += 1
            user.version += 1
            user.updated_at = now
            invitation.status = "USED"
            invitation.used_at = now
            self.audit.append(
                db,
                event_code="INVITATION_USED",
                outcome="SUCCESS",
                actor_user_id=user.id,
                target_type="User",
                target_public_id=user.public_id,
                request_id=request_id,
            )
            self.audit.append(
                db,
                event_code="USER_ACTIVATED",
                outcome="SUCCESS",
                actor_user_id=user.id,
                target_type="User",
                target_public_id=user.public_id,
                request_id=request_id,
            )

    def _recovery_over_budget(self, db: DbSession, *, lookup: str, client_host: str | None,
                              request_id: str | None) -> bool:
        """Count one recovery request in the (account, client) and (account) buckets; True when either is over budget.

        The public answer stays the uniform 202 (no enumeration); an over-budget request simply issues no token.
        The per-client bucket is checked first and a request it refuses never reaches the per-account bucket.
        The first request over a budget is audited (AUTH_THROTTLE_ACTIVATED, blocking_layer RECOVERY)."""
        over = False
        now = self.clock.now()
        # Without a client address (direct service use) the per-client bucket would be the account bucket itself.
        scopes = [(None, RECOVERY_BUDGET_PER_ACCOUNT)]
        if client_host is not None:
            scopes.insert(0, (client_host, RECOVERY_BUDGET_PER_CLIENT))
        for client, budget in scopes:
            bucket = hash_auth_throttle(f"recovery:{lookup}", client, key=self.auth_throttle_hmac_key)
            db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": int.from_bytes(bucket[:8], "big", signed=True)})
            row = db.scalar(select(AuthThrottle).where(AuthThrottle.bucket_hash == bucket).with_for_update())
            if row is None:
                row = AuthThrottle(bucket_hash=bucket, attempt_count=1, window_started_at=now,
                                   window_end=now + RECOVERY_WINDOW)
                db.add(row)
            elif row.window_end <= now:
                row.attempt_count, row.window_started_at, row.window_end = 1, now, now + RECOVERY_WINDOW
            elif row.attempt_count < THROTTLE_ATTEMPT_CEILING:
                row.attempt_count += 1
            if row.attempt_count == budget + 1:
                self.audit.append(
                    db, event_code="AUTH_THROTTLE_ACTIVATED", outcome="DENIED", request_id=request_id,
                    source_ip=client_host,
                    metadata={"failure_category": "RATE_LIMITED", "blocking_layer": "RECOVERY",
                              "reason_code": "PASSWORD_RECOVERY"},
                )
            if row.attempt_count > budget:
                # review S-01: refused here, so the next (per-account) bucket is not charged - one client alone
                # cannot exhaust the account budget and block the owner's recovery from another address
                over = True
                break
        db.flush()
        return over

    def request_password_reset(
        self, db: DbSession, *, email: str, request_id: str | None, client_host: str | None = None
    ) -> bool:
        # Production-like deployments without an approved delivery adapter fail
        # closed before account lookup while preserving the public 202 contract.
        if not getattr(self.delivery, "available", True):
            return False
        try:
            normalized = normalize_email(email)
        except EmailPolicyError:
            return False
        pending: _PendingDelivery | None = None
        with db.begin():
            if self._recovery_over_budget(db, lookup=normalized.lookup_key, client_host=client_host,
                                          request_id=request_id):
                return False
            # C08 RV2-3: locked, so a suspension in progress is seen and its revocation of the open tokens misses none.
            user = db.scalar(
                select(User).where(User.normalized_email == normalized.lookup_key).with_for_update()
            )
            # ADR-042 D7 (F5): only an ACTIVE account can recover its password; an administrator decides the others.
            if user is not None and user.status == "ACTIVE":
                now = self.clock.now()
                db.execute(
                    update(PasswordResetToken)
                    .where(
                        PasswordResetToken.user_id == user.id,
                        PasswordResetToken.status == "ISSUED",
                    )
                    .values(status="REVOKED", revoked_at=now)
                )
                raw_token, token_hash = issue_secret()
                reset = PasswordResetToken(
                    user_id=user.id,
                    token_hash=token_hash,
                    status="ISSUED",
                    created_at=now,
                    expires_at=now + timedelta(minutes=30),
                )
                db.add(reset)
                self.audit.append(
                    db,
                    event_code="PASSWORD_RESET_REQUESTED",
                    outcome="SUCCESS",
                    actor_user_id=user.id,
                    target_type="User",
                    target_public_id=user.public_id,
                    request_id=request_id,
                    metadata={"delivery_channel_kind": "IDENTITY_DELIVERY"},
                )
                pending = _PendingDelivery(
                    kind="password-reset",
                    recipient=user.email,
                    token=raw_token,
                    expires_at=reset.expires_at,
                )
        return pending is not None and self._deliver_after_commit(pending)

    def reset_password(
        self, db: DbSession, *, raw_token: str, new_password: str, request_id: str | None
    ) -> None:
        validate_password(new_password)
        with db.begin():
            # C04.1 review C041-F2-1: lock the account before the token (users -> token), as the password change and the
            # recovery request do; the token is read without a lock, then locked and re-checked under the account lock.
            found = db.execute(
                select(PasswordResetToken.id, PasswordResetToken.user_id)
                .where(PasswordResetToken.token_hash == digest_secret(raw_token))
            ).first()
            if found is None:
                raise InvalidTokenError()
            user = db.get(User, found.user_id, with_for_update=True)
            reset = db.get(PasswordResetToken, found.id, with_for_update=True, populate_existing=True)
            now = self.clock.now()
            if reset is None or reset.status != "ISSUED" or reset.expires_at <= now:
                raise InvalidTokenError()
            if user is None or user.status != "ACTIVE":
                raise InvalidTokenError()  # ADR-042 D7: the account left ACTIVE after the token was issued
            if user.password_hash is None:
                raise InvalidStateError()
            if self.passwords.verify(new_password, user.password_hash):
                raise InvalidStateError()
            user.password_hash = self.passwords.hash(new_password)
            user.credential_version += 1
            user.version += 1
            user.updated_at = now
            reset.status = "USED"
            reset.used_at = now
            revoked = db.execute(
                update(Session)
                .where(Session.user_id == user.id, Session.revoked_at.is_(None))
                .values(revoked_at=now)
            ).rowcount
            self.audit.append(
                db,
                event_code="PASSWORD_RESET_COMPLETED",
                outcome="SUCCESS",
                actor_user_id=user.id,
                target_type="User",
                target_public_id=user.public_id,
                request_id=request_id,
            )
            if revoked:
                self.audit.append(
                    db,
                    event_code="SESSION_REVOKED",
                    outcome="SUCCESS",
                    actor_user_id=user.id,
                    target_type="User",
                    target_public_id=user.public_id,
                    request_id=request_id,
                    metadata={"reason_code": "PASSWORD_RESET", "session_count": revoked},
                )

    def bootstrap_sysadmin(self, db: DbSession, *, email: str) -> BootstrapResult:
        normalized = normalize_email(email)
        reissued = False
        with db.begin():
            db.execute(text("SELECT pg_advisory_xact_lock(79112002)"))
            role = db.scalar(select(Role).where(Role.code == "SYSADMIN", Role.active.is_(True)))
            if role is None:
                raise InvalidStateError("SYSADMIN role reference data is missing")
            assignments = list(
                db.execute(
                    select(UserRole, User)
                .join(User, User.id == UserRole.user_id)
                    .where(
                        UserRole.role_id == role.id,
                        UserRole.is_current.is_(True),
                    )
                    .with_for_update()
                ).tuples()
            )
            now = self.clock.now()
            if any(user.status != "INVITED" for _link, user in assignments):
                raise InvalidStateError("An activated SYSADMIN account already exists")
            if assignments:
                if len(assignments) != 1:
                    raise InvalidStateError("Bootstrap SYSADMIN state is ambiguous")
                link, user = assignments[0]
                if not link.active or user.normalized_email != normalized.lookup_key:
                    raise InvalidStateError("Bootstrap SYSADMIN cannot be safely reissued")
                db.execute(
                    update(Invitation)
                    .where(
                        Invitation.user_id == user.id,
                        Invitation.purpose == "SYSADMIN_BOOTSTRAP",
                        Invitation.status == "ISSUED",
                    )
                    .values(status="REVOKED", revoked_at=now)
                )
                reissued = True
            else:
                if db.scalar(
                    select(User).where(User.normalized_email == normalized.lookup_key)
                ):
                    raise InvalidStateError("User already exists")
                user = User(
                    email=normalized.email,
                    normalized_email=normalized.lookup_key,
                    password_hash=None,
                    status="INVITED",
                    created_at=now,
                    updated_at=now,
                )
                db.add(user)
                db.flush()
                db.add(UserRole(user_id=user.id, role_id=role.id, active=True))
            raw_token, token_hash = issue_secret()
            invitation = Invitation(
                user_id=user.id,
                issuer_user_id=None,
                token_hash=token_hash,
                status="ISSUED",
                purpose="SYSADMIN_BOOTSTRAP",
                source="OPERATOR_CLI",
                reason=("SYSADMIN_REISSUE" if reissued else "FIRST_SYSADMIN"),
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            db.add(invitation)
            if not reissued:
                self.audit.append(
                    db,
                    event_code="USER_CREATED",
                    outcome="SUCCESS",
                    actor_user_id=None,
                    target_type="User",
                    target_public_id=user.public_id,
                    metadata={"reason_code": "FIRST_SYSADMIN"},
                )
            self.audit.append(
                db,
                event_code="INVITATION_CREATED",
                outcome="SUCCESS",
                actor_user_id=None,
                target_type="User",
                target_public_id=user.public_id,
                metadata={
                    "delivery_channel_kind": "OPERATOR_CLI",
                    "reason_code": (
                        "SYSADMIN_REISSUE" if reissued else "FIRST_SYSADMIN"
                    ),
                },
            )
            pending = _PendingDelivery(
                kind="sysadmin-invitation",
                recipient=user.email,
                token=raw_token,
                expires_at=invitation.expires_at,
            )
        delivered = self._deliver_after_commit(pending)
        return BootstrapResult(
            raw_token=raw_token if delivered else None,
            delivered=delivered,
            reissued=reissued,
        )

    def provision_staff_user(
        self,
        db: DbSession,
        *,
        email: str,
        role_code: str,
        organization_id: int,
        location_id: int | None,
        employee_code: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
        actor: AuthenticatedSession,
        request_id: str | None,
    ) -> ProvisionedUserResult:
        """Create an invited staff account and deliver its secret post-commit."""
        if role_code not in STAFF_ROLE_CODES or role_code == "SYSADMIN":
            raise InvalidStateError()
        normalized = normalize_email(email)
        reissued = False
        with db.begin():
            self.lock_email(db, normalized.lookup_key)
            role = db.scalar(
                select(Role).where(Role.code == role_code, Role.active.is_(True))
            )
            if role is None:
                raise InvalidStateError()
            now = self.clock.now()
            user = db.scalar(
                select(User)
                .where(User.normalized_email == normalized.lookup_key)
                .with_for_update()
            )
            if user is None:
                user = User(
                    email=normalized.email,
                    normalized_email=normalized.lookup_key,
                    password_hash=None,
                    status="INVITED",
                    created_at=now,
                    updated_at=now,
                )
                db.add(user)
                db.flush()
                db.add(
                    UserRole(
                        user_id=user.id,
                        role_id=role.id,
                        active=True,
                        organization_id=organization_id,
                        location_id=location_id,
                    )
                )
                supplied_profile = (employee_code, first_name, last_name)
                if any(supplied_profile) and not all(supplied_profile):
                    raise InvalidStateError()
                if all(supplied_profile):
                    from app.v2.organization.models import StaffMember

                    db.add(
                        StaffMember(
                            organization_id=organization_id,
                            user_id=user.id,
                            employee_code=employee_code.strip(),
                            first_name=first_name.strip(),
                            last_name=last_name.strip(),
                            email=normalized.email,
                            status="ACTIVE",
                            created_at=now,
                            updated_at=now,
                        )
                    )
            else:
                link = db.scalar(
                    select(UserRole)
                    .where(UserRole.user_id == user.id, UserRole.role_id == role.id, UserRole.is_current.is_(True))
                    .with_for_update()
                )
                if (
                    user.status != "INVITED"
                    or user.password_hash is not None
                    or link is None
                    or not link.active
                    or link.organization_id != organization_id
                    or link.location_id != location_id
                ):
                    raise InvalidStateError()
                db.execute(
                    update(Invitation)
                    .where(
                        Invitation.user_id == user.id,
                        Invitation.purpose == "STAFF_ACCOUNT",
                        Invitation.status == "ISSUED",
                    )
                    .values(status="REVOKED", revoked_at=now)
                )
                reissued = True
            raw_token, token_hash = issue_secret()
            invitation = Invitation(
                user_id=user.id,
                issuer_user_id=actor.user.id,
                token_hash=token_hash,
                status="ISSUED",
                purpose="STAFF_ACCOUNT",
                source="ADMIN_API",
                reason="STAFF_PROVISIONING",
                created_at=now,
                expires_at=now + timedelta(hours=24),
            )
            db.add(invitation)
            if not reissued:
                self.audit.append(
                    db,
                    event_code="USER_CREATED",
                    outcome="SUCCESS",
                    actor_user_id=actor.user.id,
                    actor_session_id=actor.session.id,
                    active_role_code=actor.role.code,
                    target_type="User",
                    target_public_id=user.public_id,
                    request_id=request_id,
                    metadata={"reason_code": "STAFF_PROVISIONING"},
                )
            self.audit.append(
                db,
                event_code="INVITATION_CREATED",
                outcome="SUCCESS",
                actor_user_id=actor.user.id,
                actor_session_id=actor.session.id,
                active_role_code=actor.role.code,
                target_type="User",
                target_public_id=user.public_id,
                request_id=request_id,
                metadata={"delivery_channel_kind": "IDENTITY_DELIVERY"},
            )
            pending = _PendingDelivery(
                kind="staff-invitation",
                recipient=user.email,
                token=raw_token,
                expires_at=invitation.expires_at,
            )
        return ProvisionedUserResult(
            user=user,
            delivered=self._deliver_after_commit(pending),
            reissued=reissued,
        )
