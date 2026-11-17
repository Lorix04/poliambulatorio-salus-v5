"""Create PatientAccountLink and portal invitation linkage.

Revision ID: 20260830_0007
Revises: 20260830_0006
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260830_0007"
down_revision: str | None = "20260830_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "patient_account_links",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", postgresql.UUID(as_uuid=True), nullable=False, unique=True),
        sa.Column("patient_id", sa.BigInteger(), sa.ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.CheckConstraint("status IN ('PENDING','ACTIVE','REVOKED')", name="ck_patient_account_links_status"),
        sa.CheckConstraint("status <> 'ACTIVE' OR user_id IS NOT NULL", name="ck_patient_account_links_active_user"),
        sa.CheckConstraint("status <> 'ACTIVE' OR activated_at IS NOT NULL", name="ck_patient_account_links_active_time"),
        sa.CheckConstraint("status <> 'REVOKED' OR revoked_at IS NOT NULL", name="ck_patient_account_links_revoked_time"),
    )
    op.create_index("ix_patient_account_links_patient_status", "patient_account_links", ["patient_id", "status"])
    op.create_index("ix_patient_account_links_user_status", "patient_account_links", ["user_id", "status"])
    op.create_index("ix_patient_account_links_created_at", "patient_account_links", ["created_at"])
    op.create_index("uq_patient_account_links_live_patient", "patient_account_links", ["patient_id"], unique=True, postgresql_where=sa.text("status IN ('PENDING','ACTIVE')"))
    op.create_index("uq_patient_account_links_active_user", "patient_account_links", ["user_id"], unique=True, postgresql_where=sa.text("status = 'ACTIVE' AND user_id IS NOT NULL"))

    op.alter_column("invitations", "user_id", existing_type=sa.BigInteger(), nullable=True)
    op.add_column("invitations", sa.Column("patient_account_link_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_invitations_patient_account_link", "invitations", "patient_account_links", ["patient_account_link_id"], ["id"], ondelete="RESTRICT")
    op.create_index("ix_invitations_patient_link_status", "invitations", ["patient_account_link_id", "status"])
    op.create_index("uq_invitations_live_patient_link", "invitations", ["patient_account_link_id"], unique=True, postgresql_where=sa.text("patient_account_link_id IS NOT NULL AND status = 'ISSUED'"))

    bind = op.get_bind()
    bind.exec_driver_sql("INSERT INTO permissions(public_id,code,display_name,active) VALUES ('10000000-0000-4000-8000-000000000029','patient.read.own','Read own patient profile',true), ('10000000-0000-4000-8000-000000000030','patient.update.own','Update own patient profile',true) ON CONFLICT (code) DO UPDATE SET display_name=EXCLUDED.display_name,active=true")
    bind.exec_driver_sql("INSERT INTO role_permissions(role_id,permission_id) SELECT r.id,p.id FROM roles r,permissions p WHERE r.code='PATIENT' AND p.code IN ('patient.read.own','patient.update.own') ON CONFLICT DO NOTHING")


def downgrade() -> None:
    bind = op.get_bind()
    bind.exec_driver_sql("DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code IN ('patient.read.own','patient.update.own'))")
    bind.exec_driver_sql("DELETE FROM permissions WHERE code IN ('patient.read.own','patient.update.own')")
    bind.exec_driver_sql("DELETE FROM invitations WHERE patient_account_link_id IS NOT NULL")
    op.drop_index("uq_invitations_live_patient_link", table_name="invitations")
    op.drop_index("ix_invitations_patient_link_status", table_name="invitations")
    op.drop_constraint("fk_invitations_patient_account_link", "invitations", type_="foreignkey")
    op.drop_column("invitations", "patient_account_link_id")
    op.alter_column("invitations", "user_id", existing_type=sa.BigInteger(), nullable=False)
    op.drop_table("patient_account_links")
