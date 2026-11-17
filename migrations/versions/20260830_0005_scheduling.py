"""Create Phase 5 scheduling inputs without persisted free slots.

Revision ID: 20260830_0005
Revises: 20260830_0004
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260830_0005"
down_revision: str | None = "20260830_0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def entity_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("public_id"),
    ]


def versioned_columns() -> list[sa.Column]:
    return [
        sa.Column("status", sa.String(32), server_default="ACTIVE", nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "availability_templates",
        *entity_columns(),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("healthcare_service_id", sa.BigInteger(), sa.ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("weekday", sa.Integer(), nullable=False),
        sa.Column("local_start", sa.Time(), nullable=False),
        sa.Column("local_end", sa.Time(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=False),
        *versioned_columns(),
        sa.UniqueConstraint("practitioner_id", "location_id", "healthcare_service_id", "weekday", "local_start", "valid_from", name="uq_availability_templates_scope", postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_availability_templates_weekday"),
        sa.CheckConstraint("local_start < local_end", name="ck_availability_templates_local_range"),
        sa.CheckConstraint("valid_from <= valid_until", name="ck_availability_templates_date_range"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_availability_templates_status"),
    )
    op.create_index("ix_availability_templates_search", "availability_templates", ["location_id", "weekday", "valid_from", "valid_until", "status"])
    op.create_index("ix_availability_templates_practitioner", "availability_templates", ["practitioner_id", "status"])
    op.create_table(
        "availability_exceptions",
        *entity_columns(),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("healthcare_service_id", sa.BigInteger(), sa.ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("local_date", sa.Date(), nullable=False),
        sa.Column("local_start", sa.Time(), nullable=False),
        sa.Column("local_end", sa.Time(), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        *versioned_columns(),
        sa.UniqueConstraint("practitioner_id", "location_id", "healthcare_service_id", "local_date", "local_start", "kind", name="uq_availability_exceptions_scope", postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("kind IN ('ADD','REMOVE')", name="ck_availability_exceptions_kind"),
        sa.CheckConstraint("local_start < local_end", name="ck_availability_exceptions_local_range"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_availability_exceptions_status"),
    )
    op.create_index("ix_availability_exceptions_search", "availability_exceptions", ["location_id", "local_date", "status"])
    op.create_index("ix_availability_exceptions_practitioner", "availability_exceptions", ["practitioner_id", "local_date"])
    op.create_table(
        "closure_days",
        *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("closed_date", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        *versioned_columns(),
        sa.UniqueConstraint("organization_id", "location_id", "room_id", "closed_date", name="uq_closure_days_scope_date", postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("location_id IS NOT NULL OR room_id IS NULL", name="ck_closure_days_room_requires_location"),
        sa.CheckConstraint("status IN ('ACTIVE','REVOKED')", name="ck_closure_days_status"),
    )
    op.create_index("ix_closure_days_search", "closure_days", ["organization_id", "closed_date", "status"])
    op.create_table(
        "schedule_blocks",
        *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("room_id", sa.BigInteger(), sa.ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        *versioned_columns(),
        sa.CheckConstraint("practitioner_id IS NOT NULL OR room_id IS NOT NULL", name="ck_schedule_blocks_resource"),
        sa.CheckConstraint("starts_at < ends_at", name="ck_schedule_blocks_interval"),
        sa.CheckConstraint("status IN ('ACTIVE','CANCELLED')", name="ck_schedule_blocks_status"),
    )
    op.create_index("ix_schedule_blocks_practitioner_time", "schedule_blocks", ["practitioner_id", "starts_at", "ends_at"])
    op.create_index("ix_schedule_blocks_room_time", "schedule_blocks", ["room_id", "starts_at", "ends_at"])


def downgrade() -> None:
    op.drop_table("schedule_blocks")
    op.drop_table("closure_days")
    op.drop_table("availability_exceptions")
    op.drop_table("availability_templates")
