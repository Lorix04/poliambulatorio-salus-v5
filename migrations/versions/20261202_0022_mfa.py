"""Multi-factor authentication storage and session MFA state (C02, ADR-042).

- mfa_factors: TOTP (AES-GCM encrypted seed, anti-replay last step) and WebAuthn credentials (id, COSE public key,
  sign count); PENDING / ACTIVE / REVOKED, soft revocation (the runtime role has no DELETE, ADR-041).
- mfa_recovery_codes: single-use codes stored as keyed HMAC.
- mfa_challenges: short-lived single-use WebAuthn challenges.
- sessions.mfa_state (SATISFIED | CHALLENGE | ENROLLMENT, fail-closed default CHALLENGE) and mfa_verified_at.

Every live session is revoked (clean break: sessions created before MFA were password-only). New tables inherit the
owner's default privileges (SELECT, INSERT, UPDATE for the runtime role; no DELETE since 0020).
Downgrade drops the new tables and columns; sessions revoked by the upgrade stay revoked (forward-only effect).
"""
import sqlalchemy as sa
from alembic import op

revision = "20261202_0022"
down_revision = "20261202_0021"
branch_labels = None
depends_on = None


def revoke_live_sessions(connection) -> None:
    connection.execute(sa.text("UPDATE sessions SET revoked_at = now() WHERE revoked_at IS NULL"))


def _entity_columns():
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(as_uuid=True), nullable=False, unique=True),
    ]


def upgrade():
    op.add_column("sessions", sa.Column("mfa_state", sa.String(16), nullable=False, server_default="CHALLENGE"))
    op.add_column("sessions", sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_sessions_mfa_state", "sessions", "mfa_state IN ('SATISFIED','CHALLENGE','ENROLLMENT')")
    revoke_live_sessions(op.get_bind())

    op.create_table(
        "mfa_factors",
        *_entity_columns(),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("label", sa.String(80), nullable=True),
        sa.Column("totp_seed_ciphertext", sa.LargeBinary(), nullable=True),
        sa.Column("totp_last_step", sa.BigInteger(), nullable=True),
        sa.Column("credential_id", sa.LargeBinary(), nullable=True),
        sa.Column("credential_public_key", sa.LargeBinary(), nullable=True),
        sa.Column("sign_count", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("transports", sa.String(120), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("kind IN ('TOTP','WEBAUTHN')", name="ck_mfa_factors_kind"),
        sa.CheckConstraint("status IN ('PENDING','ACTIVE','REVOKED')", name="ck_mfa_factors_status"),
        sa.CheckConstraint("kind <> 'TOTP' OR (totp_seed_ciphertext IS NOT NULL AND credential_id IS NULL)",
                           name="ck_mfa_factors_totp_payload"),
        sa.CheckConstraint("kind <> 'WEBAUTHN' OR (credential_id IS NOT NULL AND credential_public_key IS NOT NULL "
                           "AND totp_seed_ciphertext IS NULL)", name="ck_mfa_factors_webauthn_payload"),
        sa.CheckConstraint("sign_count >= 0", name="ck_mfa_factors_sign_count"),
    )
    op.create_index("ix_mfa_factors_user_status", "mfa_factors", ["user_id", "status"])
    op.create_index("uq_mfa_factors_credential_id", "mfa_factors", ["credential_id"], unique=True,
                    postgresql_where=sa.text("credential_id IS NOT NULL"))
    op.create_index("uq_mfa_factors_one_pending_totp", "mfa_factors", ["user_id"], unique=True,
                    postgresql_where=sa.text("kind = 'TOTP' AND status = 'PENDING'"))

    op.create_table(
        "mfa_recovery_codes",
        *_entity_columns(),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code_hash", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_mfa_recovery_codes_user_hash"),
    )
    op.create_index("ix_mfa_recovery_codes_user_unused", "mfa_recovery_codes", ["user_id", "used_at"])

    op.create_table(
        "mfa_challenges",
        *_entity_columns(),
        sa.Column("session_id", sa.BigInteger(), sa.ForeignKey("sessions.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("challenge", sa.LargeBinary(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("purpose IN ('WEBAUTHN_REGISTRATION','WEBAUTHN_AUTHENTICATION','WEBAUTHN_ALTERNATIVE')",
                           name="ck_mfa_challenges_purpose"),
        sa.CheckConstraint("expires_at > created_at", name="ck_mfa_challenges_expiry"),
    )
    op.create_index("ix_mfa_challenges_session", "mfa_challenges", ["session_id"])
    op.create_index("ix_mfa_challenges_expires_at", "mfa_challenges", ["expires_at"])


def downgrade():
    op.drop_table("mfa_challenges")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("mfa_factors")
    op.drop_constraint("ck_sessions_mfa_state", "sessions", type_="check")
    op.drop_column("sessions", "mfa_verified_at")
    op.drop_column("sessions", "mfa_state")
