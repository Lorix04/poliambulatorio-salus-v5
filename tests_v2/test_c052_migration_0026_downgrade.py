"""C05.2 ADR-048: migration 20261212_0026 refuses a downgrade that would drop lifecycle data (assessments, verified or
superseded assertions, replacements) or catalog data; without such data it round-trips 0026 -> 0025 -> head and restores
its triggers and column-level UPDATE grants exactly. Runs on the guarded test database only (identity_database clears the
data with TRUNCATE, which fires no row triggers, so the next test starts clean)."""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import text

from tests_v2.test_c052_assertion_lifecycle_service import _allergy, _assess, _world

# C05.2-final (documented adaptation): head moved to 0027 (operation_tokens, ADR-049). Downgrading to 0025 now passes through
# 0027 first; the refusal rolls the whole downgrade back, so operation_tokens and its grants must also survive it, and the
# round trip must restore them exactly (TOKENS below).
HEAD = "20261212_0027"
TRIGGERS = ("SELECT c.relname || '.' || t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid "
            "WHERE NOT t.tgisinternal AND t.tgname LIKE 'assertion%' ORDER BY 1")
GRANTS = ("SELECT grantee || ':' || table_name || '.' || column_name FROM information_schema.column_privileges "
          "WHERE privilege_type = 'UPDATE' AND table_name IN ('allergies', 'problems', 'medication_statements') "
          "AND grantee NOT IN (SELECT tableowner FROM pg_tables WHERE tablename = 'allergies') ORDER BY 1")


TOKENS = ("SELECT 'table:' || coalesce(to_regclass('public.operation_tokens')::text, 'absent') UNION ALL "
          "SELECT grantee || ':' || column_name FROM information_schema.column_privileges "
          "WHERE privilege_type = 'UPDATE' AND table_name = 'operation_tokens' "
          "AND grantee NOT IN (SELECT tableowner FROM pg_tables WHERE tablename = 'operation_tokens') ORDER BY 1")


def _state(factory):
    with factory() as db:
        return (db.scalar(text("SELECT version_num FROM alembic_version")),
                list(db.scalars(text(TRIGGERS))), list(db.scalars(text(GRANTS))), list(db.scalars(text(TOKENS))))


def test_downgrade_is_refused_while_lifecycle_data_exists(identity_database, alembic_config) -> None:
    _fixture, doctor, _appointments, _encounters, clinical, encounter, pen = _world(identity_database)
    allergy = _allergy(identity_database, clinical, doctor, encounter, pen)
    _assess(identity_database, clinical, doctor, encounter, "allergies", allergy.public_id, "VERIFY", 1,
            method_code="CLINICAL_HISTORY_REVIEW", outcome="CONFIRMED")
    before = _state(identity_database)
    with pytest.raises(RuntimeError, match="cannot be downgraded"):
        command.downgrade(alembic_config, "20261211_0025")
    assert _state(identity_database) == before and before[0] == HEAD
    with identity_database() as db:
        assert db.scalar(text("SELECT count(*) FROM assertion_assessments")) == 1


def test_without_lifecycle_data_the_migration_round_trips_and_restores_guards_and_grants(identity_database, alembic_config) -> None:
    before = _state(identity_database)  # the fixture has just cleared every lifecycle and catalog row
    assert before[0] == HEAD and before[1] and before[2] and "table:operation_tokens" in before[3] and len(before[3]) >= 8
    command.downgrade(alembic_config, "20261211_0025")
    revision, triggers, grants, tokens = _state(identity_database)
    assert revision == "20261211_0025" and triggers == [] and grants == [] and tokens == ["table:absent"]
    command.upgrade(alembic_config, "head")
    assert _state(identity_database) == before
