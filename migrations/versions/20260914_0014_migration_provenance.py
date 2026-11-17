"""Legacy migration provenance and import-compatible authorship.

Revision ID: 20260914_0014
Revises: 20260914_0013
Classification: FORWARD_FIX_ONLY once legacy data has been imported. DDL-only
downgrade is safe before import; operational rollback after import is restore.
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "20260914_0014"
down_revision = "20260914_0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("report_versions", "agent_user_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_report_versions_migration_agent",
        "report_versions",
        "(activity='MIGRATE' AND agent_user_id IS NULL) OR "
        "(activity<>'MIGRATE' AND agent_user_id IS NOT NULL)",
    )
    op.alter_column("privacy_notice_versions", "created_by", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_privacy_notice_creator",
        "privacy_notice_versions",
        "(version_code='V1-LEGACY' AND created_by IS NULL) OR "
        "(version_code<>'V1-LEGACY' AND created_by IS NOT NULL)",
    )
    op.alter_column("appointment_history", "actor_user_id", existing_type=sa.BigInteger(), nullable=True)
    op.create_check_constraint(
        "ck_appointment_history_import_actor",
        "appointment_history",
        "actor_user_id IS NOT NULL OR reason_code='LEGACY_IMPORT'",
    )

    op.create_table(
        "migration_batches",
        sa.Column("source_sha256", sa.String(64), nullable=False),
        sa.Column("source_schema_version", sa.String(64), nullable=False),
        sa.Column("mapping_sha256", sa.String(64), nullable=False),
        sa.Column("reference_time", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reconciliation_json", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(), nullable=False, unique=True),
        sa.CheckConstraint("status IN ('SUCCEEDED')", name="ck_migration_batches_status"),
        sa.UniqueConstraint(
            "source_sha256", "mapping_sha256", "reference_time",
            name="uq_migration_batches_input",
        ),
    )
    op.create_index("ix_migration_batches_created", "migration_batches", ["created_at"])
    op.create_table(
        "legacy_provenance",
        sa.Column("migration_batch_id", sa.BigInteger(), nullable=False),
        sa.Column("legacy_entity", sa.String(32), nullable=False),
        sa.Column("legacy_id", sa.BigInteger(), nullable=False),
        sa.Column("target_entity", sa.String(64), nullable=True),
        sa.Column("target_public_id", sa.Uuid(), nullable=True),
        sa.Column("outcome", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(), nullable=False, unique=True),
        sa.ForeignKeyConstraint(["migration_batch_id"], ["migration_batches.id"], ondelete="RESTRICT"),
        sa.UniqueConstraint(
            "migration_batch_id", "legacy_entity", "legacy_id",
            name="uq_legacy_provenance_source",
        ),
        sa.CheckConstraint(
            "outcome IN ('MAPPED','SKIPPED','REJECTED','NEEDS_REMEDIATION')",
            name="ck_legacy_provenance_outcome",
        ),
        sa.CheckConstraint(
            "(outcome='MAPPED' AND target_entity IS NOT NULL AND target_public_id IS NOT NULL) "
            "OR outcome<>'MAPPED'",
            name="ck_legacy_provenance_mapped_target",
        ),
    )
    op.create_index(
        "ix_legacy_provenance_target", "legacy_provenance",
        ["target_entity", "target_public_id"],
    )
    op.execute("""
DO $$ DECLARE target_role text; BEGIN
 FOR target_role IN SELECT DISTINCT grantee FROM information_schema.role_table_grants
 WHERE table_schema='public' AND table_name='users' AND grantee<>current_user LOOP
  EXECUTE format('REVOKE ALL ON migration_batches,legacy_provenance FROM %I',target_role);
  EXECUTE format('REVOKE ALL ON SEQUENCE migration_batches_id_seq,legacy_provenance_id_seq FROM %I',target_role);
 END LOOP;
END $$;
""")


def downgrade() -> None:
    op.drop_index("ix_legacy_provenance_target", table_name="legacy_provenance")
    op.drop_table("legacy_provenance")
    op.drop_index("ix_migration_batches_created", table_name="migration_batches")
    op.drop_table("migration_batches")
    op.drop_constraint("ck_appointment_history_import_actor", "appointment_history", type_="check")
    op.execute("DELETE FROM appointment_history WHERE actor_user_id IS NULL")
    op.alter_column("appointment_history", "actor_user_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_constraint("ck_privacy_notice_creator", "privacy_notice_versions", type_="check")
    op.execute("DELETE FROM consent_records WHERE privacy_notice_version_id IN (SELECT id FROM privacy_notice_versions WHERE created_by IS NULL)")
    op.execute("DELETE FROM privacy_notice_versions WHERE created_by IS NULL")
    op.alter_column("privacy_notice_versions", "created_by", existing_type=sa.BigInteger(), nullable=False)
    op.drop_constraint("ck_report_versions_migration_agent", "report_versions", type_="check")
    op.execute("UPDATE reports SET current_version_id=NULL WHERE id IN (SELECT report_id FROM report_versions WHERE agent_user_id IS NULL)")
    op.execute("DELETE FROM report_versions WHERE agent_user_id IS NULL")
    op.execute("DELETE FROM reports WHERE current_version_id IS NULL AND report_type='V1_LEGACY'")
    op.alter_column("report_versions", "agent_user_id", existing_type=sa.BigInteger(), nullable=False)
