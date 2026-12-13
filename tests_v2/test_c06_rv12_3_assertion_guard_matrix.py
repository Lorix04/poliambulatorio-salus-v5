"""C06 RV12-3 (C05.2 backlog): the trigger edge matrix of migration 0026 on `problems` and `medication_statements` (until C06
it was exercised on `allergies` only), on the real PostgreSQL test database, owner connection.

- content changes, deletes and a version that does not grow by one are refused (23514);
- the edges outside ADR-048 §3 are refused (same paths as the allergy matrix);
- the resolution date (`resolved_at` / `ended_at`) changes only with a resolution;
- RV12-3 second part, CHARACTERIZATION of an OPEN gap: at database level a RESOLVE edge without a resolution date is
  accepted (the service always sets one). Not fixed in C06: it needs a migration, which is not authorized.
Synthetic codes only; no clinical content."""
from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.v2.clinical.models import MedicationStatement, Problem
from app.v2.organization.models import ClinicalCode
from tests_v2.test_clinical_record import NOW, start_context

TABLES = {
    # table: (kind, assessment kind, assessment column, resolved status, date column, payload, model, code category)
    "problems": ("problem", "PROBLEM", "problem_id", "RESOLVED", "resolved_at", {"status": "ACTIVE"}, Problem, "PROBLEM"),
    "medication_statements": ("medication", "MEDICATION", "medication_statement_id", "COMPLETED", "ended_at",
                              {"status": "ACTIVE", "dosage_text": None}, MedicationStatement, "MEDICATION"),
}


def _row(factory, table):
    kind, _ak, _col, _res, _date, payload, model, category = TABLES[table]
    fixture, doctor, _encounters, clinical, encounter, _code_id, _allergy = start_context(factory)
    with factory.begin() as db:
        code = ClinicalCode(organization_id=fixture.organization_id, category=category, system="urn:salus:demo", code=f"RV-{uuid4().hex[:6]}",
                            version_label="1", display="Voce sintetica", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(code); db.flush(); code_id = code.public_id
    with factory() as db:
        created = clinical.create_assertion(db, doctor, kind=kind, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                            payload=payload, request_id=None)
    with factory() as db:
        row = db.scalar(select(model).where(model.public_id == created.public_id))
        return row.id, row.encounter_id, row.recorder_staff_member_id


def _assess(db, table, row_id, encounter_id, staff_id, operation, frm, to, version):
    _kind, assessment_kind, column, *_ = TABLES[table]
    db.execute(text(
        f"INSERT INTO assertion_assessments (assertion_kind, {column}, acting_encounter_id, actor_staff_member_id, operation, "
        "method_code, reason_code, from_status, to_status, from_verification, to_verification, target_version, effective_at, recorded_at) "
        "VALUES (:k, :a, :e, :s, :op, :m, :r, :fs, :ts, :fv, :tv, :v, now(), now())"),
        {"k": assessment_kind, "a": row_id, "e": encounter_id, "s": staff_id, "op": operation,
         "m": "CLINICAL_HISTORY_REVIEW" if operation == "VERIFY" else None, "r": None if operation == "VERIFY" else "TRANSCRIPTION_ERROR",
         "fs": frm[0], "ts": to[0], "fv": frm[1], "tv": to[1], "v": version})


def _change(db, table, row_id, to, version, date_sql=None):
    date_col = TABLES[table][4]
    extra = f", {date_col} = {date_sql}" if date_sql else ""
    db.execute(text(f"UPDATE {table} SET status = :s, verification_status = :v, version = :n{extra} WHERE id = :id"),
               {"s": to[0], "v": to[1], "n": version, "id": row_id})


def _pgcode(caught):
    orig = getattr(caught.value, "orig", None)
    return getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)


def _resolved(table):
    return TABLES[table][3]


@pytest.mark.parametrize("table", list(TABLES))
@pytest.mark.parametrize("statement", [
    "UPDATE {t} SET recorded_at = recorded_at - interval '1 day', version = version + 1 WHERE id = :id",
    "UPDATE {t} SET verification_status = 'CONFIRMED' WHERE id = :id",
    "UPDATE {t} SET verification_status = 'CONFIRMED', version = version + 2 WHERE id = :id",
    "UPDATE {t} SET version = version + 1 WHERE id = :id",
    "DELETE FROM {t} WHERE id = :id",
])
def test_guard_rejects_content_changes_deletes_and_bad_versions(identity_database, table, statement) -> None:
    row_id, *_ = _row(identity_database, table)
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        db.execute(text(statement.format(t=table)), {"id": row_id}); db.flush()
    assert _pgcode(caught) == "23514", caught.value


