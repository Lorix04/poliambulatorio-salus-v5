"""C05.2 ADR-048: clinical assertion lifecycle (verify, correct, invalidate, resolve) and controlled catalogs.

Necessity. Allergies, problems and declared medications are append-only for the runtime role: a doctor cannot verify,
correct, invalidate or resolve them, so an allergy known only from an invalidated encounter stays «da verificare»
forever (CS-02/MB-01, High). Observation units and report types are free (D-15).

Change (expand only, backward compatible).
- allergies, problems, medication_statements: `verification_status` NOT NULL DEFAULT 'UNCONFIRMED' (existing rows are
  never confirmed implicitly), `replaces_<kind>_id` (same patient through a composite FK, never itself, at most once),
  status vocabularies gain SUPERSEDED. The active-allergy unique index ignores REFUTED rows.
- Guard trigger (BEFORE UPDATE OR DELETE): no delete; content immutable (generic to_jsonb comparison); version + 1;
  only the (status, verification) edges of ADR-048 §3. A deferred constraint trigger requires, at commit, the
  assertion_assessments row of every lifecycle change.
- assertion_assessments: append-only history of the four operations (exactly one target, no free text).
- observation_definitions (+ observation_definition_units) and report_types per organization; no content is seeded here
  (QA/demo seed only, outside migrations, pending clinical validation).
- Runtime role: column-level UPDATE on the lifecycle columns only (enough for FOR UPDATE, never for content);
  SELECT, INSERT on assertion_assessments; SELECT only on the catalogs. The canonical model is privileges.py
  (RUNTIME_TABLE_PRIVILEGES + RUNTIME_COLUMN_UPDATE_PRIVILEGES); the SQL here is frozen on purpose.

Rollback. downgrade refuses (before any DDL) while data only this revision can represent exists: assessments,
non-UNCONFIRMED verification, SUPERSEDED status, replacements, catalog rows.
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0026"
down_revision = "20261211_0025"
branch_labels = None
depends_on = None

_RUNTIME_ROLES = """
SELECT DISTINCT grantee FROM information_schema.role_table_grants
WHERE table_schema = 'public' AND table_name = 'audit_events' AND privilege_type = 'INSERT' AND grantee <> current_user
"""
# table -> (kind, status column, terminal "resolved" status, date column of the resolution or None, replaces column)
_TABLES = {
    "allergies": ("ALLERGY", "clinical_status", "RESOLVED", None, "replaces_allergy_id"),
    "problems": ("PROBLEM", "status", "RESOLVED", "resolved_at", "replaces_problem_id"),
    "medication_statements": ("MEDICATION", "status", "COMPLETED", "ended_at", "replaces_medication_statement_id"),
}
_OLD_STATUS = {
    "allergies": "('ACTIVE','RESOLVED','ENTERED_IN_ERROR')",
    "problems": "('ACTIVE','RESOLVED','ENTERED_IN_ERROR')",
    "medication_statements": "('ACTIVE','COMPLETED','ENTERED_IN_ERROR')",
}
_STATUS_CHECK = {"allergies": "ck_allergies_status", "problems": "ck_problems_status", "medication_statements": "ck_medication_statements_status"}


def _lifecycle_columns(table: str) -> list[str]:
    _kind, status, _resolved, date_column, _replaces = _TABLES[table]
    return [status, "verification_status", "version"] + ([date_column] if date_column else [])


def upgrade() -> None:
    for table, (_kind, status, _resolved, _date, replaces) in _TABLES.items():
        op.add_column(table, sa.Column("verification_status", sa.String(24), nullable=False, server_default=sa.text("'UNCONFIRMED'")))
        op.create_check_constraint(f"ck_{table}_verification", table, "verification_status IN ('UNCONFIRMED','CONFIRMED','REFUTED')")
        op.add_column(table, sa.Column(replaces, sa.BigInteger(), nullable=True))
        op.create_unique_constraint(f"uq_{table}_patient_id", table, ["patient_id", "id"])
        op.create_unique_constraint(f"uq_{table}_{replaces}", table, [replaces])
        op.create_foreign_key(f"fk_{table}_replaces_same_patient", table, table, ["patient_id", replaces], ["patient_id", "id"], ondelete="RESTRICT")
        op.create_check_constraint(f"ck_{table}_replaces_other", table, f"{replaces} IS NULL OR {replaces} <> id")
        op.drop_constraint(_STATUS_CHECK[table], table, type_="check")
        op.create_check_constraint(_STATUS_CHECK[table], table, f"{status} IN {_OLD_STATUS[table][:-1]},'SUPERSEDED')")

    # The active-allergy unique index ignores REFUTED rows (a refuted allergen can be recorded again): new, then old.
    op.execute("CREATE UNIQUE INDEX uq_allergies_active_coded_item_v2 ON allergies (patient_id, clinical_code_id) "
               "WHERE assertion = 'PRESENT' AND clinical_status = 'ACTIVE' AND clinical_code_id IS NOT NULL AND verification_status <> 'REFUTED'")
    op.execute("DROP INDEX uq_allergies_active_coded_item")
    op.execute("ALTER INDEX uq_allergies_active_coded_item_v2 RENAME TO uq_allergies_active_coded_item")

    op.create_table(
        "assertion_assessments",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(as_uuid=True), nullable=False, unique=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("assertion_kind", sa.String(24), nullable=False),
        sa.Column("allergy_id", sa.BigInteger(), sa.ForeignKey("allergies.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("problem_id", sa.BigInteger(), sa.ForeignKey("problems.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("medication_statement_id", sa.BigInteger(), sa.ForeignKey("medication_statements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("acting_encounter_id", sa.BigInteger(), sa.ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("actor_staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("operation", sa.String(24), nullable=False),
        sa.Column("method_code", sa.String(64), nullable=True),
        sa.Column("reason_code", sa.String(64), nullable=True),
        sa.Column("from_status", sa.String(24), nullable=False),
        sa.Column("to_status", sa.String(24), nullable=False),
        sa.Column("from_verification", sa.String(24), nullable=False),
        sa.Column("to_verification", sa.String(24), nullable=False),
        sa.Column("target_version", sa.BigInteger(), nullable=False),
        sa.Column("replacement_allergy_id", sa.BigInteger(), sa.ForeignKey("allergies.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("replacement_problem_id", sa.BigInteger(), sa.ForeignKey("problems.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("replacement_medication_statement_id", sa.BigInteger(), sa.ForeignKey("medication_statements.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("effective_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("assertion_kind IN ('ALLERGY','PROBLEM','MEDICATION')", name="ck_assertion_assessments_kind"),
        sa.CheckConstraint("operation IN ('VERIFY','CORRECT','ENTER_IN_ERROR','RESOLVE')", name="ck_assertion_assessments_operation"),
        sa.CheckConstraint("num_nonnulls(allergy_id, problem_id, medication_statement_id) = 1", name="ck_assertion_assessments_one_target"),
        sa.CheckConstraint("(assertion_kind = 'ALLERGY') = (allergy_id IS NOT NULL) AND (assertion_kind = 'PROBLEM') = (problem_id IS NOT NULL) "
                           "AND (assertion_kind = 'MEDICATION') = (medication_statement_id IS NOT NULL)", name="ck_assertion_assessments_kind_target"),
        sa.CheckConstraint("(operation = 'CORRECT') = (num_nonnulls(replacement_allergy_id, replacement_problem_id, replacement_medication_statement_id) = 1) "
                           "AND num_nonnulls(replacement_allergy_id, replacement_problem_id, replacement_medication_statement_id) <= 1", name="ck_assertion_assessments_replacement"),
        sa.CheckConstraint("(replacement_allergy_id IS NULL OR assertion_kind = 'ALLERGY') AND (replacement_problem_id IS NULL OR assertion_kind = 'PROBLEM') "
                           "AND (replacement_medication_statement_id IS NULL OR assertion_kind = 'MEDICATION')", name="ck_assertion_assessments_replacement_kind"),
        sa.CheckConstraint("operation <> 'VERIFY' OR method_code IS NOT NULL", name="ck_assertion_assessments_method"),
        sa.CheckConstraint("operation NOT IN ('CORRECT','ENTER_IN_ERROR') OR reason_code IS NOT NULL", name="ck_assertion_assessments_reason"),
        sa.CheckConstraint("target_version > 1", name="ck_assertion_assessments_version"),
    )
    for column in ("allergy_id", "problem_id", "medication_statement_id"):
        op.create_index(f"uq_assertion_assessments_{column}_version", "assertion_assessments", [column, "target_version"], unique=True,
                        postgresql_where=sa.text(f"{column} IS NOT NULL"))
    op.create_index("ix_assertion_assessments_acting_encounter", "assertion_assessments", ["acting_encounter_id"])

    op.create_table(
        "observation_definitions",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(as_uuid=True), nullable=False, unique=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("clinical_code_id", sa.BigInteger(), sa.ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("value_type", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("value_type IN ('QUANTITY','TEXT','BOOLEAN')", name="ck_observation_definitions_value_type"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="ck_observation_definitions_status"),
        sa.UniqueConstraint("organization_id", "clinical_code_id", name="uq_observation_definitions_code"),
    )
    op.create_table(
        "observation_definition_units",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("definition_id", sa.BigInteger(), sa.ForeignKey("observation_definitions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("unit_code", sa.String(32), nullable=False),
        sa.CheckConstraint("length(unit_code) > 0", name="ck_observation_definition_units_code"),
        sa.UniqueConstraint("definition_id", "unit_code", name="uq_observation_definition_units"),
    )
    op.create_table(
        "report_types",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("public_id", sa.Uuid(as_uuid=True), nullable=False, unique=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("label", sa.String(120), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("code ~ '^[A-Z0-9_]+$'", name="ck_report_types_code"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE')", name="ck_report_types_status"),
        sa.UniqueConstraint("organization_id", "code", name="uq_report_types_code"),
    )

    op.execute("""
