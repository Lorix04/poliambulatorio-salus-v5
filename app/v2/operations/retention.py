"""OT-01 (ADR-049): owner-run retention of technical rows. Runbook: docs/v2/operations-plan.md, «Conservazione dei token operativi».

    python -m app.v2.operations.retention --target-database NAME                      # dry run: counts only
    SALUS_RETENTION_CONFIRM=NAME python -m app.v2.operations.retention --target-database NAME --apply

Deletes the operation tokens past ``retain_until`` (30 days) or, only when asked with ``--rows idempotency-records``, the clinical
idempotency records past ``expires_at`` (24 hours). Never a clinical row, an appointment or an audit event. It needs the schema
owner: the runtime role has no DELETE on these tables and is refused. Nothing schedules it: the daily run prepared for the tokens
is app.v2.operations.retention_job.

Each batch is one short transaction; a row held by a request is skipped, never waited for; one run at a time per database. SIGINT
and SIGTERM stop it after the current batch: what is committed stays, the next run continues. The output has counts only.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, create_engine, delete, func, select, text
from sqlalchemy.orm import Session

from app.v2.appointments.models import IdempotencyRecord, OperationToken
from app.v2.platform.config import AppEnvironment, load_database_settings
from app.v2.platform.safety import require_safe_test_database

DONE, FAILED, REFUSED, BUSY, INCOMPLETE = 0, 1, 2, 3, 4
RUN_LOCK = 0x53414C5553525401                 # session-level advisory lock: one retention run per database
LOCK_TIMEOUT_MS, STATEMENT_TIMEOUT_MS = 2000, 30000
MAX_BATCH, MAX_BATCHES = 5000, 10000


@dataclass(frozen=True)
class Target:
    """The rows of one retention rule."""
    model: type
    deadline: object
    conditions: tuple = ()


TARGETS = {
    "operation-tokens": Target(OperationToken, OperationToken.retain_until),
    # Booking records keep their own unchanged policy (see purge_expired_idempotency_records).
    "idempotency-records": Target(IdempotencyRecord, IdempotencyRecord.expires_at, (IdempotencyRecord.result_resource_type.is_not(None),)),
}
_stop = False


def request_stop(*_signal) -> None:
    global _stop
    _stop = True


def _after_delete() -> None:
    """Seam between the deletion and the commit of a batch (tests only)."""


def eligible_by_status(db: Session, target: Target, cutoff: datetime) -> dict[str, int]:
    rows = db.execute(select(target.model.status, func.count()).where(target.deadline < cutoff, *target.conditions)
                      .group_by(target.model.status).order_by(target.model.status))
    return {status: count for status, count in rows}


def delete_batch(engine: Engine, target: Target, cutoff: datetime, size: int) -> int:
    """One transaction. The deadline is checked again by the DELETE: the ids alone never authorize a deletion."""
    with Session(engine) as db, db.begin():
        db.execute(text("SELECT set_config('lock_timeout', :lock, true), set_config('statement_timeout', :statement, true)"),
                   {"lock": f"{LOCK_TIMEOUT_MS}ms", "statement": f"{STATEMENT_TIMEOUT_MS}ms"})
        ids = db.scalars(select(target.model.id).where(target.deadline < cutoff, *target.conditions)
                         .order_by(target.deadline, target.model.id).limit(size).with_for_update(skip_locked=True)).all()
        if not ids:
            return 0
        deleted = db.execute(delete(target.model).where(target.model.id.in_(ids), target.deadline < cutoff, *target.conditions)
                             .execution_options(synchronize_session=False)).rowcount
        _after_delete()
    return deleted


def _bounded(low: int, high: int):
    def parse(value: str) -> int:
        number = int(value)
        if not low <= number <= high:
            raise argparse.ArgumentTypeError(f"must be between {low} and {high}")
        return number
    return parse


def _arguments(argv):
    parser = argparse.ArgumentParser(prog="python -m app.v2.operations.retention", description="Retention of technical rows (dry run by default).")
    parser.add_argument("--target-database", required=True, help="name of the connected database")
    parser.add_argument("--apply", action="store_true", help="delete; needs SALUS_RETENTION_CONFIRM=<target database>")
    parser.add_argument("--rows", choices=sorted(TARGETS), default="operation-tokens")
    parser.add_argument("--batch-size", type=_bounded(1, MAX_BATCH), default=500)
    parser.add_argument("--max-batches", type=_bounded(1, MAX_BATCHES), default=200)
    parser.add_argument("--grace-minutes", type=_bounded(0, 525600), default=60, help="extra time after the end of the retention")
    parser.add_argument("--pause-ms", type=_bounded(0, 60000), default=0, help="pause between two batches")
    return parser.parse_args(argv)


def _refusal(db: Session, args, target: Target) -> str | None:
    if db.scalar(text("SELECT current_database()")) != args.target_database:
        return "REFUSED_OTHER_DATABASE"
    if not args.apply:
        return None
    if os.environ.get("SALUS_RETENTION_CONFIRM") != args.target_database:
        return "REFUSED_NOT_CONFIRMED"
    table = target.model.__tablename__
    if not db.scalar(text("SELECT has_table_privilege(current_user, :t, 'DELETE')"), {"t": table}):
        return "REFUSED_ROLE_CANNOT_DELETE"
    return None


def execute(engine: Engine, args, report: dict[str, object]) -> int:
    target = TARGETS[args.rows]
    with engine.connect() as holder, Session(holder) as db:
        if (refusal := _refusal(db, args, target)) is not None:
            report["outcome"] = refusal
            return REFUSED
        cutoff = db.scalar(text("SELECT now()")) - timedelta(minutes=args.grace_minutes)      # the clock of the database
        by_status = eligible_by_status(db, target, cutoff)
        report.update(cutoff=cutoff.isoformat(), eligible=sum(by_status.values()), eligible_by_status=by_status)
        if not args.apply:
            report["outcome"] = "COUNTED"
            return DONE
        if not db.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK}):
            report["outcome"] = "ANOTHER_RUN_IN_PROGRESS"
            return BUSY
        db.commit()                                        # the lock belongs to the connection, no transaction stays open
        try:
            full = True
            while full and report["batches"] < args.max_batches and not _stop:
                deleted = delete_batch(engine, target, cutoff, args.batch_size)
                report["deleted"] += deleted
                report["batches"] += 1 if deleted else 0
                full = deleted == args.batch_size
                if full and args.pause_ms:
                    time.sleep(args.pause_ms / 1000)
            report["remaining"] = sum(eligible_by_status(db, target, cutoff).values())
        finally:
            db.rollback()
            db.scalar(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK})
            db.commit()
        if not report["remaining"]:
            report["outcome"] = "COMPLETED"
            return DONE
        report["outcome"] = "INTERRUPTED" if _stop else "LIMIT_REACHED" if full else "ROWS_IN_USE"
        return INCOMPLETE


def run(args) -> tuple[int, dict[str, object]]:
    """One run, whole: checks, count and (with --apply) deletion. Never raises: an error is an outcome."""
    report: dict[str, object] = {"event": "retention_run", "rows": args.rows, "mode": "APPLY" if args.apply else "DRY_RUN",
                                 "outcome": "FAILED", "eligible": 0, "deleted": 0, "batches": 0}
    started = time.monotonic()
    code, engine = FAILED, None
    try:
        settings = load_database_settings()
        if settings.app_env is AppEnvironment.TEST:
            require_safe_test_database(settings)
        engine = create_engine(settings.database_dsn(), connect_args={"connect_timeout": 3}, hide_parameters=True)
        code = execute(engine, args, report)
    except Exception as error:                              # a driver message may carry connection data: the class only
        report.update(outcome="FAILED", error_category=type(error).__name__)
    finally:
        if engine is not None:
            engine.dispose()
        report["duration_ms"] = round((time.monotonic() - started) * 1000)
    return code, report


def main(argv=None) -> int:
    code, report = run(_arguments(argv))
    print(json.dumps(report, sort_keys=True), flush=True)
    return code


if __name__ == "__main__":
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    raise SystemExit(main())
