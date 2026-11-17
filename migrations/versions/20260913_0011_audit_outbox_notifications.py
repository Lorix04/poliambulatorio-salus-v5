"""Audit query, transactional outbox and in-app notifications.

Revision ID: 20260913_0011
Revises: 20260913_0010
Classification: DOWNGRADE_SAFE
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260913_0011"
down_revision = "20260913_0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outbox_events",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("aggregate_type", sa.String(32), nullable=False),
        sa.Column("aggregate_public_id", sa.Uuid(), nullable=False),
        sa.Column("aggregate_version", sa.BigInteger(), nullable=False),
        sa.Column("recipient_scope", sa.String(32), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.String(24), server_default=sa.text("'PENDING'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processing_until", sa.DateTime(timezone=True)),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.Column("last_error_category", sa.String(64)),
        sa.Column("request_id", sa.String(128)),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("event_type IN ('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED','APPOINTMENT_CANCELLED','REPORT_FINALIZED','REPORT_AMENDED')", name="ck_outbox_events_type"),
        sa.CheckConstraint("aggregate_type IN ('Appointment','Report')", name="ck_outbox_events_aggregate_type"),
        sa.CheckConstraint("(aggregate_type='Appointment' AND event_type IN ('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED','APPOINTMENT_CANCELLED')) OR (aggregate_type='Report' AND event_type IN ('REPORT_FINALIZED','REPORT_AMENDED'))", name="ck_outbox_events_type_matches_aggregate"),
        sa.CheckConstraint("recipient_scope IN ('PATIENT','PATIENT_AND_STAFF')", name="ck_outbox_events_recipient_scope"),
        sa.CheckConstraint("status IN ('PENDING','PROCESSING','PROCESSED','DEAD_LETTER')", name="ck_outbox_events_status"),
        sa.CheckConstraint("attempts >= 0 AND attempts <= 10", name="ck_outbox_events_attempts"),
        sa.CheckConstraint("jsonb_typeof(payload_json) = 'object'", name="ck_outbox_events_payload_object"),
        sa.CheckConstraint("payload_json - ARRAY['schema_version','starts_at','service_name'] = '{}'::jsonb", name="ck_outbox_events_payload_allowlist"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("aggregate_type", "aggregate_public_id", "aggregate_version", "event_type", "recipient_scope", name="uq_outbox_events_logical_event"),
    )
    op.create_index("ix_outbox_events_claim", "outbox_events", ["status", "available_at", "created_at"])
    op.create_index("ix_outbox_events_aggregate", "outbox_events", ["aggregate_type", "aggregate_public_id", "aggregate_version"])
    op.create_table(
        "notifications",
        sa.Column("recipient_user_id", sa.BigInteger(), nullable=False),
        sa.Column("source_event_public_id", sa.Uuid(), nullable=False),
        sa.Column("notification_type", sa.String(48), nullable=False),
        sa.Column("title", sa.String(120), nullable=False),
        sa.Column("message", sa.String(320), nullable=False),
        sa.Column("resource_type", sa.String(32), nullable=False),
        sa.Column("resource_public_id", sa.Uuid(), nullable=False),
        sa.Column("state", sa.String(16), server_default=sa.text("'UNREAD'"), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True)),
        sa.Column("archived_at", sa.DateTime(timezone=True)),
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("notification_type IN ('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED','APPOINTMENT_CANCELLED','REPORT_FINALIZED','REPORT_AMENDED')", name="ck_notifications_type"),
        sa.CheckConstraint("state IN ('UNREAD','READ','ARCHIVED')", name="ck_notifications_state"),
        sa.ForeignKeyConstraint(["recipient_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("source_event_public_id", "recipient_user_id", "notification_type", name="uq_notifications_delivery"),
    )
    op.create_index("ix_notifications_recipient_state_created", "notifications", ["recipient_user_id", "state", "created_at"])

    op.create_check_constraint(
        "ck_audit_events_metadata_allowlist",
        "audit_events",
        "jsonb_typeof(metadata_json) = 'object' AND metadata_json - ARRAY['reason_code','role_code','failure_category','delivery_channel_kind','session_count','permission_code'] = '{}'::jsonb",
    )
    op.create_index("ix_audit_events_role_occurred", "audit_events", ["active_role_code", "occurred_at"])
    op.create_index("ix_audit_events_target_occurred", "audit_events", ["target_type", "target_public_id", "occurred_at"])
    op.create_index("ix_audit_events_outcome_occurred", "audit_events", ["outcome", "occurred_at"])
    op.create_index("ix_audit_events_request", "audit_events", ["request_id"])

    op.execute("""
INSERT INTO permissions(public_id,code,display_name,active)
VALUES ('9c221baa-0000-4000-8000-000000000013','audit.read.security','Read security-scoped audit metadata',true);
INSERT INTO role_permissions(role_id,permission_id)
SELECT r.id,p.id FROM roles r CROSS JOIN permissions p
WHERE r.code='SYSADMIN' AND p.code='audit.read.security';

DO $$ DECLARE target_role text; BEGIN
 FOR target_role IN
  SELECT DISTINCT grantee FROM information_schema.role_table_grants
  WHERE table_schema='public' AND table_name='audit_events'
    AND privilege_type='INSERT' AND grantee<>current_user
 LOOP
  EXECUTE format('GRANT SELECT (public_id,occurred_at,event_code,outcome,actor_user_id,active_role_code,target_type,target_public_id,request_id,metadata_json,schema_version) ON audit_events TO %I', target_role);
  EXECUTE format('REVOKE DELETE,TRUNCATE ON outbox_events,notifications FROM %I', target_role);
 END LOOP;
END $$;
""")


def downgrade() -> None:
    op.execute("""
DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code='audit.read.security');
DELETE FROM permissions WHERE code='audit.read.security';
DO $$ DECLARE target_role text; BEGIN
 FOR target_role IN
  SELECT DISTINCT grantee FROM information_schema.role_table_grants
  WHERE table_schema='public' AND table_name='audit_events'
    AND privilege_type='INSERT' AND grantee<>current_user
 LOOP
  EXECUTE format('REVOKE SELECT (public_id,occurred_at,event_code,outcome,actor_user_id,active_role_code,target_type,target_public_id,request_id,metadata_json,schema_version) ON audit_events FROM %I', target_role);
 END LOOP;
END $$;
""")
    op.drop_index("ix_audit_events_request", table_name="audit_events")
    op.drop_index("ix_audit_events_outcome_occurred", table_name="audit_events")
    op.drop_index("ix_audit_events_target_occurred", table_name="audit_events")
    op.drop_index("ix_audit_events_role_occurred", table_name="audit_events")
    op.drop_constraint("ck_audit_events_metadata_allowlist", "audit_events", type_="check")
    op.drop_index("ix_notifications_recipient_state_created", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index("ix_outbox_events_aggregate", table_name="outbox_events")
    op.drop_index("ix_outbox_events_claim", table_name="outbox_events")
    op.drop_table("outbox_events")
