"""C05.2-final independent review N1: executing tests for the database guards of migration 20261212_0027 (ADR-049).

- trigger operation_token_transition_guard: the binding (user, organization, operation, target, key digest, windows) is
  immutable; CONSUMED and CANCELLED are final; an acknowledgement is final. Each forbidden UPDATE must fail with
  check_violation even on the owner connection; the allowed transitions are positive controls.
- downgrade of 0027 is refused while any token exists, and the refusal leaves revision and rows unchanged.
Runs on the guarded test database only (identity_database clears the rows with TRUNCATE afterwards)."""

from __future__ import annotations

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError

from app.v2.appointments.models import OperationToken
from tests_v2.test_c052f_operation_tokens import _headers, _issue, _obs, _setup

HEAD = "20261212_0027"


def _tokens(factory, runtime_settings):
    """Four real tokens issued through the API: ISSUED, CONSUMED (used by a write), CANCELLED, and ISSUED + acknowledged."""
    _f, _e, encounter, code_id, _a, app = _setup(factory, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        # C06 ADR-049 Rev2 adaptation: one unsettled token per (user, operation, target), so the four states use four
        # operations on the same encounter (the guard under test is per row and does not depend on the operation name).
        consumed = _issue(client, headers, encounter)
        issued = _issue(client, headers, encounter, operation="clinical.problem.create")
        cancelled = _issue(client, headers, encounter, operation="clinical.medication.create")
        other = _issue(client, headers, encounter, operation="clinical.allergy.create")
        assert _obs(client, headers, encounter, consumed["key"], code_id).status_code == 201
        assert client.post(f"/api/v2/operations/{cancelled['operation_id']}/cancel", headers=headers).status_code in (200, 204)
    return {name: row["operation_id"] for name, row in
            (("issued", issued), ("consumed", consumed), ("cancelled", cancelled), ("other", other))}


def _refused(factory, public_id, values, message):
    with factory() as db:
        with pytest.raises(DBAPIError) as caught:
            db.execute(update(OperationToken).where(OperationToken.public_id == public_id).values(**values))
            db.flush()
        db.rollback()
    assert getattr(caught.value.orig, "sqlstate", None) == "23514", caught.value
    assert message in str(caught.value.orig), caught.value.orig


@pytest.mark.parametrize("column,value", [
    ("operation", "clinical.allergy.create"),
    ("target_type", "ReportVersion"),
    ("user_id", None),            # replaced by another existing user id below
    ("key_digest", b"\x00" * 32),
    ("usable_until", "shift"),
    ("retain_until", "shift"),
])
def test_binding_is_immutable(identity_database, runtime_settings, column, value) -> None:
    ids = _tokens(identity_database, runtime_settings)
    with identity_database() as db:
        row = db.scalar(select(OperationToken).where(OperationToken.public_id == ids["issued"]))
        if column == "user_id":
            value = db.scalar(text("SELECT id FROM users WHERE id <> :me ORDER BY id LIMIT 1"), {"me": row.user_id})
        elif value == "shift":
            value = getattr(row, column).replace(year=getattr(row, column).year + 1)
    _refused(identity_database, ids["issued"], {column: value}, "binding is immutable")


@pytest.mark.parametrize("state,values", [
    ("consumed", {"status": "CANCELLED"}),
    ("consumed", {"result_public_id": None, "result_resource_type": None}),
    ("cancelled", {"status": "ISSUED", "cancelled_at": None}),
])
def test_consumed_and_cancelled_are_final(identity_database, runtime_settings, state, values) -> None:
    ids = _tokens(identity_database, runtime_settings)
    _refused(identity_database, ids[state], values, "is final")


def test_acknowledgement_is_final_and_allowed_transitions_still_work(identity_database, runtime_settings) -> None:
    ids = _tokens(identity_database, runtime_settings)
    with identity_database() as db, db.begin():  # positive controls on the owner connection
        db.execute(update(OperationToken).where(OperationToken.public_id == ids["other"]).values(acknowledged_at=text("now()")))
        db.execute(update(OperationToken).where(OperationToken.public_id == ids["issued"])
                   .values(status="CANCELLED", cancelled_at=text("now()")))
    _refused(identity_database, ids["other"], {"acknowledged_at": None}, "acknowledgement is final")
    with identity_database() as db:
        assert db.scalar(select(OperationToken.status).where(OperationToken.public_id == ids["issued"])) == "CANCELLED"


def test_downgrade_is_refused_while_tokens_exist(identity_database, runtime_settings, alembic_config) -> None:
    _tokens(identity_database, runtime_settings)
    with identity_database() as db:
        before = (db.scalar(text("SELECT version_num FROM alembic_version")), db.scalar(text("SELECT count(*) FROM operation_tokens")))
    assert before == (HEAD, 4)
    with pytest.raises(RuntimeError, match="operation tokens exist"):
        command.downgrade(alembic_config, "20261212_0026")
    with identity_database() as db:
        after = (db.scalar(text("SELECT version_num FROM alembic_version")), db.scalar(text("SELECT count(*) FROM operation_tokens")))
        trigger = db.scalar(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'operation_token_transition_guard' AND NOT tgisinternal"))
    assert after == before and trigger == 1
