"""C05.2-final EXT-C051-01 / EXT-C052-02 (ADR-049): server-issued operation tokens for the Doctor clinical creates.

Necessity. The C05.1 Idempotency-Key is generated and kept by the browser (memory only): after a reload, a closed tab or a
browser restart the client loses it, a 12 h client limit is not enforced by the server, and an idempotency record purged
after 24 h would turn a very late retry into a new write. The identity of a logical operation must be set by the server,
before the mutation, bound to user, organization, operation and target, and its outcome must be readable server-side
(not executed / in progress / completed / cancelled / expired / not reconcilable) without any clinical data in the browser.

Change (expand only, backward compatible). New table operation_tokens (no clinical content):
- secret key sent as Idempotency-Key, stored only as SHA-256 digest (unique); public handle = public_id;
- binding: user_id, organization_id, operation, target_type, target_public_id;
- lifecycle: ISSUED -> CONSUMED (same transaction as the clinical write, with fingerprint hash and result reference) or
  ISSUED -> CANCELLED; both final (BEFORE UPDATE trigger operation_token_transition_guard; no DELETE for the runtime role);
- windows: usable_until (created + 12 h, unused tokens refused afterwards), retain_until (created + 30 days, owner purge in
  C08); acknowledged_at hides a settled operation from the reconciliation list.
Runtime role: SELECT, INSERT and column-level UPDATE on the lifecycle columns only (canonical model in privileges.py:
RUNTIME_TABLE_PRIVILEGES + RUNTIME_COLUMN_UPDATE_PRIVILEGES; the SQL here is frozen on purpose). Not an RBAC change: no
permission, role or capability is added or changed.

Rollback. downgrade refuses while tokens exist (a dropped table would turn a late retry with an op_ key into an unknown
key, still refused, but the outcome history of in-flight operations would be lost): purge them first.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0027"
down_revision = "20261212_0026"
branch_labels = None
depends_on = None

_RUNTIME_ROLES = """
SELECT DISTINCT grantee FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND table_name = 'audit_events' AND privilege_type = 'INSERT' AND grantee <> current_user
"""
_LIFECYCLE = ("status", "request_fingerprint", "result_resource_type", "result_public_id", "consumed_at", "cancelled_at", "acknowledged_at")


def upgrade() -> None:
    op.create_table(
        "operation_tokens",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT", name="fk_operation_tokens_user"), nullable=False),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT", name="fk_operation_tokens_organization"), nullable=False),
        sa.Column("operation", sa.String(80), nullable=False),
        sa.Column("target_type", sa.String(40), nullable=False),
        sa.Column("target_public_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("key_digest", sa.LargeBinary(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("request_fingerprint", sa.LargeBinary(32), nullable=True),
        sa.Column("result_resource_type", sa.String(40), nullable=True),
        sa.Column("result_public_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("usable_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("retain_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("public_id", name="uq_operation_tokens_public_id"),
        sa.UniqueConstraint("key_digest", name="uq_operation_tokens_key_digest"),
        sa.CheckConstraint("status IN ('ISSUED','CONSUMED','CANCELLED')", name="ck_operation_tokens_status"),
        sa.CheckConstraint("(status = 'CONSUMED') = (consumed_at IS NOT NULL AND request_fingerprint IS NOT NULL AND result_public_id IS NOT NULL)",
                           name="ck_operation_tokens_consumed"),
        sa.CheckConstraint("(status = 'CANCELLED') = (cancelled_at IS NOT NULL)", name="ck_operation_tokens_cancelled"),
        sa.CheckConstraint("(result_resource_type IS NULL) = (result_public_id IS NULL)", name="ck_operation_tokens_result_pair"),
        sa.CheckConstraint("usable_until > created_at AND retain_until >= usable_until", name="ck_operation_tokens_windows"),
    )
    op.create_index("ix_operation_tokens_user_target", "operation_tokens", ["user_id", "target_public_id", "created_at"])
    op.create_index("ix_operation_tokens_retain", "operation_tokens", ["retain_until"])
    op.execute("""
CREATE FUNCTION operation_token_transition_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
  IF NEW.id IS DISTINCT FROM OLD.id OR NEW.public_id IS DISTINCT FROM OLD.public_id OR NEW.user_id IS DISTINCT FROM OLD.user_id
     OR NEW.organization_id IS DISTINCT FROM OLD.organization_id OR NEW.operation IS DISTINCT FROM OLD.operation
     OR NEW.target_type IS DISTINCT FROM OLD.target_type OR NEW.target_public_id IS DISTINCT FROM OLD.target_public_id
     OR NEW.key_digest IS DISTINCT FROM OLD.key_digest OR NEW.created_at IS DISTINCT FROM OLD.created_at
     OR NEW.usable_until IS DISTINCT FROM OLD.usable_until OR NEW.retain_until IS DISTINCT FROM OLD.retain_until THEN
    RAISE EXCEPTION 'operation token binding is immutable' USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.status <> 'ISSUED' AND (NEW.status IS DISTINCT FROM OLD.status OR NEW.request_fingerprint IS DISTINCT FROM OLD.request_fingerprint
     OR NEW.result_public_id IS DISTINCT FROM OLD.result_public_id OR NEW.result_resource_type IS DISTINCT FROM OLD.result_resource_type
     OR NEW.consumed_at IS DISTINCT FROM OLD.consumed_at OR NEW.cancelled_at IS DISTINCT FROM OLD.cancelled_at) THEN
    RAISE EXCEPTION 'operation token % is final', OLD.status USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.acknowledged_at IS NOT NULL AND NEW.acknowledged_at IS DISTINCT FROM OLD.acknowledged_at THEN
    RAISE EXCEPTION 'operation token acknowledgement is final' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;
""")
    op.execute("CREATE TRIGGER operation_token_transition_guard BEFORE UPDATE ON operation_tokens FOR EACH ROW EXECUTE FUNCTION operation_token_transition_guard()")
    op.execute(f"""
DO $$ DECLARE target_role text; BEGIN
  FOR target_role IN {_RUNTIME_ROLES} LOOP
    EXECUTE format('REVOKE ALL ON operation_tokens FROM %I', target_role);
    EXECUTE format('GRANT SELECT, INSERT ON operation_tokens TO %I', target_role);
    EXECUTE format('GRANT UPDATE ({', '.join(_LIFECYCLE)}) ON operation_tokens TO %I', target_role);
  END LOOP;
END $$;
""")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT count(*) FROM operation_tokens")).scalar():
        raise RuntimeError("operation tokens exist: purge them before downgrading 20261212_0027")
    op.execute("DROP TRIGGER operation_token_transition_guard ON operation_tokens")
    op.execute("DROP FUNCTION operation_token_transition_guard()")
    op.drop_index("ix_operation_tokens_retain", table_name="operation_tokens")
    op.drop_index("ix_operation_tokens_user_target", table_name="operation_tokens")
    op.drop_table("operation_tokens")
