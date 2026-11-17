"""Post-migration privilege invariants for Platform-owned PostgreSQL objects."""

from __future__ import annotations

from sqlalchemy import Connection


ALEMBIC_VERSION_READ_ONLY_SQL = """
DO $$
DECLARE
    target_role text;
BEGIN
    FOR target_role IN
        SELECT DISTINCT grantee
        FROM information_schema.role_table_grants
        WHERE table_schema = 'public'
          AND table_name = 'alembic_version'
          AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
          AND grantee <> current_user
    LOOP
        EXECUTE format(
            'REVOKE INSERT, UPDATE, DELETE, TRUNCATE '
            'ON TABLE public.alembic_version FROM %%I',
            target_role
        );
    END LOOP;
END
$$;
"""

RESOURCE_OCCUPANCY_READ_ONLY_SQL = """
DO $$
DECLARE
    target_role text;
BEGIN
    IF to_regclass('public.resource_occupancy') IS NULL THEN
        RETURN;
    END IF;
    FOR target_role IN
        SELECT DISTINCT grantee
        FROM information_schema.role_table_grants
        WHERE table_schema = 'public'
          AND table_name = 'resource_occupancy'
          AND privilege_type IN ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')
          AND grantee <> current_user
    LOOP
        EXECUTE format(
            'REVOKE INSERT, UPDATE, DELETE, TRUNCATE '
            'ON TABLE public.resource_occupancy FROM %%I',
            target_role
        );
    END LOOP;
END
$$;
"""


def enforce_alembic_version_read_only(connection: Connection) -> None:
    """Keep Alembic revision writes exclusive to the migration owner."""

    connection.exec_driver_sql(ALEMBIC_VERSION_READ_ONLY_SQL)
    connection.exec_driver_sql(RESOURCE_OCCUPANCY_READ_ONLY_SQL)
