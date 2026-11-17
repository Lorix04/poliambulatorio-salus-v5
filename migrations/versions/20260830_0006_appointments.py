"""Create Phase 6 appointment, idempotency and overlap protection.

Revision ID: 20260830_0006
Revises: 20260830_0005
Classification: DOWNGRADE_SAFE for application schema; btree_gist remains installed.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260830_0006"
down_revision: str | None = "20260830_0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def entity_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("public_id"),
    ]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "appointments",
        *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("healthcare_service_id", sa.BigInteger(), sa.ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occupancy_starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("occupancy_ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("service_code_snapshot", sa.String(64), nullable=False),
        sa.Column("service_name_snapshot", sa.String(160), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("buffer_before_minutes", sa.Integer(), nullable=False),
        sa.Column("buffer_after_minutes", sa.Integer(), nullable=False),
        sa.Column("price_amount_snapshot", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_currency_snapshot", sa.String(3), server_default="EUR", nullable=False),
        sa.Column("status", sa.String(32), server_default="BOOKED", nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('BOOKED','CHECKED_IN','FULFILLED','CANCELLED','NO_SHOW')", name="ck_appointments_status"),
        sa.CheckConstraint("starts_at < ends_at", name="ck_appointments_interval"),
        sa.CheckConstraint("occupancy_starts_at < occupancy_ends_at", name="ck_appointments_occupancy_interval"),
        sa.CheckConstraint("duration_minutes > 0", name="ck_appointments_duration_positive"),
        sa.CheckConstraint("buffer_before_minutes >= 0 AND buffer_after_minutes >= 0", name="ck_appointments_buffers_nonnegative"),
        sa.CheckConstraint("price_amount_snapshot IS NULL OR price_amount_snapshot >= 0", name="ck_appointments_price_nonnegative"),
        sa.CheckConstraint("price_currency_snapshot = 'EUR'", name="ck_appointments_currency_eur"),
    )
    op.create_index("ix_appointments_patient_time", "appointments", ["patient_id", "starts_at", "public_id"])
    op.create_index("ix_appointments_practitioner_time", "appointments", ["practitioner_id", "starts_at", "status"])
    op.create_index("ix_appointments_org_time", "appointments", ["organization_id", "starts_at", "public_id"])
    op.create_table(
        "appointment_history",
        *entity_columns(),
        sa.Column("appointment_id", sa.BigInteger(), sa.ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("event_code", sa.String(32), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("before_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("after_json", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.UniqueConstraint("appointment_id", "sequence", name="uq_appointment_history_sequence"),
        sa.CheckConstraint("event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED')", name="ck_appointment_history_event"),
    )
    op.create_index("ix_appointment_history_time", "appointment_history", ["appointment_id", "occurred_at"])
    op.create_table(
        "idempotency_records",
        *entity_columns(),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("endpoint", sa.String(160), nullable=False),
        sa.Column("idempotency_key", sa.String(128), nullable=False),
        sa.Column("request_fingerprint", sa.LargeBinary(32), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("result_appointment_id", sa.BigInteger(), sa.ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "endpoint", "idempotency_key", name="uq_idempotency_scope_key"),
        sa.CheckConstraint("status IN ('IN_PROGRESS','COMPLETED')", name="ck_idempotency_status"),
    )
    op.create_index("ix_idempotency_expiry", "idempotency_records", ["expires_at"])
    op.create_table(
        "resource_occupancy",
        *entity_columns(),
        sa.Column("appointment_id", sa.BigInteger(), sa.ForeignKey("appointments.id", ondelete="CASCADE"), nullable=True),
        sa.Column("schedule_block_id", sa.BigInteger(), sa.ForeignKey("schedule_blocks.id", ondelete="CASCADE"), nullable=True),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.UniqueConstraint("appointment_id", name="uq_resource_occupancy_appointment"),
        sa.UniqueConstraint("schedule_block_id", name="uq_resource_occupancy_schedule_block"),
        sa.CheckConstraint("(appointment_id IS NOT NULL) <> (schedule_block_id IS NOT NULL)", name="ck_resource_occupancy_owner_xor"),
        sa.CheckConstraint("starts_at < ends_at", name="ck_resource_occupancy_interval"),
    )
    op.create_index("ix_resource_occupancy_practitioner_time", "resource_occupancy", ["practitioner_id", "starts_at", "ends_at"])
    op.create_index("ix_resource_occupancy_room_time", "resource_occupancy", ["room_id", "starts_at", "ends_at"])
    op.execute("""
        ALTER TABLE resource_occupancy ADD CONSTRAINT ex_resource_occupancy_practitioner
        EXCLUDE USING gist (practitioner_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
        WHERE (active AND practitioner_id IS NOT NULL)
        DEFERRABLE INITIALLY IMMEDIATE
    """)
    op.execute("""
        ALTER TABLE resource_occupancy ADD CONSTRAINT ex_resource_occupancy_room
        EXCLUDE USING gist (room_id WITH =, tstzrange(starts_at, ends_at, '[)') WITH &&)
        WHERE (active AND room_id IS NOT NULL)
        DEFERRABLE INITIALLY IMMEDIATE
    """)
    op.execute("""
        CREATE FUNCTION sync_appointment_occupancy() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            DELETE FROM resource_occupancy WHERE appointment_id = OLD.id;
            RETURN OLD;
          END IF;
          INSERT INTO resource_occupancy
            (public_id, appointment_id, schedule_block_id, practitioner_id, room_id, starts_at, ends_at, active)
          VALUES
            (NEW.public_id, NEW.id, NULL, NEW.practitioner_id, NEW.room_id,
             NEW.occupancy_starts_at, NEW.occupancy_ends_at,
             NEW.status IN ('BOOKED','CHECKED_IN','FULFILLED'))
          ON CONFLICT (appointment_id) DO UPDATE SET
            practitioner_id = EXCLUDED.practitioner_id,
            room_id = EXCLUDED.room_id,
            starts_at = EXCLUDED.starts_at,
            ends_at = EXCLUDED.ends_at,
            active = EXCLUDED.active;
          RETURN NEW;
        END $$
    """)
    op.execute("""
        CREATE FUNCTION sync_schedule_block_occupancy() RETURNS trigger
        LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $$
        BEGIN
          IF TG_OP = 'DELETE' THEN
            DELETE FROM resource_occupancy WHERE schedule_block_id = OLD.id;
            RETURN OLD;
          END IF;
          INSERT INTO resource_occupancy
            (public_id, appointment_id, schedule_block_id, practitioner_id, room_id, starts_at, ends_at, active)
          VALUES
            (NEW.public_id, NULL, NEW.id, NEW.practitioner_id, NEW.room_id,
             NEW.starts_at, NEW.ends_at, NEW.status = 'ACTIVE')
          ON CONFLICT (schedule_block_id) DO UPDATE SET
            practitioner_id = EXCLUDED.practitioner_id,
            room_id = EXCLUDED.room_id,
            starts_at = EXCLUDED.starts_at,
            ends_at = EXCLUDED.ends_at,
            active = EXCLUDED.active;
          RETURN NEW;
        END $$
    """)
    op.execute("CREATE TRIGGER trg_appointment_occupancy AFTER INSERT OR UPDATE OR DELETE ON appointments FOR EACH ROW EXECUTE FUNCTION sync_appointment_occupancy()")
    op.execute("CREATE TRIGGER trg_schedule_block_occupancy AFTER INSERT OR UPDATE OR DELETE ON schedule_blocks FOR EACH ROW EXECUTE FUNCTION sync_schedule_block_occupancy()")
    op.execute("UPDATE schedule_blocks SET updated_at = updated_at")
    op.execute("""
        DO $$
        DECLARE target_role text;
        BEGIN
          FOR target_role IN
            SELECT DISTINCT grantee FROM information_schema.role_table_grants
            WHERE table_schema='public' AND table_name='resource_occupancy'
              AND privilege_type IN ('INSERT','UPDATE','DELETE','TRUNCATE')
              AND grantee <> current_user
          LOOP
            EXECUTE format('REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON TABLE public.resource_occupancy FROM %I', target_role);
          END LOOP;
        END $$
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_schedule_block_occupancy ON schedule_blocks")
    op.execute("DROP TRIGGER IF EXISTS trg_appointment_occupancy ON appointments")
    op.execute("DROP FUNCTION IF EXISTS sync_schedule_block_occupancy()")
    op.execute("DROP FUNCTION IF EXISTS sync_appointment_occupancy()")
    op.drop_table("resource_occupancy")
    op.drop_table("idempotency_records")
    op.drop_table("appointment_history")
    op.drop_table("appointments")