PATHS = {
    "refuted_then_confirmed": lambda r: [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED")), ("VERIFY", ("ACTIVE", "REFUTED"), ("ACTIVE", "CONFIRMED"))],
    "confirmed_then_refuted": lambda r: [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "CONFIRMED")), ("VERIFY", ("ACTIVE", "CONFIRMED"), ("ACTIVE", "REFUTED"))],
    "verify_after_eie": lambda r: [("ENTER_IN_ERROR", ("ACTIVE", "UNCONFIRMED"), ("ENTERED_IN_ERROR", "UNCONFIRMED")), ("VERIFY", ("ENTERED_IN_ERROR", "UNCONFIRMED"), ("ENTERED_IN_ERROR", "CONFIRMED"))],
    "reopen_after_resolve": lambda r: [("RESOLVE", ("ACTIVE", "UNCONFIRMED"), (r, "UNCONFIRMED")), ("RESOLVE", (r, "UNCONFIRMED"), ("ACTIVE", "UNCONFIRMED"))],
    "resolve_refuted": lambda r: [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED")), ("RESOLVE", ("ACTIVE", "REFUTED"), (r, "REFUTED"))],
}


@pytest.mark.parametrize("table", list(TABLES))
@pytest.mark.parametrize("path", list(PATHS))
def test_guard_refuses_edges_outside_adr_048(identity_database, table, path) -> None:
    row_id, encounter_id, staff_id = _row(identity_database, table)
    steps = PATHS[path](_resolved(table)); version = 1
    with identity_database() as db:
        for operation, frm, to in steps[:-1]:
            version += 1
            _assess(db, table, row_id, encounter_id, staff_id, operation, frm, to, version)
            _change(db, table, row_id, to, version, "now()" if operation == "RESOLVE" else None)
        db.commit()
    operation, frm, to = steps[-1]
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        _assess(db, table, row_id, encounter_id, staff_id, operation, frm, to, version + 1)
        _change(db, table, row_id, to, version + 1)
        db.flush()
    assert _pgcode(caught) == "23514", caught.value


@pytest.mark.parametrize("table", list(TABLES))
def test_resolution_date_changes_only_with_a_resolution(identity_database, table) -> None:
    row_id, encounter_id, staff_id = _row(identity_database, table)
    with identity_database() as db, pytest.raises(DBAPIError) as caught:   # a VERIFY edge that also sets the date: refused
        _assess(db, table, row_id, encounter_id, staff_id, "VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "CONFIRMED"), 2)
        _change(db, table, row_id, ("ACTIVE", "CONFIRMED"), 2, "now()")
        db.flush()
    assert _pgcode(caught) == "23514", caught.value
    with identity_database() as db:                                        # positive control: a resolution with its date commits
        _assess(db, table, row_id, encounter_id, staff_id, "RESOLVE", ("ACTIVE", "UNCONFIRMED"), (_resolved(table), "UNCONFIRMED"), 2)
        _change(db, table, row_id, (_resolved(table), "UNCONFIRMED"), 2, "now() - interval '1 hour'")
        db.commit()


@pytest.mark.parametrize("table", list(TABLES))
def test_rv12_3_gap_resolve_without_a_date_is_accepted_at_database_level(identity_database, table) -> None:
    """CHARACTERIZATION of an OPEN gap (RV12-3, C08 schema hardening): the database does not require the resolution date
    on a RESOLVE edge; only the service sets it. If this test starts failing, the gap was closed: update the backlog."""
    row_id, encounter_id, staff_id = _row(identity_database, table)
    date_col = TABLES[table][4]
    with identity_database() as db:
        _assess(db, table, row_id, encounter_id, staff_id, "RESOLVE", ("ACTIVE", "UNCONFIRMED"), (_resolved(table), "UNCONFIRMED"), 2)
        _change(db, table, row_id, (_resolved(table), "UNCONFIRMED"), 2)
        db.commit()
    with identity_database() as db:
        assert db.execute(text(f"SELECT status, {date_col} FROM {table} WHERE id = :id"), {"id": row_id}).one() == (_resolved(table), None)
