"""C05.2 ADR-048 §1 — migration 0026 schema for the clinical assertion lifecycle (allergies, problems, medications).

Contract under test (real PostgreSQL, owner and runtime roles):
- `verification_status` NOT NULL DEFAULT UNCONFIRMED; existing/new rows are never confirmed implicitly;
- the runtime role keeps table-level SELECT, INSERT and gets UPDATE only on the lifecycle columns
  (RUNTIME_COLUMN_UPDATE_PRIVILEGES), enough to lock a row FOR UPDATE, never enough to rewrite content;
- the guard trigger rejects (23514) content changes, deletes, a version that does not grow by one and any edge not in
  ADR-048 §3, also for the owner;
- a deferred constraint trigger refuses, at commit, a lifecycle change without its `assertion_assessments` row;
- `assertion_assessments` is append-only and targets exactly one assertion;
- the active-allergy unique index ignores REFUTED rows.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.v2.clinical.models import Allergy
from app.v2.platform.config import Settings
from app.v2.platform.database import create_v2_engine
from app.v2.platform.privileges import RUNTIME_COLUMN_UPDATE_PRIVILEGES
from tests_v2.test_clinical_record import start_context

LIFECYCLE_TABLES = ("allergies", "problems", "medication_statements")


@pytest.fixture()
def runtime_engine(runtime_settings: Settings):
    engine = create_v2_engine(runtime_settings)
    yield engine
    engine.dispose()


def _allergy(factory):
    fixture, doctor, _encounters, clinical, encounter, _code_id, allergy_code = start_context(factory)
    with factory() as db:
        row = clinical.create_assertion(db, doctor, kind="allergy", encounter_public_id=encounter.public_id, clinical_code_public_id=allergy_code,
                                        payload={"assertion": "PRESENT", "clinical_status": "ACTIVE"}, request_id=None)
    with factory() as db:
        allergy = db.scalar(select(Allergy).where(Allergy.public_id == row.public_id))
        return allergy.id, allergy.encounter_id, allergy.recorder_staff_member_id, allergy.clinical_code_id, allergy.patient_id


def _assess(db, allergy_id, encounter_id, staff_id, operation, frm, to, version):
    db.execute(text(
        "INSERT INTO assertion_assessments (assertion_kind, allergy_id, acting_encounter_id, actor_staff_member_id, operation, "
        "method_code, reason_code, from_status, to_status, from_verification, to_verification, target_version, effective_at, recorded_at) "
        "VALUES ('ALLERGY', :a, :e, :s, :op, :m, :r, :fs, :ts, :fv, :tv, :v, now(), now())"),
        {"a": allergy_id, "e": encounter_id, "s": staff_id, "op": operation, "m": "CLINICAL_HISTORY_REVIEW" if operation == "VERIFY" else None,
         "r": None if operation == "VERIFY" else "TRANSCRIPTION_ERROR", "fs": frm[0], "ts": to[0], "fv": frm[1], "tv": to[1], "v": version})


def _change(db, allergy_id, to, version):
    db.execute(text("UPDATE allergies SET clinical_status = :s, verification_status = :v, version = :n WHERE id = :id"),
               {"s": to[0], "v": to[1], "n": version, "id": allergy_id})


def _pgcode(caught) -> str | None:
    return getattr(getattr(caught.value, "orig", None), "sqlstate", None) or getattr(getattr(caught.value, "orig", None), "pgcode", None)


def test_runtime_column_update_privileges_match_the_canonical_map(runtime_engine) -> None:
    with runtime_engine.connect() as connection:
        rows = connection.execute(text(
            "SELECT table_name, column_name FROM information_schema.column_privileges "
            "WHERE grantee = current_user AND privilege_type = 'UPDATE' AND table_schema = 'public' "
            "AND table_name = ANY(:tables)"), {"tables": list(RUNTIME_COLUMN_UPDATE_PRIVILEGES)}).all()
    # C05.2-final (documented adaptation): the canonical map now also holds operation_tokens (ADR-049); the query covers every
    # table of the map instead of the three lifecycle tables, so the comparison also pins the token lifecycle grants.
    actual: dict[str, set[str]] = {}
    for table, column in rows:
        actual.setdefault(table, set()).add(column)
    assert actual == {table: set(columns) for table, columns in RUNTIME_COLUMN_UPDATE_PRIVILEGES.items()}


@pytest.mark.parametrize("statement", [
    "UPDATE allergies SET note = note WHERE false",
    "UPDATE allergies SET clinical_code_id = clinical_code_id WHERE false",
    "UPDATE allergies SET assertion = assertion WHERE false",
    "UPDATE allergies SET encounter_id = encounter_id WHERE false",
    "UPDATE problems SET note = note WHERE false",
    "UPDATE medication_statements SET dosage_text = dosage_text WHERE false",
    "DELETE FROM allergies WHERE false",
    "UPDATE assertion_assessments SET reason_code = reason_code WHERE false",
    "INSERT INTO observation_definitions (organization_id, clinical_code_id, value_type, status) SELECT 1, 1, 'QUANTITY', 'ACTIVE' WHERE false",
    "INSERT INTO report_types (organization_id, code, label, status) SELECT 1, 'X', 'X', 'ACTIVE' WHERE false",
])
def test_runtime_role_cannot_rewrite_assertion_content_or_catalogs(runtime_engine, statement) -> None:
    with runtime_engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        connection.execute(text(statement))
    assert "permission denied" in str(caught.value).lower()


def test_runtime_role_can_lock_and_change_lifecycle_columns_only(runtime_engine) -> None:
    with runtime_engine.begin() as connection:
        connection.execute(text("SELECT id FROM allergies WHERE false FOR UPDATE"))
        connection.execute(text("SELECT id FROM problems WHERE false FOR UPDATE"))
        connection.execute(text("SELECT id FROM medication_statements WHERE false FOR UPDATE"))
        connection.execute(text("UPDATE allergies SET verification_status = verification_status, version = version WHERE false"))
        connection.execute(text("INSERT INTO assertion_assessments (assertion_kind) SELECT 'ALLERGY' WHERE false"))


def test_new_rows_are_unconfirmed_and_replace_nothing(identity_database) -> None:
    allergy_id, *_ = _allergy(identity_database)
    with identity_database() as db:
        status, verification, replaces = db.execute(text(
            "SELECT clinical_status, verification_status, replaces_allergy_id FROM allergies WHERE id = :id"), {"id": allergy_id}).one()
    assert (status, verification, replaces) == ("ACTIVE", "UNCONFIRMED", None)


@pytest.mark.parametrize("statement", [
    "UPDATE allergies SET note = 'changed', version = version + 1 WHERE id = :id",
    "UPDATE allergies SET recorded_at = recorded_at - interval '1 day', version = version + 1 WHERE id = :id",
    "UPDATE allergies SET verification_status = 'CONFIRMED' WHERE id = :id",            # version must grow by one
    "UPDATE allergies SET verification_status = 'CONFIRMED', version = version + 2 WHERE id = :id",
    "UPDATE allergies SET version = version + 1 WHERE id = :id",                          # no lifecycle change
    "DELETE FROM allergies WHERE id = :id",
])
def test_guard_rejects_content_changes_deletes_and_bad_versions_even_for_the_owner(identity_database, statement) -> None:
    allergy_id, *_ = _allergy(identity_database)
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        db.execute(text(statement), {"id": allergy_id})
        db.flush()
    assert _pgcode(caught) == "23514", caught.value


@pytest.mark.parametrize("path", [
    # (operation, from, to) sequences; the last edge must be refused by the trigger
    [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED")), ("VERIFY", ("ACTIVE", "REFUTED"), ("ACTIVE", "CONFIRMED"))],
    [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "CONFIRMED")), ("VERIFY", ("ACTIVE", "CONFIRMED"), ("ACTIVE", "REFUTED"))],
    [("ENTER_IN_ERROR", ("ACTIVE", "UNCONFIRMED"), ("ENTERED_IN_ERROR", "UNCONFIRMED")), ("VERIFY", ("ENTERED_IN_ERROR", "UNCONFIRMED"), ("ENTERED_IN_ERROR", "CONFIRMED"))],
    [("RESOLVE", ("ACTIVE", "UNCONFIRMED"), ("RESOLVED", "UNCONFIRMED")), ("RESOLVE", ("RESOLVED", "UNCONFIRMED"), ("ACTIVE", "UNCONFIRMED"))],
    [("VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED")), ("RESOLVE", ("ACTIVE", "REFUTED"), ("RESOLVED", "REFUTED"))],
])
def test_guard_refuses_edges_outside_adr_048(identity_database, path) -> None:
    allergy_id, encounter_id, staff_id, *_ = _allergy(identity_database)
    version = 1
    with identity_database() as db:
        for operation, frm, to in path[:-1]:
            version += 1
            _assess(db, allergy_id, encounter_id, staff_id, operation, frm, to, version)
            _change(db, allergy_id, to, version)
        db.commit()
    operation, frm, to = path[-1]
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        _assess(db, allergy_id, encounter_id, staff_id, operation, frm, to, version + 1)
        _change(db, allergy_id, to, version + 1)
        db.flush()
    assert _pgcode(caught) == "23514", caught.value


def test_lifecycle_change_without_its_assessment_is_refused_at_commit(identity_database) -> None:
    allergy_id, *_ = _allergy(identity_database)
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        _change(db, allergy_id, ("ACTIVE", "CONFIRMED"), 2)
        db.commit()
    assert _pgcode(caught) == "23514", caught.value
    with identity_database() as db:
        assert db.execute(text("SELECT verification_status, version FROM allergies WHERE id = :id"), {"id": allergy_id}).one() == ("UNCONFIRMED", 1)


def test_lifecycle_change_with_its_assessment_commits_and_history_is_append_only(identity_database) -> None:
    allergy_id, encounter_id, staff_id, *_ = _allergy(identity_database)
    with identity_database() as db:
        _change(db, allergy_id, ("ACTIVE", "CONFIRMED"), 2)   # order does not matter: the check is deferred
        _assess(db, allergy_id, encounter_id, staff_id, "VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "CONFIRMED"), 2)
        db.commit()
    with identity_database() as db:
        assert db.execute(text("SELECT verification_status, version FROM allergies WHERE id = :id"), {"id": allergy_id}).one() == ("CONFIRMED", 2)
        for statement in ("UPDATE assertion_assessments SET reason_code = 'X' WHERE allergy_id = :id", "DELETE FROM assertion_assessments WHERE allergy_id = :id"):
            with pytest.raises(DBAPIError) as caught:
                db.execute(text(statement), {"id": allergy_id}); db.flush()
            assert _pgcode(caught) == "23514"
            db.rollback()


def test_one_assessment_per_target_version_and_exactly_one_target(identity_database) -> None:
    allergy_id, encounter_id, staff_id, *_ = _allergy(identity_database)
    with identity_database() as db, pytest.raises(DBAPIError):
        _assess(db, allergy_id, encounter_id, staff_id, "VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "CONFIRMED"), 2)
        _assess(db, allergy_id, encounter_id, staff_id, "VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED"), 2)
        db.flush()
    with identity_database() as db, pytest.raises(DBAPIError):
        db.execute(text("INSERT INTO assertion_assessments (assertion_kind, acting_encounter_id, actor_staff_member_id, operation, "
                        "from_status, to_status, from_verification, to_verification, target_version, effective_at, recorded_at) "
                        "VALUES ('ALLERGY', :e, :s, 'VERIFY', 'ACTIVE', 'ACTIVE', 'UNCONFIRMED', 'CONFIRMED', 2, now(), now())"),
                   {"e": encounter_id, "s": staff_id})
        db.flush()


def test_a_refuted_allergen_can_be_recorded_again(identity_database) -> None:
    allergy_id, encounter_id, staff_id, code_id, patient_id = _allergy(identity_database)
    with identity_database() as db:
        _assess(db, allergy_id, encounter_id, staff_id, "VERIFY", ("ACTIVE", "UNCONFIRMED"), ("ACTIVE", "REFUTED"), 2)
        _change(db, allergy_id, ("ACTIVE", "REFUTED"), 2)
        db.commit()
    with identity_database() as db:
        db.execute(text("INSERT INTO allergies (public_id, encounter_id, patient_id, recorder_staff_member_id, clinical_code_id, assertion, clinical_status, recorded_at, version) "
                        "VALUES (gen_random_uuid(), :e, :p, :s, :c, 'PRESENT', 'ACTIVE', now(), 1)"),
                   {"e": encounter_id, "p": patient_id, "s": staff_id, "c": code_id})
        db.commit()


# ---------------------------------------------------------------- RV03 F1: INSERT guard
@pytest.mark.parametrize("override", [
    "verification_status = 'CONFIRMED'", "verification_status = 'REFUTED'", "version = 2",
    "clinical_status = 'SUPERSEDED'", "clinical_status = 'ENTERED_IN_ERROR'", "replaces_allergy_id = id_of_live_row",
])
def test_insert_guard_refuses_rows_born_assessed_or_replacing_a_live_row(identity_database, override) -> None:
    allergy_id, encounter_id, staff_id, code_id, patient_id = _allergy(identity_database)
    columns = {"verification_status": "'UNCONFIRMED'", "version": "1", "clinical_status": "'ACTIVE'", "replaces_allergy_id": "NULL"}
    name, value = (part.strip() for part in override.split("="))
    columns[name] = str(allergy_id) if value == "id_of_live_row" else value
    with identity_database() as db, pytest.raises(DBAPIError) as caught:
        db.execute(text(
            "INSERT INTO allergies (public_id, encounter_id, patient_id, recorder_staff_member_id, clinical_code_id, assertion, recorded_at, "
            f"verification_status, version, clinical_status, replaces_allergy_id) VALUES (gen_random_uuid(), :e, :p, :s, NULL, 'UNKNOWN', now(), "
            f"{columns['verification_status']}, {columns['version']}, {columns['clinical_status']}, {columns['replaces_allergy_id']})"),
            {"e": encounter_id, "p": patient_id, "s": staff_id})
        db.flush()
    assert _pgcode(caught) == "23514"
