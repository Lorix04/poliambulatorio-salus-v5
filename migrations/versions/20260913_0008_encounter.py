"""Create Phase 9 encounters and care relationships.

Revision ID: 20260913_0008
Revises: 20260830_0007
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260913_0008"
down_revision: str | None = "20260830_0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _entity_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
    ]


def upgrade() -> None:
    op.create_table(
        "encounters",
        *_entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("appointment_id", sa.BigInteger(), sa.ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("responsible_practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("status", sa.String(32), nullable=False, server_default=sa.text("'PLANNED'")),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("entered_in_error_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_reason_code", sa.String(64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("appointment_id", name="uq_encounters_appointment"),
        sa.CheckConstraint("status IN ('PLANNED','IN_PROGRESS','COMPLETED','ENTERED_IN_ERROR')", name="ck_encounters_status"),
    )
    op.create_index("ix_encounters_patient_time", "encounters", ["patient_id", "created_at"])
    op.create_index("ix_encounters_practitioner_status", "encounters", ["responsible_practitioner_id", "status", "created_at"])
    op.create_index("ix_encounters_org_location_status", "encounters", ["organization_id", "location_id", "status"])

    op.create_table(
        "care_relationships",
        *_entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("appointment_id", sa.BigInteger(), sa.ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("scope", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("revoked_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("scope IN ('PRE_VISIT','ACTIVE_CARE','FOLLOW_UP','LONGITUDINAL')", name="ck_care_relationships_scope"),
        sa.CheckConstraint("status IN ('ACTIVE','REVOKED','EXPIRED')", name="ck_care_relationships_status"),
        sa.CheckConstraint("valid_until IS NULL OR valid_from <= valid_until", name="ck_care_relationships_range"),
    )
    op.create_index("ix_care_relationships_patient_practitioner", "care_relationships", ["patient_id", "practitioner_id", "status", "valid_until"])
    op.create_index("ix_care_relationships_appointment", "care_relationships", ["appointment_id", "status"])
    op.create_index("ix_care_relationships_encounter", "care_relationships", ["encounter_id", "status"])
    op.create_index("uq_care_relationships_live_appointment_scope", "care_relationships", ["appointment_id", "practitioner_id", "scope"], unique=True, postgresql_where=sa.text("appointment_id IS NOT NULL AND status = 'ACTIVE'"))

    op.create_table(
        "encounter_participants",
        *_entity_columns(),
        sa.Column("encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("role_code", sa.String(32), nullable=False),
        sa.Column("task_scope", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.UniqueConstraint("encounter_id", "staff_member_id", "role_code", "started_at", name="uq_encounter_participants_assignment"),
        sa.CheckConstraint("status IN ('ACTIVE','ENDED')", name="ck_encounter_participants_status"),
        sa.CheckConstraint("role_code IN ('RESPONSIBLE_DOCTOR','NURSE')", name="ck_encounter_participants_role"),
        sa.CheckConstraint("ended_at IS NULL OR started_at <= ended_at", name="ck_encounter_participants_range"),
    )
    op.create_index("ix_encounter_participants_staff_active", "encounter_participants", ["staff_member_id", "status", "encounter_id"])
    op.create_index("uq_encounter_participants_active_staff", "encounter_participants", ["encounter_id", "staff_member_id"], unique=True, postgresql_where=sa.text("status = 'ACTIVE'"))


def downgrade() -> None:
    op.drop_table("encounter_participants")
    op.drop_table("care_relationships")
    op.drop_table("encounters")
