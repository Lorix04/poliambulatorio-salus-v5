"""One ACTIVE link per document (Lotto 4 / L2-BL-04).

The documented model is "Document XOR Patient/Encounter/ReportVersion" (domain-model.md) and the only code paths that
create links (upload, demo generator) create exactly one. Visibility is the OR of the active links, so a second active
link (bad import, manual SQL, future relink) would let the weakest link open the document (e.g. a draft attachment).

Preflight: if any document already has more than one ACTIVE link the upgrade STOPS with a clear message and changes
nothing; duplicates must be reviewed manually (never revoked automatically). REVOKED links stay unconstrained (history).
Downgrade drops the index only.
"""
import sqlalchemy as sa
from alembic import op

revision = "20261129_0019"
down_revision = "20261129_0018"
branch_labels = None
depends_on = None

DUPLICATE_ACTIVE_LINKS_SQL = (
    "SELECT document_id FROM document_links WHERE status = 'ACTIVE' "
    "GROUP BY document_id HAVING count(*) > 1 ORDER BY document_id LIMIT 20"
)


def assert_no_duplicate_active_links(connection) -> None:
    duplicates = [row[0] for row in connection.execute(sa.text(DUPLICATE_ACTIVE_LINKS_SQL))]
    if duplicates:
        raise RuntimeError(
            "document_links: documents with more than one ACTIVE link found (internal ids "
            f"{duplicates}); review them manually before upgrading. Nothing was changed."
        )


def upgrade():
    assert_no_duplicate_active_links(op.get_bind())
    op.create_index(
        "uq_document_links_one_active", "document_links", ["document_id"], unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )


def downgrade():
    op.drop_index("uq_document_links_one_active", table_name="document_links")
