"""C08-D OT-01: the owner-run retention job for the operation tokens (ADR-049: 30 days) and the clinical idempotency records.

Isolated PostgreSQL only. The job deletes technical rows whose retention has ended, never clinical rows nor audit events; it is a
dry run unless --apply is given together with the name of the connected database; the runtime role cannot run it.
"""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.v2.appointments.models import IdempotencyRecord, OperationToken
from app.v2.clinical.models import Observation
from app.v2.identity.models import AuditEvent
from app.v2.operations import retention
from tests_v2.test_c052f_operation_tokens import _headers, _issue, _obs, _setup

NOW = datetime.now(UTC)
DATABASE = "salus_test_c02s"


def add_tokens(factory, encounter, user_id, organization_id, count, *, retain, status="ISSUED", tag="t"):
    """`retain`: distance of retain_until from now (negative = retention ended)."""
    with factory.begin() as db:
        for index in range(count):
            created = NOW + retain - timedelta(days=30)
            consumed = {"consumed_at": created, "request_fingerprint": b"f" * 32, "result_public_id": encounter.public_id,
                        "result_resource_type": "Observation"} if status == "CONSUMED" else {}
            if status == "CANCELLED":
                consumed = {"cancelled_at": created}
            db.add(OperationToken(user_id=user_id, organization_id=organization_id, operation="clinical.observation.create",
                                  target_type="Encounter", target_public_id=encounter.public_id,
                                  key_digest=f"{tag}-{status}-{index}".encode().ljust(32, b"."), status=status, created_at=created,
                                  usable_until=created + timedelta(hours=12), retain_until=NOW + retain, **consumed))


@pytest.fixture
def ward(identity_database, runtime_settings):
    fixture, _encounters, encounter, code, _allergy, app = _setup(identity_database, runtime_settings)
    with identity_database() as db:
        user = db.scalar(text("SELECT id FROM users WHERE email = 'doctor.encounter@example.com'"))
    return identity_database, fixture, encounter, user, code, app


def tokens(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(OperationToken))


def untouched(factory):
    with factory() as db:
        return [db.scalar(select(func.count()).select_from(model)) for model in (Observation, AuditEvent)]


def run(capsys, *arguments):
    code = retention.main([*arguments])
    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    return code, lines


@pytest.fixture
def confirmed(monkeypatch):
    monkeypatch.setenv("SALUS_RETENTION_CONFIRM", DATABASE)
    monkeypatch.setattr(retention, "_stop", False)
    return ("--apply", "--target-database", DATABASE)


def test_the_default_is_a_dry_run_that_only_counts(ward, capsys):
    factory, fixture, encounter, user, *_ = ward
    for status, count in (("ISSUED", 3), ("CONSUMED", 2), ("CANCELLED", 1)):
        add_tokens(factory, encounter, user, fixture.organization_id, count, retain=-timedelta(days=1), status=status)
    add_tokens(factory, encounter, user, fixture.organization_id, 4, retain=timedelta(days=1), tag="live")
    code, lines = run(capsys, "--target-database", DATABASE)
    assert code == 0 and tokens(factory) == 10
    report = lines[-1]
    assert (report["mode"], report["eligible"], report["deleted"]) == ("DRY_RUN", 6, 0)
    assert report["eligible_by_status"] == {"CANCELLED": 1, "CONSUMED": 2, "ISSUED": 3}


def test_apply_deletes_only_what_is_past_its_retention_in_batches(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 7, retain=-timedelta(days=2), status="CONSUMED")
    add_tokens(factory, encounter, user, fixture.organization_id, 3, retain=timedelta(minutes=5), tag="live")
    add_tokens(factory, encounter, user, fixture.organization_id, 2, retain=-timedelta(minutes=5), tag="grace")
    before = untouched(factory)
    code, lines = run(capsys, *confirmed, "--batch-size", "3")
    assert code == 0 and tokens(factory) == 5, "the live ones and those inside the grace period stay"
    assert (lines[-1]["deleted"], lines[-1]["batches"], lines[-1]["remaining"]) == (7, 3, 0)
    assert untouched(factory) == before
    code, lines = run(capsys, *confirmed)                                       # repeatable
    assert (code, lines[-1]["deleted"]) == (0, 0)


def test_the_logs_carry_counts_only(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 2, retain=-timedelta(days=2))
    code = retention.main([*confirmed])
    out = capsys.readouterr()
    assert code == 0
    for secret in (str(encounter.public_id), "doctor.encounter", "password", "postgresql", "salus_owner"):
        assert secret not in out.out + out.err


