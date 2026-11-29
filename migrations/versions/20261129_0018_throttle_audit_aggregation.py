"""Aggregated audit of requests already blocked by the login throttle (Lotto 3 closure, ADR-039 §2).

- auth_throttles: blocked_count, first_blocked_at, last_blocked_at (mutable technical state, not audit);
- audit_events metadata allowlist widened with the keys of AUTH_THROTTLE_ACTIVATED / AUTH_THROTTLE_SUMMARY.
  Only the CHECK constraint is replaced; no existing audit row is read or modified.

Downgrade drops the columns and restores the previous allowlist as NOT VALID, so that audit rows already written
with the new keys are preserved (the append-only audit trail is never rewritten).
"""
import sqlalchemy as sa
from alembic import op

revision = "20261129_0018"
down_revision = "20261129_0017"
branch_labels = None
depends_on = None

_OLD_KEYS = "'reason_code','role_code','failure_category','delivery_channel_kind','session_count','permission_code'"
_NEW_KEYS = (_OLD_KEYS + ",'blocking_layer','bucket_ref','blocked_count','first_blocked_at','last_blocked_at',"
             "'window_started_at','window_end'")


def _allowlist(keys: str) -> str:
    return f"jsonb_typeof(metadata_json) = 'object' AND metadata_json - ARRAY[{keys}] = '{{}}'::jsonb"


def upgrade():
    op.add_column("auth_throttles", sa.Column("blocked_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("auth_throttles", sa.Column("first_blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("auth_throttles", sa.Column("last_blocked_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_auth_throttles_blocked_count", "auth_throttles", "blocked_count >= 0")
    op.drop_constraint("ck_audit_events_metadata_allowlist", "audit_events", type_="check")
    op.create_check_constraint("ck_audit_events_metadata_allowlist", "audit_events", _allowlist(_NEW_KEYS))


def downgrade():
    op.drop_constraint("ck_audit_events_metadata_allowlist", "audit_events", type_="check")
    op.execute(f"ALTER TABLE audit_events ADD CONSTRAINT ck_audit_events_metadata_allowlist CHECK ({_allowlist(_OLD_KEYS)}) NOT VALID")
    op.drop_constraint("ck_auth_throttles_blocked_count", "auth_throttles", type_="check")
    op.drop_column("auth_throttles", "last_blocked_at")
    op.drop_column("auth_throttles", "first_blocked_at")
    op.drop_column("auth_throttles", "blocked_count")
