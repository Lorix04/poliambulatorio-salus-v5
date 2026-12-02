"""Pin the search_path of the RBAC owner-only trigger function (Lotto 4, DB review F1).

0020 created rbac_owner_only() with an unqualified pg_class and no search_path. The session's temporary schema is
searched before pg_catalog for relation names, so a role holding TEMP (PUBLIC by default) could create its own temporary
pg_class and make the owner check pass. 0020 is already applied, so it is not edited: this revision replaces the
function with one that names pg_catalog explicitly and pins search_path = pg_catalog, pg_temp (pg_temp last), as the
SECURITY DEFINER functions of 0006 already do. Triggers keep pointing to the same function (CREATE OR REPLACE).

Downgrade restores the 0020 body exactly.
"""
from alembic import op

revision = "20261202_0021"
down_revision = "20261129_0020"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
CREATE OR REPLACE FUNCTION rbac_owner_only() RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  IF current_user <> (SELECT pg_catalog.pg_get_userbyid(c.relowner) FROM pg_catalog.pg_class c WHERE c.oid = TG_RELID) THEN
    RAISE EXCEPTION 'RBAC catalog is managed by migrations only' USING ERRCODE = '42501';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
""")


def downgrade():
    op.execute("ALTER FUNCTION rbac_owner_only() RESET search_path")
    op.execute("""
CREATE OR REPLACE FUNCTION rbac_owner_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = TG_RELID) THEN
    RAISE EXCEPTION 'RBAC catalog is managed by migrations only' USING ERRCODE = '42501';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
""")