def test_a_limited_run_stops_and_says_what_remains(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 5, retain=-timedelta(days=2))
    code, lines = run(capsys, *confirmed, "--batch-size", "2", "--max-batches", "1")
    assert (code, lines[-1]["deleted"], lines[-1]["remaining"], lines[-1]["outcome"]) == (retention.INCOMPLETE, 2, 3, "LIMIT_REACHED")
    assert tokens(factory) == 3


def test_a_token_held_by_a_request_is_left_and_nobody_waits(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 3, retain=-timedelta(days=2))
    with factory() as db, db.begin():
        db.scalar(select(OperationToken.id).order_by(OperationToken.id).limit(1).with_for_update())
        code, lines = run(capsys, *confirmed)
        assert (code, lines[-1]["deleted"], lines[-1]["remaining"], lines[-1]["outcome"]) == (retention.INCOMPLETE, 2, 1, "ROWS_IN_USE")
    assert run(capsys, *confirmed)[1][-1]["deleted"] == 1


def test_an_interruption_keeps_the_batches_already_committed(ward, capsys, confirmed, monkeypatch):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 6, retain=-timedelta(days=2))
    original, seen = retention.delete_batch, []

    def interrupted(*args, **kwargs):
        seen.append(1)
        result = original(*args, **kwargs)
        if len(seen) == 2:
            retention.request_stop()
        return result
    monkeypatch.setattr(retention, "delete_batch", interrupted)
    code, lines = run(capsys, *confirmed, "--batch-size", "2")
    assert (code, lines[-1]["deleted"], lines[-1]["remaining"], lines[-1]["outcome"]) == (retention.INCOMPLETE, 4, 2, "INTERRUPTED")
    monkeypatch.setattr(retention, "delete_batch", original)
    monkeypatch.setattr(retention, "_stop", False)                # the next run is another process
    assert run(capsys, *confirmed)[1][-1]["deleted"] == 2


def test_a_stop_requested_before_the_first_batch_is_not_lost(ward, capsys, confirmed):
    """RV1-10: the signal may arrive while the process is still connecting."""
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 2, retain=-timedelta(days=2))
    retention.request_stop()
    code, lines = run(capsys, *confirmed)
    assert (code, lines[-1]["deleted"], lines[-1]["remaining"], lines[-1]["outcome"]) == (retention.INCOMPLETE, 0, 2, "INTERRUPTED")


def test_a_failing_batch_rolls_back_whole_and_the_error_has_no_detail(ward, capsys, confirmed, monkeypatch):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 4, retain=-timedelta(days=2))
    monkeypatch.setattr(retention, "_after_delete", lambda: (_ for _ in ()).throw(RuntimeError("private detail")))
    code = retention.main([*confirmed])
    out = capsys.readouterr()
    assert code == retention.FAILED and tokens(factory) == 4
    assert "private detail" not in out.out + out.err and "RuntimeError" in out.out


def test_two_runs_never_work_together(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 1, retain=-timedelta(days=2))
    with factory() as db:
        assert db.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": retention.RUN_LOCK})
        code, lines = run(capsys, *confirmed)
        assert (code, lines[-1]["outcome"]) == (retention.BUSY, "ANOTHER_RUN_IN_PROGRESS") and tokens(factory) == 1
        db.scalar(text("SELECT pg_advisory_unlock(:k)"), {"k": retention.RUN_LOCK})
    assert run(capsys, *confirmed)[0] == 0 and tokens(factory) == 0
    assert run(capsys, *confirmed)[0] == 0, "the lock is released at the end of a run"


@pytest.mark.parametrize("problem", ["no confirmation", "other confirmation", "other target", "other target confirmed", "no target"])
def test_apply_needs_the_name_of_the_connected_database_twice(ward, capsys, monkeypatch, problem):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 1, retain=-timedelta(days=2))
    if problem != "no confirmation":
        monkeypatch.setenv("SALUS_RETENTION_CONFIRM", {"other confirmation": "salus", "other target confirmed": "salus_test_other"}.get(problem, DATABASE))
    target = [] if problem == "no target" else ["--target-database", "salus_test_other" if problem.startswith("other target") else DATABASE]
    if problem == "no target":
        with pytest.raises(SystemExit):
            retention.main(["--apply"])
    else:
        code, lines = run(capsys, "--apply", *target)
        # each check on its own: the name and the confirmation may agree with each other and still not be the connected database
        expected = "REFUSED_OTHER_DATABASE" if problem.startswith("other target") else "REFUSED_NOT_CONFIRMED"
        assert (code, lines[-1]["outcome"]) == (retention.REFUSED, expected)
    assert tokens(factory) == 1


