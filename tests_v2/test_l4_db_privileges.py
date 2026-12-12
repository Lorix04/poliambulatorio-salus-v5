"""Lotto 4 B1 — DB-01 / DB-02: least privilege for the runtime role and integrity of the RBAC catalog.

The runtime role (API and worker) keeps exactly the privileges the supported flows use (RUNTIME_TABLE_PRIVILEGES):
no DELETE except auth_throttles, append-only assertion tables and appointment history, no INSERT on the RBAC catalog
and no actual RBAC write (UPDATE stays granted only because the authorization guard locks rows FOR SHARE).
Compromise-only risks (no API path was found that reaches them); verified as the real runtime role.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.v2.platform.config import Settings
from app.v2.platform.database import create_v2_engine
from app.v2.platform.privileges import RUNTIME_TABLE_PRIVILEGES

OPERATIONS = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE")


@pytest.fixture()
def runtime_engine(runtime_settings: Settings):
    engine = create_v2_engine(runtime_settings)
    yield engine
    engine.dispose()


def test_runtime_table_privileges_match_the_canonical_model_exactly(runtime_engine) -> None:
    with runtime_engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT c.relname, " + ", ".join(f"has_table_privilege(current_user, c.oid, '{op}')" for op in OPERATIONS) +
            " FROM pg_class c WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' ORDER BY 1")).all()
    actual = {row[0]: frozenset(op for op, granted in zip(OPERATIONS, row[1:]) if granted) for row in rows}
    assert set(actual) == set(RUNTIME_TABLE_PRIVILEGES), "every table needs an explicit runtime privilege decision"
    differences = {table: (sorted(actual[table]), sorted(RUNTIME_TABLE_PRIVILEGES[table]))
                   for table in actual if actual[table] != RUNTIME_TABLE_PRIVILEGES[table]}
    assert differences == {}


@pytest.mark.parametrize("statement", [
    "DELETE FROM observations WHERE false",
    "DELETE FROM encounters WHERE false",
    "DELETE FROM care_relationships WHERE false",
    "DELETE FROM users WHERE false",
    "DELETE FROM sessions WHERE false",
    # C05.2 ADR-048: the runtime role now holds column-level UPDATE on the lifecycle columns only
    # (RUNTIME_COLUMN_UPDATE_PRIVILEGES, guarded by assertion_lifecycle_guard); the recorded content stays immutable.
    "UPDATE allergies SET note = note WHERE false",
    "UPDATE problems SET note = note WHERE false",
    "UPDATE medication_statements SET dosage_text = dosage_text WHERE false",
    "UPDATE appointment_history SET event_code = event_code WHERE false",
    "INSERT INTO role_permissions (role_id, permission_id) SELECT 1, 1 WHERE false",
    "TRUNCATE auth_throttles",
])
def test_runtime_role_cannot_alter_or_remove_protected_rows(runtime_engine, statement) -> None:
    with runtime_engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        connection.execute(text(statement))
    assert "permission denied" in str(caught.value).lower()


def test_runtime_role_keeps_the_writes_it_needs(runtime_engine) -> None:
    with runtime_engine.begin() as connection:
        connection.execute(text("DELETE FROM auth_throttles WHERE false"))
        connection.execute(text("UPDATE observations SET version = version WHERE false"))
        connection.execute(text("SELECT r.id FROM roles r JOIN role_permissions rp ON rp.role_id = r.id "
                                "JOIN permissions p ON p.id = rp.permission_id LIMIT 1 FOR SHARE OF r, rp, p"))


def test_rbac_catalog_rows_cannot_be_changed_by_the_runtime_role(runtime_engine, identity_database) -> None:
    with runtime_engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        connection.execute(text("UPDATE permissions SET active = active WHERE id = (SELECT min(id) FROM permissions)"))
    assert "managed by migrations" in str(caught.value).lower()
    with identity_database() as db:  # the owner (migrations, tests) is not affected
        db.execute(text("UPDATE permissions SET active = active WHERE id = (SELECT min(id) FROM permissions)"))
        db.rollback()


def test_rbac_owner_check_cannot_be_shadowed_by_a_temporary_pg_class(runtime_engine) -> None:
    # Lotto 4 DB review F1: the temporary schema is searched before pg_catalog for relation names, so an unqualified
    # pg_class inside the trigger function could resolve to a table the runtime session created itself.
    with runtime_engine.connect() as connection:
        transaction = connection.begin()
        try:
            connection.execute(text("CREATE TEMP TABLE pg_class (oid oid, relowner oid) ON COMMIT DROP"))
            connection.execute(text("INSERT INTO pg_temp.pg_class SELECT 'public.permissions'::regclass::oid, r.oid "
                                    "FROM pg_catalog.pg_roles r WHERE r.rolname = current_user"))
            with pytest.raises(DBAPIError) as caught:
                connection.execute(text("UPDATE permissions SET active = active WHERE id = (SELECT min(id) FROM permissions)"))
        finally:
            transaction.rollback()
    assert "managed by migrations" in str(caught.value).lower()


def test_privilege_reset_quotes_sequence_names(identity_database, runtime_settings: Settings) -> None:
    # Lotto 4 DB review F3: sequence names are read from the catalog and must be quoted like the role name.
    from app.v2.platform.privileges import apply_runtime_privileges
    runtime_user = runtime_settings.sqlalchemy_url().username
    with identity_database() as db:
        db.execute(text('CREATE SEQUENCE public."l4 Probe seq"'))
        apply_runtime_privileges(db.connection(), runtime_user)
        granted = db.scalar(text("SELECT has_sequence_privilege(:r, 'public.\"l4 Probe seq\"', 'USAGE')"),
                            {"r": runtime_user})
        db.rollback()  # transactional DDL and grants: nothing persists
    assert granted is True


def test_future_tables_do_not_grant_delete_to_the_runtime_role(identity_database, runtime_settings: Settings) -> None:
    runtime_user = runtime_settings.sqlalchemy_url().username
    with identity_database() as db:
        db.execute(text("CREATE TABLE public.l4_default_privilege_probe (id integer)"))
        granted = db.execute(text("SELECT has_table_privilege(:r, 'public.l4_default_privilege_probe', 'DELETE'), "
                                  "has_table_privilege(:r, 'public.l4_default_privilege_probe', 'INSERT')"),
                             {"r": runtime_user}).one()
        db.rollback()  # transactional DDL: nothing persists
    assert tuple(granted) == (False, True)


def test_post_restore_privilege_reset_reproduces_the_migrated_model(identity_database, runtime_settings: Settings,
                                                                    runtime_engine) -> None:
    # backup/restore use --no-privileges: the restored clone has no runtime grants. apply_runtime_privileges (run by
    # scripts/apply_runtime_privileges_v2.py as the owner) must recreate exactly the model the migrations produce.
    from app.v2.platform.privileges import apply_runtime_privileges
    runtime_user = runtime_settings.sqlalchemy_url().username
    with identity_database() as db:
        db.execute(text(f'REVOKE ALL ON ALL TABLES IN SCHEMA public FROM "{runtime_user}"'))  # simulate the restored state
        apply_runtime_privileges(db.connection(), runtime_user)
        db.commit()
    test_runtime_table_privileges_match_the_canonical_model_exactly(runtime_engine)
    with runtime_engine.connect() as connection:  # column-level audit read used by the services still works
        connection.execute(text("SELECT id, public_id, event_code FROM audit_events LIMIT 1"))
        with pytest.raises(DBAPIError):
            connection.execute(text("SELECT source_ip_hash FROM audit_events LIMIT 1"))