CREATE FUNCTION assertion_lifecycle_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE
  status_col text; resolved text; date_col text; keys text[];
  old_s text; new_s text; old_v text; new_v text; edge boolean := false; resolve_edge boolean := false;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'clinical assertions are never deleted (ADR-048)' USING ERRCODE = '23514';
  END IF;
  IF TG_TABLE_NAME = 'allergies' THEN status_col := 'clinical_status'; resolved := 'RESOLVED'; date_col := NULL;
  ELSIF TG_TABLE_NAME = 'problems' THEN status_col := 'status'; resolved := 'RESOLVED'; date_col := 'resolved_at';
  ELSE status_col := 'status'; resolved := 'COMPLETED'; date_col := 'ended_at';
  END IF;
  keys := ARRAY[status_col, 'verification_status', 'version'] || CASE WHEN date_col IS NULL THEN ARRAY[]::text[] ELSE ARRAY[date_col] END;
  IF (to_jsonb(NEW) - keys) IS DISTINCT FROM (to_jsonb(OLD) - keys) THEN
    RAISE EXCEPTION 'clinical assertion content is immutable (ADR-048)' USING ERRCODE = '23514';
  END IF;
  IF NEW.version IS DISTINCT FROM OLD.version + 1 THEN
    RAISE EXCEPTION 'clinical assertion version must grow by one' USING ERRCODE = '23514';
  END IF;
  old_s := to_jsonb(OLD) ->> status_col; new_s := to_jsonb(NEW) ->> status_col;
  old_v := OLD.verification_status; new_v := NEW.verification_status;
  IF old_s = 'ACTIVE' AND old_v = 'UNCONFIRMED' AND new_s = 'ACTIVE' AND new_v IN ('CONFIRMED','REFUTED') THEN edge := true;              -- A VERIFY
  ELSIF old_s = 'ACTIVE' AND old_v IN ('UNCONFIRMED','CONFIRMED') AND new_s = 'SUPERSEDED' AND new_v = old_v THEN edge := true;         -- B CORRECT
  ELSIF old_s = 'ACTIVE' AND old_v IN ('UNCONFIRMED','CONFIRMED') AND new_s = resolved AND new_v = old_v THEN edge := true; resolve_edge := true; -- D RESOLVE
  ELSIF old_s NOT IN ('ENTERED_IN_ERROR','SUPERSEDED') AND new_s = 'ENTERED_IN_ERROR' AND new_v = old_v THEN edge := true;           -- C ENTER_IN_ERROR
  END IF;
  IF NOT edge THEN
    RAISE EXCEPTION 'clinical assertion transition % / % -> % / % is not allowed (ADR-048)', old_s, old_v, new_s, new_v USING ERRCODE = '23514';
  END IF;
  IF date_col IS NOT NULL AND NOT resolve_edge AND (to_jsonb(NEW) -> date_col) IS DISTINCT FROM (to_jsonb(OLD) -> date_col) THEN
    RAISE EXCEPTION 'resolution date changes only with a resolution (ADR-048)' USING ERRCODE = '23514';
  END IF;
  RETURN NEW;
