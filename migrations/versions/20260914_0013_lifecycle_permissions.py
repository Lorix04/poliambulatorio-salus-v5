"""Lifecycle governance permission.

Revision ID: 20260914_0013
Revises: 20260914_0012
Classification: DOWNGRADE_SAFE
"""

from alembic import op


revision = "20260914_0013"
down_revision = "20260914_0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
INSERT INTO permissions(public_id,code,display_name,active) VALUES
('9c221baa-0000-4000-8000-000000000017','document.lifecycle.manage','Archive and restore document metadata',true)
ON CONFLICT (code) DO UPDATE SET display_name=EXCLUDED.display_name,active=true;
INSERT INTO role_permissions(role_id,permission_id)
SELECT r.id,p.id FROM roles r CROSS JOIN permissions p
WHERE r.code='HEALTH_MANAGER' AND p.code='document.lifecycle.manage'
ON CONFLICT DO NOTHING;
""")


def downgrade() -> None:
    op.execute("DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code='document.lifecycle.manage')")
    op.execute("DELETE FROM permissions WHERE code='document.lifecycle.manage'")
