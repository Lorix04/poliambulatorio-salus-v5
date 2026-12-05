"""SQLAlchemy persistence model owned by the Phase 2 Identity slice."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import Base, EntityBase


class User(EntityBase):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint(
            "status IN ('INVITED','ACTIVE','LOCKED','SUSPENDED','DISABLED')",
            name="ck_users_status",
        ),
        CheckConstraint(
            "(status = 'INVITED' AND password_hash IS NULL) OR "
            "(status IN ('ACTIVE','LOCKED','SUSPENDED') AND password_hash IS NOT NULL) OR "
            "status = 'DISABLED'",
            name="ck_users_password_status",
        ),
        Index("ix_users_status", "status"),
    )

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    normalized_email: Mapped[str] = mapped_column(
        String(320), nullable=False, unique=True
    )
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    credential_version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=text("1")
    )
    version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Role(EntityBase):
    __tablename__ = "roles"

    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class Permission(EntityBase):
    __tablename__ = "permissions"

    code: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class RolePermission(Base):
    __tablename__ = "role_permissions"

    role_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("roles.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    permission_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("permissions.id", ondelete="RESTRICT"),
        primary_key=True,
    )


class UserRole(EntityBase):
    __tablename__ = "user_roles"
    __table_args__ = (
        Index("uq_user_roles_current", "user_id", unique=True, postgresql_where=text("is_current")),
        UniqueConstraint("user_id", "id", name="uq_user_roles_user_id_id"),
        Index("ix_user_roles_user_active", "user_id", "active"),
        Index("ix_user_roles_role", "role_id"),
        ForeignKeyConstraint(
            ["organization_id", "location_id"],
            ["locations.organization_id", "locations.id"],
            name="fk_user_roles_location_scope",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "location_id IS NULL OR organization_id IS NOT NULL",
            name="ck_user_roles_location_requires_org",
        ),
        CheckConstraint(
            "valid_from IS NULL OR valid_until IS NULL OR valid_from < valid_until",
            name="ck_user_roles_valid_period",
        ),
        Index("ix_user_roles_scope", "organization_id", "location_id", "active"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    role_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("roles.id", ondelete="RESTRICT"), nullable=False
    )
    active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    valid_from: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    valid_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    organization_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True
    )
    location_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )


class Session(EntityBase):
    __tablename__ = "sessions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "active_user_role_id"],
            ["user_roles.user_id", "user_roles.id"],
            name="fk_sessions_active_user_role_owner",
            ondelete="RESTRICT",
        ),
        Index("ix_sessions_user_active", "user_id", "revoked_at"),
        Index("ix_sessions_idle_expires_at", "idle_expires_at"),
        CheckConstraint(
            "mfa_state IN ('SATISFIED','CHALLENGE','ENROLLMENT')", name="ck_sessions_mfa_state"
        ),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    active_user_role_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    token_hash: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True
    )
    csrf_token: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    idle_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    absolute_expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # C02 / ADR-042 D4: a password-verified session is not an application session until the required second factor
    # is verified (CHALLENGE) or a first factor is enrolled (ENROLLMENT). Server default is the fail-closed CHALLENGE.
    mfa_state: Mapped[str] = mapped_column(
        String(16), nullable=False, server_default="CHALLENGE"
    )
    mfa_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class MfaFactor(EntityBase):
    """A second authentication factor (C02, ADR-042 D1): TOTP (encrypted seed) or WebAuthn credential."""

    __tablename__ = "mfa_factors"
    __table_args__ = (
        CheckConstraint("kind IN ('TOTP','WEBAUTHN')", name="ck_mfa_factors_kind"),
        CheckConstraint("status IN ('PENDING','ACTIVE','REVOKED')", name="ck_mfa_factors_status"),
        CheckConstraint(
            "kind <> 'TOTP' OR (totp_seed_ciphertext IS NOT NULL AND credential_id IS NULL)",
            name="ck_mfa_factors_totp_payload",
        ),
        CheckConstraint(
            "kind <> 'WEBAUTHN' OR (credential_id IS NOT NULL AND credential_public_key IS NOT NULL "
            "AND totp_seed_ciphertext IS NULL)",
            name="ck_mfa_factors_webauthn_payload",
        ),
        CheckConstraint("sign_count >= 0", name="ck_mfa_factors_sign_count"),
        Index("ix_mfa_factors_user_status", "user_id", "status"),
        Index(
            "uq_mfa_factors_credential_id", "credential_id", unique=True,
            postgresql_where=text("credential_id IS NOT NULL"),
        ),
        Index(
            "uq_mfa_factors_one_pending_totp", "user_id", unique=True,
            postgresql_where=text("kind = 'TOTP' AND status = 'PENDING'"),
        ),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    totp_seed_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    credential_id: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    credential_public_key: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    sign_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default="0")
    transports: Mapped[str | None] = mapped_column(String(120), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class MfaRecoveryCode(EntityBase):
    """Single-use recovery code, stored only as a keyed HMAC (C02, ADR-042 D1)."""

    __tablename__ = "mfa_recovery_codes"
    __table_args__ = (
        UniqueConstraint("user_id", "code_hash", name="uq_mfa_recovery_codes_user_hash"),
        Index("ix_mfa_recovery_codes_user_unused", "user_id", "used_at"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    code_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MfaChallenge(EntityBase):
    """Server-side WebAuthn challenge, single use, short-lived (C02, ADR-042 D1)."""

    __tablename__ = "mfa_challenges"
    __table_args__ = (
        CheckConstraint(
            "purpose IN ('WEBAUTHN_REGISTRATION','WEBAUTHN_AUTHENTICATION','WEBAUTHN_ALTERNATIVE')",
            name="ck_mfa_challenges_purpose",
        ),
        CheckConstraint("expires_at > created_at", name="ck_mfa_challenges_expiry"),
        Index("ix_mfa_challenges_session", "session_id"),
        Index("ix_mfa_challenges_expires_at", "expires_at"),
    )

    session_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sessions.id", ondelete="RESTRICT"), nullable=True
    )
    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    challenge: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Invitation(EntityBase):
    __tablename__ = "invitations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ISSUED','USED','EXPIRED','REVOKED')",
            name="ck_invitations_status",
        ),
        CheckConstraint(
            "issuer_user_id IS NOT NULL OR (source IS NOT NULL AND reason IS NOT NULL)",
            name="ck_invitations_operator_provenance",
        ),
        Index("ix_invitations_user_status", "user_id", "status"),
        Index("ix_invitations_patient_link_status", "patient_account_link_id", "status"),
        Index(
            "uq_invitations_live_patient_link",
            "patient_account_link_id",
            unique=True,
            postgresql_where=text("patient_account_link_id IS NOT NULL AND status = 'ISSUED'"),
        ),
        Index("ix_invitations_expires_at", "expires_at"),
    )

    user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    patient_account_link_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey("patient_account_links.id", ondelete="RESTRICT"),
        nullable=True,
    )
    issuer_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    token_hash: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    purpose: Mapped[str] = mapped_column(String(32), nullable=False)
    source: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PasswordResetToken(EntityBase):
    __tablename__ = "password_reset_tokens"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ISSUED','USED','EXPIRED','REVOKED')",
            name="ck_password_reset_tokens_status",
        ),
        Index("ix_password_reset_tokens_user_status", "user_id", "status"),
        Index("ix_password_reset_tokens_expires_at", "expires_at"),
    )

    user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    token_hash: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class AuthThrottle(EntityBase):
    __tablename__ = "auth_throttles"
    __table_args__ = (
        Index("ix_auth_throttles_window_end", "window_end"),
        CheckConstraint("blocked_count >= 0", name="ck_auth_throttles_blocked_count"),
    )

    bucket_hash: Mapped[bytes] = mapped_column(
        LargeBinary, nullable=False, unique=True
    )
    attempt_count: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    window_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Aggregate of requests rejected while the window was over budget (ADR-039 §2); summarised on window close.
    blocked_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    first_blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(EntityBase):
    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(
            "outcome IN ('SUCCESS','FAILURE','DENIED')",
            name="ck_audit_events_outcome",
        ),
        CheckConstraint(
            "jsonb_typeof(metadata_json) = 'object' AND "
            "metadata_json - ARRAY['reason_code','role_code','failure_category',"
            "'delivery_channel_kind','session_count','permission_code','blocking_layer','bucket_ref',"
            "'blocked_count','first_blocked_at','last_blocked_at','window_started_at','window_end'] = '{}'::jsonb",
            name="ck_audit_events_metadata_allowlist",
        ),
        Index("ix_audit_events_occurred_at", "occurred_at"),
        Index("ix_audit_events_code_occurred", "event_code", "occurred_at"),
        Index(
            "ix_audit_events_actor_user_occurred", "actor_user_id", "occurred_at"
        ),
        Index("ix_audit_events_actor_session", "actor_session_id"),
        Index("ix_audit_events_role_occurred", "active_role_code", "occurred_at"),
        Index("ix_audit_events_target_occurred", "target_type", "target_public_id", "occurred_at"),
        Index("ix_audit_events_outcome_occurred", "outcome", "occurred_at"),
        Index("ix_audit_events_request", "request_id"),
    )

    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    event_code: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    actor_session_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("sessions.id", ondelete="RESTRICT"), nullable=True
    )
    active_role_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    target_public_id: Mapped[UUID | None] = mapped_column(nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source_ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    metadata_json: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    schema_version: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
