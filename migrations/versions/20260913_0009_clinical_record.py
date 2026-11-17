"""Create Phase 10 structured clinical record tables.

Revision ID: 20260913_0009
Revises: 20260913_0008
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260913_0009"
down_revision: str | None = "20260913_0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def entity_columns():
    return [sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True), sa.Column("public_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True)]


def common_clinical_columns():
    return [
        sa.Column("encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("recorder_staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("clinical_code_id", sa.BigInteger(), sa.ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "observations", *entity_columns(),
        sa.Column("encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("author_staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("clinical_code_id", sa.BigInteger(), sa.ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("value_type", sa.String(16), nullable=False),
        sa.Column("value_numeric", sa.Numeric(18, 6), nullable=True), sa.Column("value_text", sa.Text(), nullable=True), sa.Column("value_boolean", sa.Boolean(), nullable=True),
        sa.Column("unit_code", sa.String(64), nullable=True), sa.Column("reference_low", sa.Numeric(18, 6), nullable=True), sa.Column("reference_high", sa.Numeric(18, 6), nullable=True),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("replaces_observation_id", sa.BigInteger(), sa.ForeignKey("observations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("correction_reason_code", sa.String(64), nullable=True), sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")), sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('PRELIMINARY','FINAL','CORRECTED','ENTERED_IN_ERROR')", name="ck_observations_status"),
        sa.CheckConstraint("value_type IN ('QUANTITY','TEXT','BOOLEAN')", name="ck_observations_value_type"),
        sa.CheckConstraint("(value_type='QUANTITY' AND value_numeric IS NOT NULL AND value_text IS NULL AND value_boolean IS NULL) OR (value_type='TEXT' AND value_numeric IS NULL AND value_text IS NOT NULL AND value_boolean IS NULL) OR (value_type='BOOLEAN' AND value_numeric IS NULL AND value_text IS NULL AND value_boolean IS NOT NULL)", name="ck_observations_typed_value"),
        sa.CheckConstraint("status <> 'CORRECTED' OR replaces_observation_id IS NOT NULL", name="ck_observations_correction_source"),
        sa.UniqueConstraint("replaces_observation_id", name="uq_observations_replacement"),
    )
    op.create_index("ix_observations_patient_effective", "observations", ["patient_id", "effective_at"])
    op.create_index("ix_observations_encounter_status", "observations", ["encounter_id", "status"])

    op.create_table(
        "allergies", *entity_columns(),
        sa.Column("encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True), sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False), sa.Column("recorder_staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False), sa.Column("clinical_code_id", sa.BigInteger(), sa.ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("assertion", sa.String(24), nullable=False), sa.Column("clinical_status", sa.String(24), nullable=False, server_default=sa.text("'ACTIVE'")), sa.Column("note", sa.Text(), nullable=True), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False), sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.CheckConstraint("assertion IN ('UNKNOWN','KNOWN_ABSENT','PRESENT')", name="ck_allergies_assertion"), sa.CheckConstraint("clinical_status IN ('ACTIVE','RESOLVED','ENTERED_IN_ERROR')", name="ck_allergies_status"), sa.CheckConstraint("assertion <> 'PRESENT' OR clinical_code_id IS NOT NULL", name="ck_allergies_present_code"),
    )
    op.create_index("ix_allergies_patient_status", "allergies", ["patient_id", "clinical_status"])
    op.create_index("uq_allergies_active_coded_item", "allergies", ["patient_id", "clinical_code_id"], unique=True, postgresql_where=sa.text("assertion = 'PRESENT' AND clinical_status = 'ACTIVE' AND clinical_code_id IS NOT NULL"))

    op.create_table(
        "medication_statements", *entity_columns(), *common_clinical_columns(),
        sa.Column("status", sa.String(24), nullable=False), sa.Column("dosage_text", sa.Text(), nullable=True), sa.Column("started_at", sa.DateTime(timezone=True), nullable=True), sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False), sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.CheckConstraint("status IN ('ACTIVE','COMPLETED','ENTERED_IN_ERROR')", name="ck_medication_statements_status"), sa.CheckConstraint("ended_at IS NULL OR started_at IS NULL OR started_at <= ended_at", name="ck_medication_statements_range"),
    )
    op.create_index("ix_medication_statements_patient_status", "medication_statements", ["patient_id", "status"])

    op.create_table(
        "problems", *entity_columns(), *common_clinical_columns(),
        sa.Column("status", sa.String(24), nullable=False), sa.Column("onset_at", sa.DateTime(timezone=True), nullable=True), sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True), sa.Column("note", sa.Text(), nullable=True), sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False), sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("1")),
        sa.CheckConstraint("status IN ('ACTIVE','RESOLVED','ENTERED_IN_ERROR')", name="ck_problems_status"), sa.CheckConstraint("resolved_at IS NULL OR onset_at IS NULL OR onset_at <= resolved_at", name="ck_problems_range"),
    )
    op.create_index("ix_problems_patient_status", "problems", ["patient_id", "status"])


def downgrade() -> None:
    op.drop_table("problems")
    op.drop_table("medication_statements")
    op.drop_table("allergies")
    op.drop_table("observations")
