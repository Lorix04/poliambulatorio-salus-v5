"""C05.1 FE-50: idempotent Doctor clinical creates reuse the booking idempotency table.

Necessity. Observation, allergy, medication, problem, report and document creates are not protected against a blind
retry: the response is serialized after the commit, so a lost response or a network error can hide a committed write
and a second submit creates a duplicate clinical row. Booking already has an idempotency table with the right unique key
(user, endpoint, key), a fingerprint and advisory-lock serialization; only its result reference is booking-specific.

Change (expand only, backward compatible). Three nullable columns on idempotency_records:
- organization_id: the tenant of the clinical command (multi-organization isolation of a key, defence in depth on top of
  the per-user unique key and the organization in the fingerprint);
- result_resource_type + result_public_id: a generic reference to the created resource (type name and public UUID only,
  never clinical content).
CHECK ck_idempotency_result_pair keeps type and id together; ck_idempotency_single_result forbids a record pointing to an
appointment and to a generic resource at once. Existing booking rows satisfy both (their new columns are NULL), so the
constraints are added without a table rewrite beyond the catalog update. The runtime role keeps SELECT/INSERT/UPDATE on
the table (migration 0020, unchanged): no new privilege. Expired records are purged by an owner-run maintenance call
(app.v2.shared.idempotency.purge_expired_idempotency_records), never by the runtime role.

Rollback. downgrade drops the constraints and columns. It refuses to run while clinical records exist (rows only this
revision can represent): purge them first (they expire after 24 h), so a downgrade never silently drops the protection
of an in-flight retry.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261211_0025"
down_revision = "20261206_0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("idempotency_records", sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT", name="fk_idempotency_records_organization"), nullable=True))
    op.add_column("idempotency_records", sa.Column("result_resource_type", sa.String(40), nullable=True))
    op.add_column("idempotency_records", sa.Column("result_public_id", sa.Uuid(as_uuid=True), nullable=True))
    op.create_check_constraint("ck_idempotency_result_pair", "idempotency_records", "(result_resource_type IS NULL) = (result_public_id IS NULL)")
    op.create_check_constraint("ck_idempotency_single_result", "idempotency_records", "result_appointment_id IS NULL OR result_public_id IS NULL")


def downgrade() -> None:
    bind = op.get_bind()
    remaining = bind.execute(sa.text("SELECT count(*) FROM idempotency_records WHERE result_resource_type IS NOT NULL OR organization_id IS NOT NULL")).scalar()
    if remaining:
        raise RuntimeError("clinical idempotency records exist: purge expired records before downgrading 20261211_0025")
    op.drop_constraint("ck_idempotency_single_result", "idempotency_records", type_="check")
    op.drop_constraint("ck_idempotency_result_pair", "idempotency_records", type_="check")
    op.drop_column("idempotency_records", "result_public_id")
    op.drop_column("idempotency_records", "result_resource_type")
    op.drop_column("idempotency_records", "organization_id")
