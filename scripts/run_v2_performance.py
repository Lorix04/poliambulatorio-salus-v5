"""Measure the canonical Core hot paths against the synthetic performance DB."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import json
import logging
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

from fastapi.testclient import TestClient
from sqlalchemy import func, select

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
if str(REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(REPOSITORY_ROOT))

from app.v2.demo.generator import DEMO_PASSWORD
from app.v2.appointments.models import Appointment
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from app.v2.notifications.models import OutboxEvent
from app.v2.notifications.worker import OutboxWorker
from app.v2.organization.models import Patient
from app.v2.platform.config import load_settings
from app.v2.shared.clock import FrozenClock
from scripts.generate_v2_performance_data import (
    TARGET_APPOINTMENTS,
    TARGET_AUDIT_EVENTS,
    TARGET_PATIENTS,
    require_performance_database,
)


TARGETS_MS = {
    "patient_search": 500.0,
    "daily_reception_agenda": 700.0,
    "availability": 1000.0,
    "booking": 1000.0,
}


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    rank = max(0, min(len(ordered) - 1, int((len(ordered) * percentile) + 0.999999) - 1))
    return ordered[rank]


def _summary(name: str, values: list[float], errors: int, elapsed: float) -> dict[str, object]:
    result: dict[str, object] = {
        "requests": len(values),
        "errors": errors,
        "error_rate": errors / len(values),
        "p50_ms": round(median(values), 3),
        "p95_ms": round(_percentile(values, 0.95), 3),
        "throughput_rps": round(len(values) / elapsed, 3),
    }
    if name in TARGETS_MS:
        result["target_p95_ms"] = TARGETS_MS[name]
        result["target_pass"] = result["p95_ms"] <= TARGETS_MS[name] and errors == 0
    return result


def _measure(name, request, *, count: int, expected: set[int] = {200}):
    for _ in range(2):
        response = request()
        if response.status_code not in expected:
            raise RuntimeError(f"{name} warm-up failed: {response.status_code} {response.text}")
    values: list[float] = []
    errors = 0
    started_all = perf_counter()
    for _ in range(count):
        started = perf_counter()
        response = request()
        values.append((perf_counter() - started) * 1000)
        errors += response.status_code not in expected
    return _summary(name, values, errors, perf_counter() - started_all)


def _login(client: TestClient, role: str, suffix: str) -> str:
    context = {
        "patient": "PATIENT",
        "sysadmin": "ADMINISTRATION",
    }.get(role, "STAFF")
    response = client.post(
        "/api/v2/auth/login",
        headers={"Origin": "http://testserver"},
        json={
            "email": f"{role}.{suffix}@demo.example.com",
            "password": DEMO_PASSWORD,
            "account_context": context,
        },
    )
    if response.status_code != 200:
        raise RuntimeError(f"{role} benchmark login failed with HTTP {response.status_code}")
    return response.json()["data"]["csrf_token"]


def _logout(client: TestClient, csrf: str) -> None:
    response = client.post(
        "/api/v2/auth/logout",
        headers={"Origin": "http://testserver", "X-CSRF-Token": csrf},
    )
    if response.status_code != 204:
        raise RuntimeError(f"logout failed: {response.status_code}")


def run(*, seed: int, reference_time: datetime, iterations: int, run_label: str) -> dict[str, object]:
    # Keep module import and --help side-effect free: constructing the V2 app is
    # deliberately deferred until the guarded benchmark run begins.
    from app.v2.main import create_app

    logging.disable(logging.CRITICAL)
    settings = load_settings(env_file=None)
    require_performance_database(settings)
    if reference_time.tzinfo is None or reference_time.utcoffset() is None:
        raise RuntimeError("Reference time must be timezone-aware")
    suffix = f"{seed:08x}"
    app = create_app(
        settings,
        clock=FrozenClock(reference_time),
        identity_delivery=InMemoryIdentityDelivery(),
    )
    results: dict[str, object] = {}
    with app.state.session_factory() as db:
        counts = {
            "patients": db.scalar(select(func.count()).select_from(Patient)),
            "appointments": db.scalar(select(func.count()).select_from(Appointment)),
            "audit_events": db.scalar(select(func.count()).select_from(AuditEvent)),
        }
    if (
        counts["patients"] != TARGET_PATIENTS
        or counts["appointments"] < TARGET_APPOINTMENTS
        or counts["audit_events"] < TARGET_AUDIT_EVENTS
    ):
        raise RuntimeError(f"Unexpected performance counts: {counts}")

    with TestClient(app) as client:
        csrf = _login(client, "reception", suffix)
        services = client.get("/api/v2/services?page_size=10").json()["items"]
        locations = client.get("/api/v2/locations?page_size=10").json()["items"]
        service_id = services[0]["public_id"]
        location_id = locations[0]["public_id"]
        results["patient_search"] = _measure(
            "patient_search",
            lambda: client.get("/api/v2/patients?q=Synthetic999&page_size=25"),
            count=iterations,
        )
        results["patient_list"] = _measure(
            "patient_list",
            lambda: client.get("/api/v2/patients?page_size=25"),
            count=iterations,
        )
        results["appointment_list"] = _measure(
            "appointment_list",
            lambda: client.get("/api/v2/appointments?page_size=25"),
            count=iterations,
        )
        results["daily_reception_agenda"] = _measure(
            "daily_reception_agenda",
            lambda: client.get(
                "/api/v2/appointments?local_date="
                f"{reference_time.date().isoformat()}&page_size=100"
            ),
            count=iterations,
        )
        _logout(client, csrf)

        csrf = _login(client, "patient", suffix)
        date_from = (reference_time + timedelta(days=1)).date().isoformat()
        date_to = (reference_time + timedelta(days=90)).date().isoformat()
        availability_url = (
            f"/api/v2/availability?service_public_id={service_id}"
            f"&location_public_id={location_id}&date_from={date_from}"
            f"&date_to={date_to}&limit=100"
        )
        first_url = availability_url.replace("/availability?", "/availability/first?").replace(
            "&limit=100", ""
        )
        results["availability"] = _measure(
            "availability", lambda: client.get(availability_url), count=iterations
        )
        results["first_available"] = _measure(
            "first_available", lambda: client.get(first_url), count=iterations
        )
        candidate_slots: dict[str, dict[str, object]] = {}
        for offset in (1, 31, 61, 91, 121):
            window_from = (reference_time + timedelta(days=offset)).date().isoformat()
            window_to = (reference_time + timedelta(days=offset + 29)).date().isoformat()
            window_url = (
                f"/api/v2/availability?service_public_id={service_id}"
                f"&location_public_id={location_id}&date_from={window_from}"
                f"&date_to={window_to}&limit=100"
            )
            response = client.get(window_url)
            if response.status_code != 200:
                raise RuntimeError(f"Availability setup failed: {response.status_code}")
            for slot in response.json()["items"]:
                candidate_slots[slot["slot_id"]] = slot
        compatible_slots = []
        for slot in sorted(candidate_slots.values(), key=lambda item: item["starts_at"]):
            starts_at = datetime.fromisoformat(slot["starts_at"])
            if not compatible_slots or starts_at >= (
                datetime.fromisoformat(compatible_slots[-1]["starts_at"])
                + timedelta(minutes=45)
            ):
                compatible_slots.append(slot)
        slots = compatible_slots[:20]
        if len(slots) != 20:
            raise RuntimeError("The benchmark requires 20 distinct computed slots")
        booking_sessions = []
        for _slot in slots:
            booking_client = TestClient(app)
            booking_sessions.append(
                (booking_client, _login(booking_client, "patient", suffix))
            )

        def book(index_slot):
            index, slot = index_slot
            booking_client, booking_csrf = booking_sessions[index]
            started = perf_counter()
            response = booking_client.post(
                "/api/v2/appointments",
                headers={
                    "Origin": "http://testserver",
                    "X-CSRF-Token": booking_csrf,
                    "Idempotency-Key": f"perf-booking-{seed}-{run_label}-{index}",
                },
                json={
                    "service_public_id": service_id,
                    "location_public_id": location_id,
                    "starts_at": slot["starts_at"],
                    "practitioner_public_id": slot["practitioner_public_id"],
                    "slot_id": slot["slot_id"],
                },
            )
            return (perf_counter() - started) * 1000, response.status_code

        started = perf_counter()
        try:
            with ThreadPoolExecutor(max_workers=20) as pool:
                booked = list(pool.map(book, enumerate(slots)))
        finally:
            for booking_client, booking_csrf in booking_sessions:
                _logout(booking_client, booking_csrf)
                booking_client.close()
        results["booking"] = _summary(
            "booking",
            [item[0] for item in booked],
            sum(item[1] != 201 for item in booked),
            perf_counter() - started,
        )
        results["patient_portal_appointments"] = _measure(
            "patient_portal_appointments",
            lambda: client.get("/api/v2/appointments?page_size=25"),
            count=iterations,
        )
        _logout(client, csrf)

        csrf = _login(client, "doctor", suffix)
        results["assigned_encounters"] = _measure(
            "assigned_encounters",
            lambda: client.get("/api/v2/encounters?page_size=25"),
            count=iterations,
        )
        results["report_list"] = _measure(
            "report_list",
            lambda: client.get("/api/v2/reports?page_size=25"),
            count=iterations,
        )
        _logout(client, csrf)

        csrf = _login(client, "auditor", suffix)
        results["audit_query"] = _measure(
            "audit_query",
            lambda: client.get("/api/v2/audit-events?page_size=25&outcome=DENIED"),
            count=iterations,
        )
        _logout(client, csrf)

        csrf = _login(client, "health_manager", suffix)
        results["governance_service_list"] = _measure(
            "governance_service_list",
            lambda: client.get("/api/v2/governance/services?page=1&page_size=25"),
            count=iterations,
        )
        _logout(client, csrf)

        csrf = _login(client, "sysadmin", suffix)
        users_response = client.get("/api/v2/admin/users?page=1&page_size=25")
        if users_response.status_code != 200 or not users_response.json()["items"]:
            raise RuntimeError(
                f"admin users setup failed with HTTP {users_response.status_code}"
            )
        target_user_id = users_response.json()["items"][0]["public_id"]
        results["admin_user_list"] = _measure(
            "admin_user_list",
            lambda: client.get("/api/v2/admin/users?page=1&page_size=25"),
            count=iterations,
        )
        results["admin_session_list"] = _measure(
            "admin_session_list",
            lambda: client.get(
                f"/api/v2/admin/users/{target_user_id}/sessions?page=1&page_size=25"
            ),
            count=iterations,
        )
        _logout(client, csrf)

    worker_clock = FrozenClock(reference_time + timedelta(seconds=1))
    worker = OutboxWorker(app.state.session_factory, worker_clock)
    started = perf_counter()
    processed = worker.run_once(batch_size=25)
    worker_elapsed = perf_counter() - started
    with app.state.session_factory() as db:
        pending = int(db.scalar(select(func.count()).select_from(OutboxEvent).where(
            OutboxEvent.status.in_(("PENDING", "PROCESSING"))
        )) or 0)
        lags = [
            (row.processed_at - row.occurred_at).total_seconds()
            for row in db.scalars(select(OutboxEvent).where(
                OutboxEvent.processed_at.is_not(None),
                OutboxEvent.created_at >= reference_time,
            ))
        ]
    results["notification_outbox"] = {
        "processed": processed,
        "pending": pending,
        "wall_ms": round(worker_elapsed * 1000, 3),
        "lag_p95_seconds": round(_percentile(lags, 0.95), 3),
        "target_p95_seconds": 30.0,
        "target_pass": bool(lags) and _percentile(lags, 0.95) < 30 and pending == 0,
    }
    app.state.engine.dispose()
    return {
        "dataset": counts,
        "iterations_per_read_scenario": iterations,
        "booking_concurrency": 20,
        "run_label": run_label,
        "scenarios": results,
        "passed": all(
            not isinstance(value, dict) or value.get("target_pass", True)
            for value in results.values()
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=20260915)
    parser.add_argument("--reference-time", required=True)
    parser.add_argument("--iterations", type=int, default=30)
    parser.add_argument("--run-label", default="run-1")
    args = parser.parse_args()
    result = run(
        seed=args.seed,
        reference_time=datetime.fromisoformat(args.reference_time),
        iterations=args.iterations,
        run_label=args.run_label,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
