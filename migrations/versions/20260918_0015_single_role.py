"""Single current assignment; preserve historical rows and session evidence.

FORWARD_FIX_ONLY with populated identity data. Empty-schema DDL round trips only.
Ambiguities require an explicitly approved operator remediation before retry.
"""
from alembic import op
import sqlalchemy as sa

revision = "20260918_0015"
down_revision = "20260914_0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    # Prevent a concurrent legacy writer from changing the preflight result.
    connection.execute(sa.text("LOCK TABLE users, user_roles, sessions, patient_account_links IN ACCESS EXCLUSIVE MODE"))
    ambiguous = connection.scalar(sa.text("""
        SELECT EXISTS (
          SELECT u.id FROM users u LEFT JOIN user_roles ur ON ur.user_id=u.id
          GROUP BY u.id, u.status
          HAVING count(ur.id) FILTER (WHERE ur.active)>1
             OR (u.status<>'DISABLED' AND count(ur.id) FILTER (WHERE ur.active)<>1)
        ) OR EXISTS (
          SELECT 1 FROM patient_account_links p
          LEFT JOIN user_roles ur ON ur.user_id=p.user_id AND ur.active
          LEFT JOIN roles r ON r.id=ur.role_id
          LEFT JOIN patients_v2 pat ON pat.id=p.patient_id
          WHERE p.status='ACTIVE' AND
            (r.code IS DISTINCT FROM 'PATIENT' OR ur.organization_id IS DISTINCT FROM pat.organization_id)
        ) OR EXISTS (
          SELECT 1 FROM user_roles ur JOIN roles r ON r.id=ur.role_id
          WHERE ur.active AND (
            (r.code='SYSADMIN' AND (ur.organization_id IS NOT NULL OR ur.location_id IS NOT NULL))
            OR (r.code='PATIENT' AND (ur.organization_id IS NULL OR ur.location_id IS NOT NULL))
            OR (r.code IN ('RECEPTION','DOCTOR','NURSE','HEALTH_MANAGER','AUDITOR') AND ur.organization_id IS NULL)
            OR (ur.valid_from IS NOT NULL AND ur.valid_until IS NOT NULL AND ur.valid_from>=ur.valid_until)
          )
        )
    """))
    if ambiguous:
        raise RuntimeError("F30_PREFLIGHT_BLOCKED: ambiguous assignments or incompatible portal links; approved explicit remediation required")
    op.add_column("user_roles", sa.Column("is_current", sa.Boolean(), nullable=False, server_default=sa.false()))
    # RC1 active is the only unambiguous designation, even if expired. Never pick
    # a usable alternative, and never erase validity/history to make login work.
    connection.execute(sa.text("UPDATE user_roles SET is_current=active"))
    op.drop_constraint("uq_user_roles_user_role", "user_roles", type_="unique")
    op.create_index("uq_user_roles_current", "user_roles", ["user_id"], unique=True, postgresql_where=sa.text("is_current"))
    op.create_check_constraint(
        "ck_user_roles_valid_period",
        "user_roles",
        "valid_from IS NULL OR valid_until IS NULL OR valid_from < valid_until",
    )
    op.alter_column("user_roles", "is_current", server_default=sa.true())
    # Cutover requires fresh authentication; preserve token hashes and bindings.
    connection.execute(sa.text("UPDATE sessions SET revoked_at=CURRENT_TIMESTAMP WHERE revoked_at IS NULL"))


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM users)")):
        raise RuntimeError("F30_FORWARD_FIX_ONLY: populated identity requires forward fix or approved restore, never lossy downgrade")
    op.drop_index("uq_user_roles_current", table_name="user_roles")
    op.execute("ALTER TABLE user_roles DROP CONSTRAINT IF EXISTS ck_user_roles_valid_period")
    op.create_unique_constraint("uq_user_roles_user_role", "user_roles", ["user_id", "role_id"])
    op.drop_column("user_roles", "is_current")