END $$;
""")
    op.execute("""
CREATE FUNCTION assertion_lifecycle_assessed() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE target_col text; status_value text; found boolean;
BEGIN
  target_col := CASE TG_TABLE_NAME WHEN 'allergies' THEN 'allergy_id' WHEN 'problems' THEN 'problem_id' ELSE 'medication_statement_id' END;
  status_value := CASE TG_TABLE_NAME WHEN 'allergies' THEN to_jsonb(NEW) ->> 'clinical_status' ELSE to_jsonb(NEW) ->> 'status' END;
  EXECUTE format('SELECT EXISTS (SELECT 1 FROM public.assertion_assessments WHERE %I = $1 AND target_version = $2 AND to_status = $3 AND to_verification = $4)', target_col)
    INTO found USING NEW.id, NEW.version, status_value, NEW.verification_status;
  IF NOT found THEN
    RAISE EXCEPTION 'clinical assertion change without its assessment record (ADR-048)' USING ERRCODE = '23514';
  END IF;
  RETURN NULL;
END $$;
""")
    # RV03 F1: rows are born UNCONFIRMED at version 1 with a creation status; a replacement may only point at an origin
    # already SUPERSEDED in this transaction (B CORRECT), never at a live row.
    op.execute("""
CREATE FUNCTION assertion_insert_guard() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
DECLARE status_value text; resolved text; replaces_col text; origin_id bigint; origin_status text;
BEGIN
  IF TG_TABLE_NAME = 'allergies' THEN status_value := NEW.clinical_status; resolved := 'RESOLVED'; replaces_col := 'replaces_allergy_id';
  ELSIF TG_TABLE_NAME = 'problems' THEN status_value := to_jsonb(NEW) ->> 'status'; resolved := 'RESOLVED'; replaces_col := 'replaces_problem_id';
  ELSE status_value := to_jsonb(NEW) ->> 'status'; resolved := 'COMPLETED'; replaces_col := 'replaces_medication_statement_id';
  END IF;
  IF NEW.verification_status IS DISTINCT FROM 'UNCONFIRMED' OR NEW.version IS DISTINCT FROM 1 OR status_value NOT IN ('ACTIVE', resolved) THEN
    RAISE EXCEPTION 'a clinical assertion is recorded unconfirmed, at version 1, with a creation status (ADR-048)' USING ERRCODE = '23514';
  END IF;
  origin_id := (to_jsonb(NEW) ->> replaces_col)::bigint;
  IF origin_id IS NOT NULL THEN
    IF status_value <> 'ACTIVE' THEN
      RAISE EXCEPTION 'a replacement is recorded active (ADR-048)' USING ERRCODE = '23514';
    END IF;
    EXECUTE format('SELECT %s FROM public.%I WHERE id = $1', CASE WHEN TG_TABLE_NAME = 'allergies' THEN 'clinical_status' ELSE 'status' END, TG_TABLE_NAME)
      INTO origin_status USING origin_id;
    IF origin_status IS DISTINCT FROM 'SUPERSEDED' THEN
      RAISE EXCEPTION 'a replacement may only replace a superseded assertion (ADR-048)' USING ERRCODE = '23514';
    END IF;
  END IF;
  RETURN NEW;
