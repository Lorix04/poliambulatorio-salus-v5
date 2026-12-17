"""C08.1 OT-01: the daily run of the token retention. PREPARED, NOT SCHEDULED. Runbook: docs/v2/operations-plan.md.

    python -m app.v2.operations.retention_job --environment test --target-database NAME --log-directory DIR            # dry run
    SALUS_RETENTION_CONFIRM=NAME python -m app.v2.operations.retention_job ... --apply

One run: the log is opened first (no log, no work), then the environment is checked, then a dry run, then with --apply the deletion,
with every check of app.v2.operations.retention (database, confirmation, role, one run at a time). Operation tokens only: the
idempotency records are not reachable from here.

LOG_NAME gets one JSON line per step, written to disk at once, with counts only. A run that is not a SUCCESS also leaves a notice for
the technical administrator in DIR/notices: this module sends nothing, the installation decides how the notice is delivered.
"""
from __future__ import annotations

import argparse
import json
import os
import signal
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from app.v2.operations import retention
from app.v2.platform.config import AppEnvironment, load_database_settings

LOG_NAME = "token-retention.jsonl"
RESULTS = {retention.DONE: "SUCCESS", retention.BUSY: "INCOMPLETE", retention.INCOMPLETE: "INCOMPLETE"}     # everything else: FAILURE
MESSAGES = {
    "INCOMPLETE": "Pulizia dei token operativi incompleta ({outcome}): eliminati {deleted}, righe ancora scadute {remaining}. "
                  "Riprende dalla prossima esecuzione.",
    "FAILURE": "Pulizia dei token operativi non riuscita ({outcome}): eliminati {deleted}. Serve una verifica prima della prossima esecuzione.",
    "UNFINISHED": "Una pulizia precedente dei token operativi non si era conclusa. I lotti già confermati restano validi; "
                  "questa esecuzione ha ripreso il lavoro ({outcome}).",
}


def _arguments(argv):
    parser = argparse.ArgumentParser(prog="python -m app.v2.operations.retention_job", description="Daily retention of the operation tokens (dry run by default).")
    parser.add_argument("--environment", required=True, choices=[item.value for item in AppEnvironment], help="environment this run is meant for")
    parser.add_argument("--target-database", required=True)
    parser.add_argument("--log-directory", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--run-id", type=UUID, help="name of this run in the log, when the caller must find it")
    for name in ("--batch-size", "--max-batches", "--pause-ms", "--grace-minutes"):
        parser.add_argument(name)                        # checked by the retention command
    return parser.parse_args(argv)


def _write(path: Path, entry: dict[str, object], mode: str) -> None:
    with path.open(mode, encoding="utf-8") as file:
        file.write(json.dumps(entry, sort_keys=True, ensure_ascii=False) + "\n")
        file.flush()
        os.fsync(file.fileno())


def _unfinished(path: Path) -> list[str]:
    """The deletion runs that started and never ended (killed, host stopped) and that no later run has reported."""
    text = path.read_text("utf-8") if path.exists() else ""
    if text and not text.endswith("\n"):                 # a crash cut the last line: the next record starts on a line of its own
        with path.open("a", encoding="utf-8") as file:
            file.write("\n")
    started: list[str] = []
    for line in text.splitlines():
        try:
            entry = json.loads(line)
            if entry["event"] == "retention_job_started" and entry["apply"]:
                started.append(entry["run_id"])
            elif entry["event"] == "retention_job_finished":
                started = [run for run in started if run != entry["run_id"] and run not in entry["unfinished_runs"]]
        except (ValueError, TypeError, KeyError):        # not a whole record
            continue
    return started


def _options(args) -> list[str]:
    options = ["--target-database", args.target_database]
    for name in ("batch_size", "max_batches", "pause_ms", "grace_minutes"):
        if (value := getattr(args, name)) is not None:
            options += ["--" + name.replace("_", "-"), value]
    return options


def _work(args, count, delete, record) -> tuple[int, dict[str, object]]:
    try:
        if load_database_settings().app_env.value != args.environment:
            return retention.REFUSED, {"outcome": "REFUSED_OTHER_ENVIRONMENT"}
    except Exception as error:
        return retention.FAILED, {"outcome": "FAILED", "error_category": type(error).__name__}
    code, report = retention.run(count)
    record(report)
    if code == retention.DONE and args.apply:
        code, report = retention.run(delete)
        record(report)
    return code, report


def main(argv=None) -> int:
    args = _arguments(argv)
    count, delete = (retention._arguments([*_options(args), *extra]) for extra in ([], ["--apply"]))      # a wrong option stops here
    run_id, log = str(args.run_id or uuid4()), args.log_directory / LOG_NAME

    def record(entry: dict[str, object]) -> None:
        entry = {"run_id": run_id, "at": datetime.now(UTC).isoformat(), **entry}
        _write(log, entry, "a")
        print(json.dumps(entry, sort_keys=True), flush=True)

    try:
        (args.log_directory / "notices").mkdir(parents=True, exist_ok=True)
        unfinished = _unfinished(log)
        record({"event": "retention_job_started", "environment": args.environment, "database": args.target_database, "apply": args.apply})
        code, report = _work(args, count, delete, record)
        result = RESULTS.get(code, "FAILURE")
        # only a run that held the lock knows that the others are over
        reported = unfinished if args.apply and code in (retention.DONE, retention.INCOMPLETE) else []
        counted = report.get("remaining", report.get("eligible") if "cutoff" in report and code != retention.FAILED else None)      # None: not known
        final = {"result": result, "exit_code": code, "outcome": report["outcome"], "apply": args.apply, "deleted": report.get("deleted", 0),
                 "remaining": counted, "unfinished_before": len(reported), "unfinished_runs": reported,
                 **({"error_category": report["error_category"]} if "error_category" in report else {})}
        reason = result if result != "SUCCESS" else "UNFINISHED" if final["unfinished_before"] else None
        if reason:                                       # before the last line: a run is finished only when its notice exists
            _write(args.log_directory / "notices" / f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{run_id}.json",
                   {"run_id": run_id, "recipient": "TECHNICAL_ADMINISTRATOR", "environment": args.environment, "database": args.target_database,
                    "message": " ".join(MESSAGES[key].format(**final) for key in (reason, "UNFINISHED" if reported and reason != "UNFINISHED" else None) if key), **final}, "x")
        record({"event": "retention_job_finished", **final})
        return code
    except OSError as error:
        print(json.dumps({"event": "retention_job_finished", "run_id": run_id, "result": "FAILURE", "outcome": "LOG_NOT_WRITABLE",
                          "error_category": type(error).__name__}), flush=True)
        return retention.FAILED


if __name__ == "__main__":
    signal.signal(signal.SIGINT, retention.request_stop)
    signal.signal(signal.SIGTERM, retention.request_stop)
    raise SystemExit(main())
