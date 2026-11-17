"""Phase 19 structured logging, correlation and bounded telemetry tests."""

from __future__ import annotations

import io
import json
import logging
from urllib.request import urlopen
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.main import create_app
from app.v2.identity.models import AuditEvent
from app.v2.notifications.models import OutboxEvent
from app.v2.notifications.worker import OutboxWorker
from app.v2.observability.logging import StructuredEventLogger
from app.v2.observability.metrics import MetricsRegistry, collect_outbox_snapshot
from app.v2.observability.server import start_metrics_server
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import NOW
from tests_v2.test_audit_outbox_notifications import report_event_fixture


def _capturing_logger(component="test"):
    stream = io.StringIO()
    logger = logging.Logger(f"salus-test-{component}", level=logging.INFO)
    logger.addHandler(logging.StreamHandler(stream))
    return StructuredEventLogger(logger, component=component, environment="test"), stream


def test_http_log_and_metrics_use_route_template_and_request_correlation(runtime_settings) -> None:
    app = create_app(runtime_settings)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    api_logger = app.state.operational_logger._logger
    api_logger.addHandler(handler)
    public_id = "123e4567-e89b-42d3-a456-426614174000"
    request_id = "phase19-correlation"
    try:
        with TestClient(app) as client:
            response = client.get(
                f"/api/v2/reports/{public_id}", headers={"X-Request-ID": request_id}
            )
            assert response.status_code == 401
            assert response.headers["X-Request-ID"] == request_id
            metrics = client.get("/metrics")
            assert metrics.status_code == 200
            assert "/api/v2/reports/{public_id}" in metrics.text
            assert public_id not in metrics.text
            assert "/metrics" not in app.openapi()["paths"]
    finally:
        api_logger.removeHandler(handler)
    records = [json.loads(line) for line in stream.getvalue().splitlines() if line.startswith("{")]
    event = next(item for item in records if item.get("request_id") == request_id)
    assert event["route"] == "/api/v2/reports/{public_id}"
    assert event["status"] == 401 and event["result"] == "client_error"
    assert public_id not in stream.getvalue()


def test_metric_registry_rejects_dynamic_path_cardinality() -> None:
    registry = MetricsRegistry()
    public_id = "123e4567-e89b-42d3-a456-426614174000"
    registry.observe_http(
        method="GET", route=f"/api/v2/patients/{public_id}", status=404, duration=0.1
    )
    output = registry.render()
    assert public_id not in output
    assert 'route="unmatched"' in output
    for forbidden in ("email", "patient_id", "appointment_id", "report_id", "document_id"):
        assert forbidden not in output.lower()
    registry.observe_worker_poll_failure()
    assert "salus_outbox_worker_poll_failures_total 1" in registry.render()


def test_structured_logger_rejects_non_allowlisted_clinical_or_secret_fields() -> None:
    logger, stream = _capturing_logger()
    for forbidden_field in ("clinical_body", "password", "token", "email"):
        with pytest.raises(ValueError, match="Unsupported operational log field"):
            logger.emit(logging.INFO, "unsafe", **{forbidden_field: "must-not-log"})
    assert stream.getvalue() == ""


def test_worker_logs_claim_success_and_correlated_bounded_metrics(identity_database) -> None:
    _fixture, _doctor, _service, _report, _recipient = report_event_fixture(identity_database)
    with identity_database() as db:
        outbox_request_id = db.scalar(select(OutboxEvent.request_id))
        audit_request_ids = set(db.scalars(select(AuditEvent.request_id)))
    assert outbox_request_id == "finalize"
    assert outbox_request_id in audit_request_ids
    registry = MetricsRegistry()
    logger, stream = _capturing_logger("worker")
    worker = OutboxWorker(
        identity_database, FrozenClock(NOW), metrics=registry,
        operational_logger=logger,
    )
    assert worker.run_once() == 1
    snapshot = collect_outbox_snapshot(identity_database, NOW)
    output = registry.render(outbox=snapshot)
    assert 'event_type="REPORT_FINALIZED",result="claimed"' in output
    assert 'event_type="REPORT_FINALIZED",result="success"' in output
    assert "salus_outbox_processing_duration_seconds_count" in output
    assert 'status="PROCESSED"} 1' in output
    records = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [record["event"] for record in records] == ["outbox_claim", "outbox_delivery"]
    assert all(record["request_id"] == "finalize" for record in records)
    assert all(UUID(record["event_public_id"]) for record in records)
    serialized = stream.getvalue().lower()
    for forbidden in ("service_name", "patient", "report narrative", "payload", "token", "password"):
        assert forbidden not in serialized


def test_worker_failure_records_retry_without_exception_text_or_payload(identity_database) -> None:
    report_event_fixture(identity_database)
    registry = MetricsRegistry()
    logger, stream = _capturing_logger("worker")

    def fail(_event):
        raise RuntimeError("secret payload must not be logged")

    worker = OutboxWorker(
        identity_database, FrozenClock(NOW), after_notifications=fail,
        metrics=registry, operational_logger=logger,
    )
    worker.run_once()
    output = registry.render(outbox=collect_outbox_snapshot(identity_database, NOW))
    assert 'result="retry"' in output
    assert "secret payload" not in stream.getvalue()
    record = json.loads(stream.getvalue().splitlines()[-1])
    assert record["result"] == "retry"
    assert record["error_category"] == "RuntimeError"


def test_metrics_db_failure_is_503_but_health_remains_live(runtime_settings, monkeypatch) -> None:
    monkeypatch.setattr(
        "app.v2.observability.api.collect_outbox_snapshot",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("sensitive DSN")),
    )
    with TestClient(create_app(runtime_settings)) as client:
        metrics = client.get("/metrics")
        health = client.get("/health")
    assert metrics.status_code == 503 and metrics.text == "metrics unavailable\n"
    assert "sensitive DSN" not in metrics.text
    assert health.status_code == 200


def test_worker_metrics_server_is_internal_shape_and_stops_cleanly(identity_database) -> None:
    registry = MetricsRegistry()
    server, thread = start_metrics_server(
        "127.0.0.1", 0, registry, identity_database, FrozenClock(NOW)
    )
    try:
        with urlopen(f"http://127.0.0.1:{server.server_port}/metrics", timeout=2) as response:
            body = response.read().decode("utf-8")
            assert response.status == 200
            assert response.headers["Cache-Control"] == "no-store"
            assert "salus_outbox_events" in body
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    assert thread.is_alive() is False


def test_public_proxy_does_not_forward_metrics_and_disables_raw_access_log() -> None:
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    nginx = (root / "infrastructure/nginx/default.conf").read_text(encoding="utf-8")
    compose = (root / "compose.v2.yml").read_text(encoding="utf-8")
    dockerfile = (root / "Dockerfile").read_text(encoding="utf-8")
    assert "location = /metrics { return 404; }" in nginx
    assert "access_log off;" in nginx
    assert "--no-access-log" in compose and "--no-access-log" in dockerfile
    assert 'ports:\n      - "9100' not in compose
    assert 'expose:\n      - "9100"' in compose
