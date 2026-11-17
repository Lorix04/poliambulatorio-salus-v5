"""Privacy Core consent history and notice versions.

Revision ID: 20260914_0012
Revises: 20260913_0011
Classification: DOWNGRADE_SAFE
"""

from alembic import op
import sqlalchemy as sa


revision = "20260914_0012"
down_revision = "20260913_0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "privacy_notice_versions",
        sa.Column("organization_id", sa.BigInteger(), nullable=False),
        sa.Column("version_code", sa.String(64), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("version", sa.BigInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("retired_at", sa.DateTime(timezone=True)),
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("status IN ('DRAFT','PUBLISHED','RETIRED')", name="ck_privacy_notice_status"),
        sa.ForeignKeyConstraint(["organization_id"], ["organizations.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("organization_id", "version_code", name="uq_privacy_notice_org_version"),
    )
    op.create_index("ix_privacy_notice_org_status", "privacy_notice_versions", ["organization_id", "status", "published_at"])
    op.create_index(
        "uq_privacy_notice_one_published",
        "privacy_notice_versions",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("status = 'PUBLISHED'"),
    )
    op.create_table(
        "consent_records",
        sa.Column("patient_id", sa.BigInteger(), nullable=False),
        sa.Column("privacy_notice_version_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_user_id", sa.BigInteger()),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decision", sa.String(16), nullable=False),
        sa.Column("purpose_code", sa.String(64), nullable=False),
        sa.Column("collection_channel", sa.String(32), nullable=False),
        sa.Column("reason_code", sa.String(64)),
        sa.Column("supersedes_id", sa.BigInteger()),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("status IN ('GRANTED','WITHDRAWN','CORRECTED')", name="ck_consent_status"),
        sa.CheckConstraint("decision IN ('GRANTED','WITHDRAWN')", name="ck_consent_decision"),
        sa.CheckConstraint("(status='CORRECTED' AND supersedes_id IS NOT NULL AND reason_code IS NOT NULL) OR (status<>'CORRECTED' AND supersedes_id IS NULL)", name="ck_consent_correction"),
        sa.ForeignKeyConstraint(["patient_id"], ["patients_v2.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["privacy_notice_version_id"], ["privacy_notice_versions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["supersedes_id"], ["consent_records.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("public_id"),
        sa.UniqueConstraint("supersedes_id", name="uq_consent_single_correction"),
    )
    op.create_index("ix_consent_patient_purpose_time", "consent_records", ["patient_id", "purpose_code", "recorded_at", "id"])
    op.create_index("ix_consent_notice", "consent_records", ["privacy_notice_version_id"])
    op.execute("""
CREATE FUNCTION protect_privacy_evidence() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP='DELETE' THEN
    RAISE EXCEPTION 'Privacy evidence cannot be deleted' USING ERRCODE='23514';
  END IF;
  IF TG_TABLE_NAME='consent_records' THEN
    RAISE EXCEPTION 'Consent evidence is append-only' USING ERRCODE='23514';
  END IF;
  IF OLD.status='RETIRED' THEN
    RAISE EXCEPTION 'Retired privacy notice is immutable' USING ERRCODE='23514';
  END IF;
  IF OLD.status='PUBLISHED' AND NOT (
    NEW.status='RETIRED'
    AND NEW.organization_id=OLD.organization_id
    AND NEW.version_code=OLD.version_code
    AND NEW.title=OLD.title
    AND NEW.body=OLD.body
    AND NEW.created_by=OLD.created_by
    AND NEW.created_at=OLD.created_at
    AND NEW.published_at=OLD.published_at
    AND NEW.public_id=OLD.public_id
    AND NEW.version=OLD.version+1
    AND NEW.retired_at IS NOT NULL
  ) THEN
    RAISE EXCEPTION 'Published privacy notice content is immutable' USING ERRCODE='23514';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER consent_record_append_only BEFORE UPDATE OR DELETE ON consent_records
FOR EACH ROW EXECUTE FUNCTION protect_privacy_evidence();
CREATE TRIGGER privacy_notice_immutable BEFORE UPDATE OR DELETE ON privacy_notice_versions
FOR EACH ROW EXECUTE FUNCTION protect_privacy_evidence();

INSERT INTO permissions(public_id,code,display_name,active) VALUES
('9c221baa-0000-4000-8000-000000000014','privacy.notice.manage','Manage privacy notice versions',true),
('9c221baa-0000-4000-8000-000000000015','privacy.consent.collect','Collect privacy consent evidence',true),
('9c221baa-0000-4000-8000-000000000016','privacy.read.own','Read own privacy history and access log',true);
INSERT INTO role_permissions(role_id,permission_id)
SELECT r.id,p.id FROM roles r CROSS JOIN permissions p WHERE
(p.code='privacy.notice.manage' AND r.code='HEALTH_MANAGER') OR
(p.code='privacy.consent.collect' AND r.code='RECEPTION') OR
(p.code='privacy.read.own' AND r.code='PATIENT');

DO $$ DECLARE target_role text; BEGIN
 FOR target_role IN SELECT DISTINCT grantee FROM information_schema.role_table_grants
 WHERE table_schema='public' AND table_name='audit_events' AND privilege_type='INSERT' AND grantee<>current_user LOOP
  EXECUTE format('REVOKE UPDATE,DELETE,TRUNCATE ON consent_records FROM %I',target_role);
  EXECUTE format('REVOKE DELETE,TRUNCATE ON privacy_notice_versions FROM %I',target_role);
 END LOOP;
END $$;
""")


def downgrade() -> None:
    op.execute("DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ('privacy.notice.manage','privacy.consent.collect','privacy.read.own'))")
    op.execute("DELETE FROM permissions WHERE code IN ('privacy.notice.manage','privacy.consent.collect','privacy.read.own')")
    op.execute("DROP TRIGGER consent_record_append_only ON consent_records; DROP TRIGGER privacy_notice_immutable ON privacy_notice_versions; DROP FUNCTION protect_privacy_evidence()")
    op.drop_index("ix_consent_notice", table_name="consent_records")
    op.drop_index("ix_consent_patient_purpose_time", table_name="consent_records")
    op.drop_table("consent_records")
    op.drop_index("uq_privacy_notice_one_published", table_name="privacy_notice_versions")
    op.drop_index("ix_privacy_notice_org_status", table_name="privacy_notice_versions")
    op.drop_table("privacy_notice_versions")