END $$;
""")
    op.execute("""
CREATE FUNCTION assertion_assessment_append_only() RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
  RAISE EXCEPTION 'assertion assessments are append-only (ADR-048)' USING ERRCODE = '23514';
END $$;
""")
    for table in _TABLES:
        op.execute(f"CREATE TRIGGER assertion_lifecycle_guard BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION assertion_lifecycle_guard()")
        op.execute(f"CREATE TRIGGER assertion_insert_guard BEFORE INSERT ON {table} FOR EACH ROW EXECUTE FUNCTION assertion_insert_guard()")
        op.execute(f"CREATE CONSTRAINT TRIGGER assertion_lifecycle_assessed AFTER UPDATE ON {table} DEFERRABLE INITIALLY DEFERRED "
                   "FOR EACH ROW EXECUTE FUNCTION assertion_lifecycle_assessed()")
    op.execute("CREATE TRIGGER assertion_assessment_append_only BEFORE UPDATE OR DELETE ON assertion_assessments "
               "FOR EACH ROW EXECUTE FUNCTION assertion_assessment_append_only()")

    grants = "\n".join(
        f"    EXECUTE format('GRANT UPDATE ({', '.join(_lifecycle_columns(table))}) ON {table} TO %I', target_role);" for table in _TABLES)
    op.execute(f"""
