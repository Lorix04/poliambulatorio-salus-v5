"""Create the Phase 2 Identity and synchronous audit foundation.

Revision ID: 20260827_0002
Revises: 20260824_0001
Create Date: 2026-08-27

Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260827_0002"
down_revision: str | None = "20260824_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


CORE_ROLES = (
    ("00000000-0000-4000-8000-000000000001", "PATIENT", "Paziente"),
    ("00000000-0000-4000-8000-000000000002", "RECEPTION", "Reception"),
    ("00000000-0000-4000-8000-000000000003", "DOCTOR", "Medico"),
    ("00000000-0000-4000-8000-000000000004", "NURSE", "Infermiere"),
    ("00000000-0000-4000-8000-000000000005", "HEALTH_MANAGER", "Direzione sanitaria"),
    ("00000000-0000-4000-8000-000000000006", "AUDITOR", "Auditor"),
    ("00000000-0000-4000-8000-000000000007", "SYSADMIN", "Amministratore di sistema"),
)


def _entity_columns() -> list[sa.Column]:
    return [
        sa.Column(
            "id", sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False
        ),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("public_id"),
    ]


def upgrade() -> None:
    op.create_table(
        "users",
        *_entity_columns(),
        sa.Column("email", sa.String(320), nullable=False),
        sa.Column("normalized_email", sa.String(320), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("credential_version", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('INVITED','ACTIVE','LOCKED','SUSPENDED','DISABLED')",
            name="ck_users_status",
        ),
        sa.CheckConstraint(
            "(status = 'INVITED' AND password_hash IS NULL) OR "
            "(status IN ('ACTIVE','LOCKED','SUSPENDED') AND password_hash IS NOT NULL) OR "
            "status = 'DISABLED'",
            name="ck_users_password_status",
        ),
        sa.UniqueConstraint("normalized_email"),
    )
    op.create_index("ix_users_status", "users", ["status"])

    op.create_table(
        "roles",
        *_entity_columns(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("display_name", sa.String(128), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "permissions",
        *_entity_columns(),
        sa.Column("code", sa.String(128), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "role_permissions",
        sa.Column(
            "role_id",
            sa.BigInteger(),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column(
            "permission_id",
            sa.BigInteger(),
            sa.ForeignKey("permissions.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
    )
    op.create_table(
        "user_roles",
        *_entity_columns(),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "role_id",
            sa.BigInteger(),
            sa.ForeignKey("roles.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("user_id", "role_id", name="uq_user_roles_user_role"),
        sa.UniqueConstraint("user_id", "id", name="uq_user_roles_user_id_id"),
    )
    op.create_index("ix_user_roles_user_active", "user_roles", ["user_id", "active"])
    op.create_index("ix_user_roles_role", "user_roles", ["role_id"])

    op.create_table(
        "sessions",
        *_entity_columns(),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("active_user_role_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("csrf_token", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("absolute_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id", "active_user_role_id"],
            ["user_roles.user_id", "user_roles.id"],
            name="fk_sessions_active_user_role_owner",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_sessions_user_active", "sessions", ["user_id", "revoked_at"])
    op.create_index("ix_sessions_idle_expires_at", "sessions", ["idle_expires_at"])

    op.create_table(
        "invitations",
        *_entity_columns(),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column(
            "issuer_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("purpose", sa.String(32), nullable=False),
        sa.Column("source", sa.String(64), nullable=True),
        sa.Column("reason", sa.String(256), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ISSUED','USED','EXPIRED','REVOKED')",
            name="ck_invitations_status",
        ),
        sa.CheckConstraint(
            "issuer_user_id IS NOT NULL OR (source IS NOT NULL AND reason IS NOT NULL)",
            name="ck_invitations_operator_provenance",
        ),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_invitations_user_status", "invitations", ["user_id", "status"])
    op.create_index("ix_invitations_expires_at", "invitations", ["expires_at"])

    op.create_table(
        "password_reset_tokens",
        *_entity_columns(),
        sa.Column(
            "user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('ISSUED','USED','EXPIRED','REVOKED')",
            name="ck_password_reset_tokens_status",
        ),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index(
        "ix_password_reset_tokens_user_status",
        "password_reset_tokens",
        ["user_id", "status"],
    )
    op.create_index(
        "ix_password_reset_tokens_expires_at", "password_reset_tokens", ["expires_at"]
    )

    op.create_table(
        "auth_throttles",
        *_entity_columns(),
        sa.Column("bucket_hash", sa.LargeBinary(), nullable=False),
        sa.Column("attempt_count", sa.SmallInteger(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("bucket_hash"),
    )
    op.create_index("ix_auth_throttles_window_end", "auth_throttles", ["window_end"])

    op.create_table(
        "audit_events",
        *_entity_columns(),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event_code", sa.String(64), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column(
            "actor_user_id",
            sa.BigInteger(),
            sa.ForeignKey("users.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column(
            "actor_session_id",
            sa.BigInteger(),
            sa.ForeignKey("sessions.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("active_role_code", sa.String(64), nullable=True),
        sa.Column("target_type", sa.String(64), nullable=True),
        sa.Column("target_public_id", sa.Uuid(), nullable=True),
        sa.Column("request_id", sa.String(128), nullable=True),
        sa.Column("source_ip_hash", sa.LargeBinary(), nullable=True),
        sa.Column(
            "metadata_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("schema_version", sa.SmallInteger(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "outcome IN ('SUCCESS','FAILURE','DENIED')",
            name="ck_audit_events_outcome",
        ),
    )
    op.create_index("ix_audit_events_occurred_at", "audit_events", ["occurred_at"])
    op.create_index(
        "ix_audit_events_code_occurred", "audit_events", ["event_code", "occurred_at"]
    )
    op.create_index(
        "ix_audit_events_actor_user_occurred",
        "audit_events",
        ["actor_user_id", "occurred_at"],
    )
    op.create_index(
        "ix_audit_events_actor_session", "audit_events", ["actor_session_id"]
    )

    role_values = ",".join(
        f"('{public_id}'::uuid,'{code}','{display_name}',true)"
        for public_id, code, display_name in CORE_ROLES
    )
    op.execute(
        "INSERT INTO roles(public_id,code,display_name,active) VALUES "
        + role_values
        + " ON CONFLICT (code) DO UPDATE SET "
        "public_id=EXCLUDED.public_id, display_name=EXCLUDED.display_name, active=true"
    )

    op.execute(
        """
DO $$
DECLARE target_role text;
BEGIN
  FOR target_role IN
    SELECT DISTINCT grantee
    FROM information_schema.role_table_grants
    WHERE table_schema='public' AND table_name='audit_events'
      AND grantee <> current_user
  LOOP
    EXECUTE format(
      'REVOKE SELECT, UPDATE, DELETE, TRUNCATE ON TABLE public.audit_events FROM %I',
      target_role
    );
    EXECUTE format(
      'GRANT INSERT ON TABLE public.audit_events TO %I',
      target_role
    );
    -- SQLAlchemy must retrieve the generated identity key after INSERT. This
    -- narrowly scoped column grant does not permit reading audit records.
    EXECUTE format(
      'GRANT SELECT (id) ON TABLE public.audit_events TO %I',
      target_role
    );
  END LOOP;
END
$$;
"""
    )


def downgrade() -> None:
    op.drop_table("audit_events")
    op.drop_table("auth_throttles")
    op.drop_table("password_reset_tokens")
    op.drop_table("invitations")
    op.drop_table("sessions")
    op.drop_table("user_roles")
    op.drop_table("role_permissions")
    op.drop_table("permissions")
    op.drop_table("roles")
    op.drop_table("users")