def test_the_runtime_role_is_refused(ward, capsys, confirmed, monkeypatch, runtime_settings):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 1, retain=-timedelta(days=2))
    monkeypatch.setenv("DATABASE_URL", runtime_settings.database_dsn())
    code, lines = run(capsys, *confirmed)
    assert (code, lines[-1]["outcome"]) == (retention.REFUSED, "REFUSED_ROLE_CANNOT_DELETE") and tokens(factory) == 1


@pytest.mark.parametrize("arguments", [["--batch-size", "0"], ["--batch-size", "5001"], ["--max-batches", "0"], ["--grace-minutes", "-1"]])
def test_unsafe_limits_are_refused(arguments):
    with pytest.raises(SystemExit):
        retention.main(["--target-database", DATABASE, *arguments])


def test_after_the_purge_a_late_retry_is_refused_and_writes_nothing(ward, capsys, confirmed):
    factory, _fixture, encounter, _user, code_id, app = ward
    with TestClient(app) as client:
        headers = _headers(client)
        token = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, token["key"], code_id).status_code == 201
        # The application clock of the fixture is frozen in August 2026: for the clock of the database the 30 days are over.
        replay = _obs(client, headers, encounter, token["key"], code_id)
        assert replay.headers["idempotency-replayed"] == "true", "until the purge a consumed token still replays"
        assert run(capsys, *confirmed)[1][-1]["deleted"] == 1
        late = _obs(client, headers, encounter, token["key"], code_id)
        status = client.get(f"/api/v2/operations/{token['operation_id']}")
    assert (late.status_code, late.json()["code"], status.status_code) == (409, "OPERATION_UNKNOWN", 404)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Observation)) == 1


def test_idempotency_records_are_a_separate_explicit_target_and_bookings_are_never_touched(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 1, retain=-timedelta(days=2))
    with factory.begin() as db:
        for key, age, resource in (("expired-clinical-key", 3, "Observation"), ("live-clinical-key-01", -1, "Observation")):
            db.add(IdempotencyRecord(user_id=user, organization_id=fixture.organization_id, endpoint="clinical.observation.create",
                                     idempotency_key=key, request_fingerprint=b"f" * 32, status="COMPLETED", result_resource_type=resource,
                                     result_public_id=encounter.public_id, response_status=201, created_at=NOW - timedelta(days=age + 1),
                                     completed_at=NOW - timedelta(days=age + 1), expires_at=NOW - timedelta(days=age)))
    code, lines = run(capsys, *confirmed, "--rows", "idempotency-records")
    assert (code, lines[-1]["deleted"]) == (0, 1) and tokens(factory) == 1
    with factory() as db:
        assert db.scalars(select(IdempotencyRecord.idempotency_key).order_by(IdempotencyRecord.id)).all() == ["booking-1", "live-clinical-key-01"]


def test_a_plain_key_is_a_new_key_after_its_purge(ward, capsys, confirmed):
    """RV4-2, the documented limit of that target: only an op_ token still answers «unknown» once its row is gone."""
    _factory, _fixture, encounter, _user, code, app = ward
    with TestClient(app) as client:
        headers = _headers(client)
        key = "plain-clinical-key-c08"
        first, again = _obs(client, headers, encounter, key, code), _obs(client, headers, encounter, key, code)
        assert (first.status_code, again.headers["idempotency-replayed"]) == (201, "true")
        assert run(capsys, *confirmed, "--rows", "idempotency-records")[1][-1]["deleted"] == 1
        repeated = _obs(client, headers, encounter, key, code)
    assert repeated.status_code == 201 and repeated.json()["data"]["public_id"] != first.json()["data"]["public_id"]


def test_the_schema_can_be_downgraded_only_after_the_purge(ward, capsys, confirmed, alembic_config):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 1, retain=-timedelta(days=2))
    with pytest.raises(Exception, match="operation"):
        command.downgrade(alembic_config, "20261212_0026")
    assert tokens(factory) == 1
    assert run(capsys, *confirmed)[0] == 0
    try:
        command.downgrade(alembic_config, "20261212_0026")
        with factory() as db:
            assert db.scalar(text("SELECT to_regclass('operation_tokens')")) is None
    finally:
        command.upgrade(alembic_config, "head")


def test_two_operators_at_once_delete_every_row_once(ward, capsys, confirmed):
    factory, fixture, encounter, user, *_ = ward
    add_tokens(factory, encounter, user, fixture.organization_id, 40, retain=-timedelta(days=2))
    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = sorted(future.result(timeout=60) for future in [pool.submit(retention.main, [*confirmed, "--batch-size", "5"]) for _ in range(2)])
    assert codes[0] == 0 and codes[1] in (0, retention.BUSY) and tokens(factory) == 0
