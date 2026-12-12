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


# --- Lotto 4 / DB-01, DB-02: canonical runtime-role privilege model ---------------------------------------------------
# Table-level privileges the runtime role (API and notification worker) needs for the supported flows, after migration
# 20261129_0020. Used by the catalog test and by scripts/apply_runtime_privileges_v2.py after a restore (backup/restore use
# --no-privileges, so a restored database carries no runtime grants at all). Migrations keep their own frozen SQL.
#  - DELETE only on auth_throttles (throttle reset and stale-bucket cleanup);
#  - appointment_history is append-only for the runtime role (INSERT, no UPDATE/DELETE); the assertion tables keep
#    table-level INSERT and get UPDATE only on their lifecycle columns (C05.2 RUNTIME_COLUMN_UPDATE_PRIVILEGES, guarded by
#    the assertion_lifecycle_guard / assertion_insert_guard triggers); assertion_assessments is append-only;
#  - RBAC catalog: SELECT plus UPDATE solely because the per-request guard locks rows FOR SHARE (PostgreSQL requires
#    UPDATE for row locks); any actual write by a non-owner is rejected by the rbac_owner_only trigger;
#  - audit_events: INSERT plus column-level SELECT of AUDIT_EVENTS_RUNTIME_COLUMNS (never source_ip_hash/actor_session_id).
_SIU = frozenset({"SELECT", "INSERT", "UPDATE"})
_SI = frozenset({"SELECT", "INSERT"})
RUNTIME_TABLE_PRIVILEGES: dict[str, frozenset[str]] = {
    "alembic_version": frozenset({"SELECT"}),
    "allergies": _SI, "medication_statements": _SI, "problems": _SI, "appointment_history": _SI,
    "appointments": _SIU, "audit_events": frozenset({"INSERT"}),
    # C02 / ADR-042: MFA storage, soft revocation (runtime never deletes factors, codes or challenges).
    "mfa_factors": _SIU,
    "mfa_recovery_codes": _SIU,
    "mfa_challenges": _SIU,
    "auth_throttles": frozenset({"SELECT", "INSERT", "UPDATE", "DELETE"}),
    "availability_exceptions": _SIU, "availability_templates": _SIU, "care_relationships": _SIU, "clinical_codes": _SIU,
    "closure_days": _SIU, "consent_records": _SI, "document_links": _SIU, "documents": _SIU,
    "encounter_participants": _SIU, "encounters": _SIU, "healthcare_services": _SIU, "idempotency_records": _SIU,
    "invitations": _SIU, "legacy_provenance": frozenset(), "locations": _SIU, "migration_batches": frozenset(),
    "notifications": _SIU, "observations": _SIU, "organizations": _SIU, "outbox_events": _SIU,
    "password_reset_tokens": _SIU, "patient_account_links": _SIU, "patients_v2": _SIU,
    "permissions": frozenset({"SELECT", "UPDATE"}), "role_permissions": frozenset({"SELECT", "UPDATE"}),
    "roles": frozenset({"SELECT", "UPDATE"}),
    "practitioner_roles": _SIU, "practitioner_services": _SIU, "practitioners": _SIU, "privacy_notice_versions": _SIU,
    "professional_credentials": _SIU, "report_versions": _SIU, "reports": _SIU, "resource_occupancy": frozenset({"SELECT"}),
    "rooms": _SIU, "schedule_blocks": _SIU, "sessions": _SIU, "specialties": _SIU, "staff_members": _SIU,
    "user_roles": _SIU, "users": _SIU,
    # C05.2 ADR-048: append-only assessment history; catalogs are read-only for the runtime role (seeded by the owner).
    "assertion_assessments": _SI,
    "observation_definitions": frozenset({"SELECT"}), "observation_definition_units": frozenset({"SELECT"}),
    "report_types": frozenset({"SELECT"}),
    # C05.2-final ADR-049: operation tokens (no DELETE: the owner purges after retain_until, C08).
    "operation_tokens": _SI,
}
# C05.2 ADR-048 §1: column-level UPDATE on the lifecycle columns of the (otherwise append-only) assertion tables. Enough
# for SELECT ... FOR UPDATE and for the verify/correct/invalidate/resolve transitions; content columns stay immutable
# (also guarded by the assertion_lifecycle_guard trigger). Re-granted by apply_runtime_privileges after REVOKE ALL.
RUNTIME_COLUMN_UPDATE_PRIVILEGES: dict[str, tuple[str, ...]] = {
    "allergies": ("clinical_status", "verification_status", "version"),
    "problems": ("status", "verification_status", "version", "resolved_at"),
    "medication_statements": ("status", "verification_status", "version", "ended_at"),
    # C05.2-final ADR-049: token lifecycle only (binding columns immutable, also guarded by operation_token_transition_guard).
    "operation_tokens": ("status", "request_fingerprint", "result_resource_type", "result_public_id", "consumed_at", "cancelled_at",
                         "acknowledged_at"),
}
AUDIT_EVENTS_RUNTIME_COLUMNS = ("id", "public_id", "occurred_at", "event_code", "outcome", "actor_user_id",
                                "active_role_code", "target_type", "target_public_id", "request_id", "metadata_json",
                                "schema_version")
RUNTIME_SEQUENCE_EXCLUSIONS = frozenset({"migration_batches_id_seq", "legacy_provenance_id_seq"})


def apply_runtime_privileges(connection: Connection, runtime_role: str) -> None:
    """Reset the runtime role's privileges to the canonical model (e.g. after a restore with --no-privileges).

    Must run as the schema owner. Revokes everything first, so a blanket GRANT done by an operator is also undone."""
    from sqlalchemy import text

    role = connection.execute(text("SELECT quote_ident(rolname) FROM pg_roles WHERE rolname = :r"), {"r": runtime_role}).scalar()
    if role is None:
        raise ValueError("runtime role does not exist")
    tables = set(connection.execute(text(
        "SELECT relname FROM pg_class WHERE relnamespace = 'public'::regnamespace AND relkind = 'r'")).scalars())
    unknown = tables - set(RUNTIME_TABLE_PRIVILEGES)
    if unknown:
        raise ValueError(f"tables without a runtime privilege decision: {sorted(unknown)}")
    connection.exec_driver_sql(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {role}")
    connection.exec_driver_sql(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {role}")
    connection.exec_driver_sql(f"GRANT USAGE ON SCHEMA public TO {role}")
    for table in sorted(tables):
        operations = RUNTIME_TABLE_PRIVILEGES[table]
        if operations:
            connection.exec_driver_sql(f"GRANT {', '.join(sorted(operations))} ON TABLE public.{table} TO {role}")
    for table, columns in sorted(RUNTIME_COLUMN_UPDATE_PRIVILEGES.items()):
        if table in tables:
            connection.exec_driver_sql(f"GRANT UPDATE ({', '.join(columns)}) ON TABLE public.{table} TO {role}")
    if "audit_events" in tables:
        connection.exec_driver_sql(
            f"GRANT SELECT ({', '.join(AUDIT_EVENTS_RUNTIME_COLUMNS)}) ON TABLE public.audit_events TO {role}")
    sequences = connection.execute(text(
        "SELECT relname, quote_ident(relname) FROM pg_class "
        "WHERE relnamespace = 'public'::regnamespace AND relkind = 'S'")).all()
    for name, quoted in sorted(sequences):
        if name not in RUNTIME_SEQUENCE_EXCLUSIONS:
            connection.exec_driver_sql(f"GRANT USAGE, SELECT ON SEQUENCE public.{quoted} TO {role}")
