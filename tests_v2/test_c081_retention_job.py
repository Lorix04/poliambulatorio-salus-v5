"""C08.1 OT-01: the daily run of the token retention, prepared and NOT scheduled (docs/v2/operations-plan.md).

Isolated PostgreSQL only. One run = checks of environment and database, a dry run, then the deletion when it is requested; a durable
log with counts only; one of three results (success, incomplete, failure); a notice for the technical administrator unless it succeeded.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import pytest
import yaml
from sqlalchemy import func, select, text

from app.v2.appointments.models import IdempotencyRecord, OperationToken
from app.v2.operations import retention, retention_job
from tests_v2.test_c08_retention import DATABASE, add_tokens, tokens, untouched, ward  # noqa: F401 - `ward` is a fixture

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ("--environment", "test", "--target-database", DATABASE)


@pytest.fixture
def job(ward, tmp_path, monkeypatch, capsys):
    """Runs the job on the isolated database and returns its exit code and its log."""
    monkeypatch.setenv("SALUS_RETENTION_CONFIRM", DATABASE)
    monkeypatch.setattr(retention, "_stop", False)

    def execute(*arguments, checks=CHECKS):
        code = retention_job.main([*checks, "--log-directory", str(tmp_path), *arguments])
        capsys.readouterr()
        return code, log(tmp_path)
    factory, fixture, encounter, user, *_ = ward
    execute.directory, execute.factory = tmp_path, factory
    execute.add = lambda count, **options: add_tokens(factory, encounter, user, fixture.organization_id, count, **{"retain": -timedelta(days=2), **options})
    return execute


def log(directory):
    return [json.loads(line) for line in (directory / retention_job.LOG_NAME).read_text("utf-8").splitlines()]


def notices(directory):
    return [json.loads(path.read_text("utf-8")) for path in sorted((directory / "notices").glob("*.json"))]


def test_without_apply_the_run_only_counts(job):
    job.add(3)
    code, lines = job()
    assert code == 0 and [line["event"] for line in lines] == ["retention_job_started", "retention_run", "retention_job_finished"]
    assert (lines[1]["mode"], lines[1]["eligible"], lines[2]["result"], lines[2]["deleted"]) == ("DRY_RUN", 3, "SUCCESS", 0)
    assert tokens(job.factory) == 3 and notices(job.directory) == []


def test_apply_counts_first_and_then_deletes_only_expired_tokens(job):
    job.add(3); job.add(2, retain=timedelta(days=2), tag="kept")
    before = untouched(job.factory)
    code, lines = job("--apply")
    assert code == 0 and [line.get("mode") for line in lines if line["event"] == "retention_run"] == ["DRY_RUN", "APPLY"]
    assert (lines[-1]["result"], lines[-1]["deleted"], lines[-1]["remaining"]) == ("SUCCESS", 3, 0)
    assert tokens(job.factory) == 2 and untouched(job.factory) == before


@pytest.mark.parametrize(("checks", "outcome"), [
    (("--environment", "production_like", "--target-database", DATABASE), "REFUSED_OTHER_ENVIRONMENT"),
    (("--environment", "test", "--target-database", "salus_test_other"), "REFUSED_OTHER_DATABASE"),
])
def test_another_environment_or_database_is_a_failure_that_deletes_nothing(job, checks, outcome):
    job.add(1)
    code, lines = job("--apply", checks=checks)
    assert code == retention.REFUSED and (lines[-1]["result"], lines[-1]["outcome"]) == ("FAILURE", outcome)
    assert tokens(job.factory) == 1 and [line for line in lines if line.get("mode") == "APPLY"] == []
    assert [notice["outcome"] for notice in notices(job.directory)] == [outcome]


def test_apply_without_the_confirmation_is_a_failure(job, monkeypatch):
    job.add(1); monkeypatch.delenv("SALUS_RETENTION_CONFIRM")
    code, lines = job("--apply")
    assert (code, lines[-1]["result"], lines[-1]["outcome"]) == (retention.REFUSED, "FAILURE", "REFUSED_NOT_CONFIRMED") and tokens(job.factory) == 1


def test_the_identity_of_the_application_is_refused(job, monkeypatch, runtime_settings):
    job.add(1); monkeypatch.setenv("DATABASE_URL", runtime_settings.database_dsn())
    code, lines = job("--apply")
    assert (code, lines[-1]["outcome"]) == (retention.REFUSED, "REFUSED_ROLE_CANNOT_DELETE") and tokens(job.factory) == 1


def test_a_second_run_at_the_same_time_deletes_nothing_and_is_incomplete(job):
    job.add(1)
    with job.factory() as db:
        assert db.scalar(text("SELECT pg_try_advisory_lock(:k)"), {"k": retention.RUN_LOCK})
        code, lines = job("--apply")
        db.scalar(text("SELECT pg_advisory_unlock(:k)"), {"k": retention.RUN_LOCK})
    assert (code, lines[-1]["result"], lines[-1]["outcome"]) == (retention.BUSY, "INCOMPLETE", "ANOTHER_RUN_IN_PROGRESS")
    assert tokens(job.factory) == 1 and len(notices(job.directory)) == 1


def test_a_run_that_reaches_its_limit_is_incomplete_and_the_next_one_ends_the_work(job):
    job.add(5)
    code, lines = job("--apply", "--batch-size", "2", "--max-batches", "1")
    assert (code, lines[-1]["result"], lines[-1]["outcome"], lines[-1]["deleted"], lines[-1]["remaining"]) == (
        retention.INCOMPLETE, "INCOMPLETE", "LIMIT_REACHED", 2, 3)
    code, lines = job("--apply")
    assert (code, lines[-1]["result"], lines[-1]["deleted"]) == (0, "SUCCESS", 3) and tokens(job.factory) == 0
    assert len(notices(job.directory)) == 1, "a success writes no notice and keeps the one already there"


def test_an_error_is_a_failure_without_details(job, monkeypatch):
    job.add(1)
    monkeypatch.setattr(retention, "delete_batch", lambda *a: (_ for _ in ()).throw(RuntimeError("password=secret host=db")))
    code, lines = job("--apply")
    assert (code, lines[-1]["result"], lines[-1]["error_category"]) == (retention.FAILED, "FAILURE", "RuntimeError")
    assert [(notice["result"], notice["recipient"]) for notice in notices(job.directory)] == [("FAILURE", "TECHNICAL_ADMINISTRATOR")]
    written = "".join(path.read_text("utf-8") for path in job.directory.rglob("*") if path.is_file())
    assert "secret" not in written and "host=" not in written and tokens(job.factory) == 1


def test_an_error_after_a_committed_batch_does_not_give_the_first_count_as_the_remainder(job, monkeypatch):
    job.add(3)
    original, calls = retention.delete_batch, []

    def second_fails(*arguments):
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("lost")
        return original(*arguments)
    monkeypatch.setattr(retention, "delete_batch", second_fails)
    code, lines = job("--apply", "--batch-size", "1")
    assert (code, lines[-1]["deleted"], lines[-1]["remaining"]) == (retention.FAILED, 1, None) and tokens(job.factory) == 2


def test_without_a_durable_log_nothing_is_deleted(job, capsys):
    job.add(1)
    blocked = job.directory / "file"; blocked.write_text("x")
    assert retention_job.main([*CHECKS, "--log-directory", str(blocked / "log"), "--apply"]) == retention.FAILED
    assert tokens(job.factory) == 1 and "LOG_NOT_WRITABLE" in capsys.readouterr().out


def test_the_log_and_the_notices_have_counts_only(job):
    job.add(2); job("--apply", "--batch-size", "1", "--max-batches", "1")
    allowed = {"event", "run_id", "at", "environment", "database", "apply", "mode", "rows", "outcome", "eligible", "eligible_by_status", "deleted", "batches",
               "remaining", "cutoff", "duration_ms", "result", "unfinished_before", "unfinished_runs", "recipient", "message", "exit_code", "error_category"}
    lines, sent = log(job.directory), notices(job.directory)
    assert sent and all(set(entry) <= allowed for entry in [*lines, *sent]), [set(entry) - allowed for entry in [*lines, *sent]]
    assert sent[0]["recipient"] == "TECHNICAL_ADMINISTRATOR" and "1" in sent[0]["message"]
    with job.factory() as db:
        kept = db.scalars(select(OperationToken.public_id)).all()
    assert kept and not any(str(value) in json.dumps([lines, sent]) for value in kept)


def test_idempotency_records_are_out_of_the_reach_of_the_job(job):
    with pytest.raises(SystemExit):
        job("--apply", "--rows", "idempotency-records")
    with job.factory() as db:
        before = db.scalar(select(func.count()).select_from(IdempotencyRecord))
    job("--apply")
    with job.factory() as db:
        assert db.scalar(select(func.count()).select_from(IdempotencyRecord)) == before


def test_a_run_that_overlaps_another_does_not_hide_its_interruption(job):
    """A (killed later) starts; B counts, C applies while A still holds the lock: only a run that could work reports A, and once."""
    path = job.directory / retention_job.LOG_NAME
    path.write_text(json.dumps({"event": "retention_job_started", "run_id": "a", "apply": True}) + "\n[1]\n" + '{"event": "retention_job_sta', "utf-8")
    job_lines(job); assert notices(job.directory) == [], "a count reports nothing"
    with job.factory() as db:
        db.scalar(text("SELECT pg_advisory_lock(:k)"), {"k": retention.RUN_LOCK})
        try:
            last = job_lines(job, "--apply")[-1]
        finally:
            db.scalar(text("SELECT pg_advisory_unlock(:k)"), {"k": retention.RUN_LOCK})
        assert (last["exit_code"], last["unfinished_before"]) == (retention.BUSY, 0)
    assert [job_lines(job, "--apply")[-1]["unfinished_before"] for _ in range(2)] == [1, 0]


def job_lines(job, *arguments):
    """The log without the lines that are not a record (a crash can cut one in half)."""
    assert retention_job.main([*CHECKS, "--log-directory", str(job.directory), *arguments]) in (0, retention.BUSY)
    return [entry for line in (job.directory / retention_job.LOG_NAME).read_text("utf-8").splitlines() if line.endswith("}") for entry in [json.loads(line)]]


def test_the_caller_can_name_the_run_and_an_uncounted_remainder_is_not_zero(job):
    job.add(1)
    name = "11111111-2222-4333-8444-555555555555"
    _, lines = job("--apply", "--run-id", name, checks=("--environment", "test", "--target-database", "salus_test_other"))
    assert {line["run_id"] for line in lines} == {name} and lines[-1]["apply"] is True
    assert (lines[-1]["outcome"], lines[-1]["remaining"]) == ("REFUSED_OTHER_DATABASE", None)


@pytest.mark.parametrize("arguments", [["--batch-size", "0"], ["--max-batches", "many"]])
def test_a_wrong_option_stops_before_the_log(job, arguments):
    with pytest.raises(SystemExit):
        job("--apply", *arguments)
    assert not (job.directory / retention_job.LOG_NAME).exists(), "it would look like an interrupted run"


def start(job, *arguments):
    """The job in a process of its own, as the scheduler starts it."""
    return subprocess.Popen([sys.executable, "-m", "app.v2.operations.retention_job", *CHECKS, "--log-directory", str(job.directory), "--apply", *arguments],
                            cwd=ROOT, env=dict(os.environ), stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def wait_for_a_batch(job, total):
    for _ in range(300):
        if tokens(job.factory) < total:
            return
        time.sleep(0.05)
    pytest.fail("no batch was committed")


def test_a_stop_request_ends_the_batch_and_the_next_run_resumes(job):
    job.add(6)
    process = start(job, "--batch-size", "1", "--pause-ms", "400")
    wait_for_a_batch(job, 6); process.send_signal(signal.SIGTERM)
    assert process.wait(20) == retention.INCOMPLETE
    done, left = log(job.directory)[-1], tokens(job.factory)
    assert (done["result"], done["outcome"], done["deleted"], done["remaining"]) == ("INCOMPLETE", "INTERRUPTED", 6 - left, left) and 0 < left < 6
    code, lines = job("--apply")
    assert code == 0 and lines[-1]["deleted"] == left and lines[-1]["unfinished_before"] == 0 and tokens(job.factory) == 0


def test_a_killed_run_keeps_its_batches_frees_the_lock_and_is_reported_by_the_next_one(job):
    job.add(6)
    process = start(job, "--batch-size", "1", "--pause-ms", "400")
    wait_for_a_batch(job, 6); process.kill(); process.wait(20)
    left = tokens(job.factory)
    assert 0 < left < 6 and log(job.directory)[-1]["event"] != "retention_job_finished"
    for _ in range(100):                                          # the server notices the lost connection at its next statement
        code, lines = job("--apply")
        if code != retention.BUSY: break
        time.sleep(0.1)
    assert code == 0 and tokens(job.factory) == 0
    assert (lines[-1]["result"], lines[-1]["unfinished_before"]) == ("SUCCESS", 1)
    assert any("non si era conclusa" in notice["message"] for notice in notices(job.directory))
    assert job("--apply")[1][-1]["unfinished_before"] == 0, "an interruption is reported once"


def test_the_service_has_its_own_identity_and_never_starts_with_the_application():
    base, overlay = (yaml.safe_load((ROOT / name).read_text("utf-8")) for name in ("compose.v2.yml", "compose.retention.yml"))
    service = overlay["services"]["token-retention"]
    assert overlay["networks"] == {"backend": {"external": True, "name": "${SALUS_RETENTION_NETWORK:?SALUS_RETENTION_NETWORK mancante}"}}
    assert "volumes" not in overlay, "a project of its own: it cannot touch the network or the volumes of the application"
    script = (ROOT / "Pulizia_Token_Salus_V5.ps1").read_text("ascii")
    assert "compose.v2.yml" not in script and "compose.work-test.yml" not in script
    assert list(overlay["services"]) == ["token-retention"] and service.get("profiles") == ["retention"] and service["restart"] == "no"
    assert service["secrets"] == ["migration_database_url"] and "ports" not in service and service["read_only"] is True
    assert "--apply" not in service["command"], "the default of the service is the dry run"
    assert "SALUS_RETENTION_CONFIRM" not in json.dumps(overlay), "the confirmation is never stored in a file"
    assert "migration_database_url" not in base["services"]["web"]["secrets"] + base["services"]["worker"]["secrets"]