DO $$ DECLARE target_role text; BEGIN
  FOR target_role IN {_RUNTIME_ROLES} LOOP
{grants}
    EXECUTE format('REVOKE ALL ON assertion_assessments FROM %I', target_role);
    EXECUTE format('GRANT SELECT, INSERT ON assertion_assessments TO %I', target_role);
    EXECUTE format('REVOKE ALL ON observation_definitions, observation_definition_units, report_types FROM %I', target_role);
    EXECUTE format('GRANT SELECT ON observation_definitions, observation_definition_units, report_types TO %I', target_role);
  END LOOP;
END $$;
""")


def downgrade() -> None:
    bind = op.get_bind()
    checks = [
        "SELECT count(*) FROM assertion_assessments",
        "SELECT count(*) FROM observation_definitions",
        "SELECT count(*) FROM observation_definition_units",
        "SELECT count(*) FROM report_types",
    ]
    for table, (_kind, status, _resolved, _date, replaces) in _TABLES.items():
        checks.append(f"SELECT count(*) FROM {table} WHERE verification_status <> 'UNCONFIRMED' OR {status} = 'SUPERSEDED' OR {replaces} IS NOT NULL")
    for statement in checks:
        if bind.execute(sa.text(statement)).scalar():
            raise RuntimeError("ADR-048 lifecycle or catalog data exists: 20261212_0026 cannot be downgraded without losing it")
    op.execute(f"""
DO $$ DECLARE target_role text; BEGIN
  FOR target_role IN {_RUNTIME_ROLES} LOOP
    EXECUTE format('REVOKE UPDATE ON allergies, problems, medication_statements FROM %I', target_role);
  END LOOP;
END $$;
""")
    op.execute("DROP TRIGGER assertion_assessment_append_only ON assertion_assessments")
    for table in _TABLES:
        op.execute(f"DROP TRIGGER assertion_lifecycle_assessed ON {table}")
        op.execute(f"DROP TRIGGER assertion_lifecycle_guard ON {table}")
        op.execute(f"DROP TRIGGER assertion_insert_guard ON {table}")
    op.execute("DROP FUNCTION assertion_assessment_append_only()")
    op.execute("DROP FUNCTION assertion_lifecycle_assessed()")
    op.execute("DROP FUNCTION assertion_lifecycle_guard()")
    op.execute("DROP FUNCTION assertion_insert_guard()")
    op.drop_table("report_types")
    op.drop_table("observation_definition_units")
    op.drop_table("observation_definitions")
    op.drop_table("assertion_assessments")
    op.execute("CREATE UNIQUE INDEX uq_allergies_active_coded_item_v1 ON allergies (patient_id, clinical_code_id) "
               "WHERE assertion = 'PRESENT' AND clinical_status = 'ACTIVE' AND clinical_code_id IS NOT NULL")
    op.execute("DROP INDEX uq_allergies_active_coded_item")
    op.execute("ALTER INDEX uq_allergies_active_coded_item_v1 RENAME TO uq_allergies_active_coded_item")
    for table, (_kind, status, _resolved, _date, replaces) in _TABLES.items():
        op.drop_constraint(_STATUS_CHECK[table], table, type_="check")
        op.create_check_constraint(_STATUS_CHECK[table], table, f"{status} IN {_OLD_STATUS[table]}")
        op.drop_constraint(f"ck_{table}_replaces_other", table, type_="check")
        op.drop_constraint(f"fk_{table}_replaces_same_patient", table, type_="foreignkey")
        op.drop_constraint(f"uq_{table}_{replaces}", table, type_="unique")
        op.drop_constraint(f"uq_{table}_patient_id", table, type_="unique")
        op.drop_column(table, replaces)
        op.drop_constraint(f"ck_{table}_verification", table, type_="check")
        op.drop_column(table, "verification_status")
