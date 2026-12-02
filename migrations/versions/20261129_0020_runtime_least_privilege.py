"""Runtime-role least privilege and RBAC catalog integrity (Lotto 4 / DB-01, DB-02).

The runtime role (API and notification worker) is identified as in 0011/0012: grantees holding INSERT on audit_events
other than the owner. For each:
  - no DELETE/TRUNCATE on any table except DELETE on auth_throttles (throttle reset and stale-bucket cleanup);
  - allergies, medication_statements, problems, appointment_history become append-only (no UPDATE): the services only
    INSERT them;
  - no INSERT on roles, permissions, role_permissions (seeded by migrations only). UPDATE stays granted because the
    per-request authorization guard locks these rows FOR SHARE, which PostgreSQL allows only with UPDATE; actual writes by
    any role other than the table owner are rejected by the rbac_owner_only trigger (row locks do not fire triggers);
  - default privileges of the owner no longer grant DELETE on future tables.
No API path reaches these privileges today (compromise-only hardening). The SQL is frozen here on purpose; the canonical
model for restore/catalog checks lives in app/v2/platform/privileges.py.

Downgrade re-grants exactly what this revision revoked and drops the trigger.
"""
from alembic import op

revision = "20261129_0020"
down_revision = "20261129_0019"
branch_labels = None
depends_on = None

_RUNTIME_ROLES = """
SELECT DISTINCT grantee FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND table_name = 'audit_events' AND privilege_type = 'INSERT' AND grantee <> current_user
"""
# Tables whose runtime DELETE this revision removes (they had SELECT/INSERT/UPDATE/DELETE before, at 0018).
_DELETE_REVOKED = (
    "allergies, appointment_history, appointments, availability_exceptions, availability_templates, care_relationships, "
    "clinical_codes, closure_days, encounter_participants, encounters, healthcare_services, idempotency_records, "
    "invitations, locations, medication_statements, observations, organizations, password_reset_tokens, "
    "patient_account_links, patients_v2, permissions, practitioner_roles, practitioner_services, practitioners, problems, "
    "professional_credentials, role_permissions, roles, rooms, schedule_blocks, sessions, specialties, staff_members, "
    "user_roles, users"
)
_APPEND_ONLY = "allergies, medication_statements, problems, appointment_history"
_RBAC = ("roles", "permissions", "role_permissions")
_RBAC_LIST = ", ".join(_RBAC)


def upgrade():
    op.execute(f"""
DO $$ DECLARE target_role text; BEGIN
  FOR target_role IN {_RUNTIME_ROLES} LOOP
    EXECUTE format('REVOKE DELETE, TRUNCATE ON ALL TABLES IN SCHEMA public FROM %I', target_role);
    EXECUTE format('GRANT DELETE ON TABLE auth_throttles TO %I', target_role);
    EXECUTE format('REVOKE UPDATE ON {_APPEND_ONLY} FROM %I', target_role);
    EXECUTE format('REVOKE INSERT ON {_RBAC_LIST} FROM %I', target_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE DELETE ON TABLES FROM %I', target_role);
  END LOOP;
END $$;
""")
    op.execute("""
CREATE OR REPLACE FUNCTION rbac_owner_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF current_user <> (SELECT pg_get_userbyid(relowner) FROM pg_class WHERE oid = TG_RELID) THEN
    RAISE EXCEPTION 'RBAC catalog is managed by migrations only' USING ERRCODE = '42501';
  END IF;
  RETURN COALESCE(NEW, OLD);
END $$;
""")
    for table in _RBAC:
        op.execute(f"DROP TRIGGER IF EXISTS rbac_owner_only ON {table}")
        op.execute(f"CREATE TRIGGER rbac_owner_only BEFORE INSERT OR UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION rbac_owner_only()")


def downgrade():
    for table in _RBAC:
        op.execute(f"DROP TRIGGER IF EXISTS rbac_owner_only ON {table}")
    op.execute("DROP FUNCTION IF EXISTS rbac_owner_only()")
    op.execute(f"""
DO $$ DECLARE target_role text; BEGIN
  FOR target_role IN {_RUNTIME_ROLES} LOOP
    EXECUTE format('GRANT DELETE ON {_DELETE_REVOKED} TO %I', target_role);
    EXECUTE format('GRANT UPDATE ON {_APPEND_ONLY} TO %I', target_role);
    EXECUTE format('GRANT INSERT ON {_RBAC_LIST} TO %I', target_role);
    EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT DELETE ON TABLES TO %I', target_role);
  END LOOP;
END $$;
""")
