"""PostgreSQL outbox worker for Core in-app notifications."""

from __future__ import annotations

import argparse
import logging
import signal
import threading
import time
from datetime import timedelta

from sqlalchemy import and_, exists, or_, select
from sqlalchemy.dialects.postgresql import insert

from app.v2.appointments.models import Appointment, AppointmentHistory
from app.v2.identity.models import Role, User, UserRole
from app.v2.notifications.models import Notification, OutboxEvent
from app.v2.organization.models import Practitioner, StaffMember
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import Report
from app.v2.observability.logging import configure_structured_logger
from app.v2.observability.metrics import MetricsRegistry, Timer
from app.v2.observability.server import start_metrics_server


MAX_ATTEMPTS = 10
LEASE_SECONDS = 30


class OutboxWorker:
    def __init__(
        self, session_factory, clock, *, after_notifications=None,
        metrics=None, operational_logger=None,
    ):
        self.session_factory = session_factory
        self.clock = clock
        self.after_notifications = after_notifications or (lambda _event: None)
        self.metrics = metrics or MetricsRegistry()
        self.operational_logger = operational_logger

    def run_once(self, *, batch_size=25):
        event_ids = self._claim(batch_size)
        for event_id in event_ids:
            self._deliver(event_id)
        return len(event_ids)

    def _claim(self, batch_size):
        now = self.clock.now()
        # A correlated alias keeps event versions for one aggregate strictly ordered.
        older = OutboxEvent.__table__.alias("older")
        statement = (
            select(OutboxEvent)
            .where(
                or_(
                    and_(OutboxEvent.status == "PENDING", OutboxEvent.available_at <= now),
                    and_(OutboxEvent.status == "PROCESSING", OutboxEvent.processing_until <= now),
                ),
                ~exists(
                    select(older.c.id).where(
                        older.c.aggregate_type == OutboxEvent.aggregate_type,
                        older.c.aggregate_public_id == OutboxEvent.aggregate_public_id,
                        older.c.aggregate_version < OutboxEvent.aggregate_version,
                        older.c.status.notin_(("PROCESSED", "DEAD_LETTER")),
                    )
                ),
            )
            .order_by(OutboxEvent.created_at, OutboxEvent.id)
            .limit(batch_size)
            .with_for_update(skip_locked=True)
        )
        with self.session_factory.begin() as db:
            rows = list(db.scalars(statement))
            claimed = []
            for row in rows:
                row.status = "PROCESSING"
                row.attempts += 1
                row.processing_until = now + timedelta(seconds=LEASE_SECONDS)
                row.updated_at = now
                claimed.append((row.id, str(row.public_id), row.event_type, row.attempts, row.request_id))
        for _id, public_id, event_type, attempt, request_id in claimed:
            self.metrics.observe_worker(event_type=event_type, result="claimed")
            self._log(
                logging.INFO, "outbox_claim", request_id=request_id,
                event_public_id=public_id, event_type=event_type,
                attempt=attempt, result="claimed",
            )
        return [item[0] for item in claimed]

    def _deliver(self, event_id):
        timer = Timer()
        try:
            with self.session_factory.begin() as db:
                event = db.get(OutboxEvent, event_id, with_for_update=True)
                if event is None or event.status != "PROCESSING":
                    return
                self._validate_payload(event)
                recipients = self._recipients(db, event, self.clock.now())
                title, message = self._content(event.event_type, event.recipient_scope)
                for user_id in recipients:
                    db.execute(
                        insert(Notification)
                        .values(
                            recipient_user_id=user_id,
                            source_event_public_id=event.public_id,
                            notification_type=event.event_type,
                            title=title,
                            message=message,
                            resource_type=event.aggregate_type,
                            resource_public_id=event.aggregate_public_id,
                            state="UNREAD",
                            version=1,
                            created_at=event.occurred_at,
                        )
                        .on_conflict_do_nothing(
                            constraint="uq_notifications_delivery"
                        )
                    )
                self.after_notifications(event)
                event.status = "PROCESSED"
                event.processed_at = self.clock.now()
                event.processing_until = None
                event.last_error_category = None
                event.updated_at = event.processed_at
                summary = (
                    str(event.public_id), event.event_type, event.attempts,
                    event.request_id,
                )
            duration = timer.elapsed()
            self.metrics.observe_worker(
                event_type=summary[1], result="success", duration=duration
            )
            self._log(
                logging.INFO, "outbox_delivery", event_public_id=summary[0],
                event_type=summary[1], attempt=summary[2],
                request_id=summary[3], result="success",
                duration_ms=round(duration * 1000, 3),
            )
        except Exception as exc:
            summary = self._record_failure(event_id, type(exc).__name__)
            if summary is not None:
                duration = timer.elapsed()
                result = "dead_letter" if summary[3] == "DEAD_LETTER" else "retry"
                self.metrics.observe_worker(
                    event_type=summary[1], result=result, duration=duration
                )
                self._log(
                    logging.WARNING, "outbox_delivery",
                    event_public_id=summary[0], event_type=summary[1],
                    attempt=summary[2], result=result,
                    error_category=summary[4], request_id=summary[5],
                    duration_ms=round(duration * 1000, 3),
                )

    def _record_failure(self, event_id, category):
        now = self.clock.now()
        with self.session_factory.begin() as db:
            event = db.get(OutboxEvent, event_id, with_for_update=True)
            if event is None or event.status != "PROCESSING":
                return None
            event.last_error_category = category[:64]
            event.processing_until = None
            event.updated_at = now
            if event.attempts >= MAX_ATTEMPTS:
                event.status = "DEAD_LETTER"
            else:
                event.status = "PENDING"
                # Deterministic bounded jitter derived from the public id.
                jitter = event.public_id.int % 5
                delay = min(3600, (2 ** min(event.attempts, 10)) + jitter)
                event.available_at = now + timedelta(seconds=delay)
            return (
                str(event.public_id),
                event.event_type,
                event.attempts,
                event.status,
                category,
                event.request_id,
            )

    def _log(self, level, event, **fields):
        if self.operational_logger is not None:
            self.operational_logger.emit(level, event, **fields)

    @staticmethod
    def _validate_payload(event):
        expected = (
            {"schema_version", "starts_at", "service_name"}
            if event.aggregate_type == "Appointment"
            else {"schema_version"}
        )
        if set(event.payload_json) != expected or event.payload_json.get("schema_version") != 1:
            raise ValueError("unsupported product event payload")
        if event.aggregate_type == "Appointment" and not all(
            isinstance(event.payload_json.get(key), str) and event.payload_json[key]
            for key in ("starts_at", "service_name")
        ):
            raise ValueError("invalid appointment event payload")

    @staticmethod
    def _recipients(db, event, now):
        if event.aggregate_type == "Appointment":
            appointment = db.scalar(
                select(Appointment).where(Appointment.public_id == event.aggregate_public_id)
            )
            if appointment is None:
                raise LookupError("aggregate unavailable")
            if event.recipient_scope == "RECEPTION":
                # C03.1 F26 (review N1): Reception users only, never the Patient or the practitioner.
                return OutboxWorker._reception_recipients(db, event, appointment, now)
            users = set(
                db.scalars(
                    select(PatientAccountLink.user_id).where(
                        PatientAccountLink.patient_id == appointment.patient_id,
                        PatientAccountLink.status == "ACTIVE",
                        PatientAccountLink.user_id.is_not(None),
                    )
                )
            )
            if event.recipient_scope == "PATIENT_AND_STAFF":
                staff_user = db.scalar(
                    select(StaffMember.user_id)
                    .join(Practitioner, Practitioner.staff_member_id == StaffMember.id)
                    .where(
                        Practitioner.id == appointment.practitioner_id,
                        StaffMember.user_id.is_not(None),
                    )
                )
                if staff_user is not None:
                    users.add(staff_user)
            return sorted(user for user in users if user is not None)
        if event.aggregate_type == "Report":
            report = db.scalar(select(Report).where(Report.public_id == event.aggregate_public_id))
            if report is None:
                raise LookupError("aggregate unavailable")
            return list(
                db.scalars(
                    select(PatientAccountLink.user_id)
                    .where(
                        PatientAccountLink.patient_id == report.patient_id,
                        PatientAccountLink.status == "ACTIVE",
                        PatientAccountLink.user_id.is_not(None),
                    )
                    .order_by(PatientAccountLink.user_id)
                )
            )
        raise LookupError("unsupported aggregate")

    @staticmethod
    def _reception_recipients(db, event, appointment, now):
        """Review N2: the role-validity predicate of AuthorizationService (current, active, active role, validity
        window) plus an ACTIVE user, the appointment's organization and an org-wide or same-site assignment, resolved
        when the event is processed (a role revoked meanwhile receives nothing)."""
        if event.event_type == "APPOINTMENT_CLOSURE_REQUIRED":
            closed = db.scalar(select(AppointmentHistory.id).where(
                AppointmentHistory.appointment_id == appointment.id,
                AppointmentHistory.event_code == "ADMINISTRATIVELY_CLOSED",
            ))
            if appointment.status != "CHECKED_IN" or closed is not None:
                return []  # review N3: closed (or no longer pending) before processing, no stale notification
        return list(db.scalars(
            select(UserRole.user_id)
            .join(Role, Role.id == UserRole.role_id)
            .join(User, User.id == UserRole.user_id)
            .where(
                Role.code == "RECEPTION",
                Role.active.is_(True),
                UserRole.is_current.is_(True),
                UserRole.active.is_(True),
                (UserRole.valid_from.is_(None) | (UserRole.valid_from <= now)),
                (UserRole.valid_until.is_(None) | (now < UserRole.valid_until)),
                User.status == "ACTIVE",
                UserRole.organization_id == appointment.organization_id,
                (UserRole.location_id.is_(None) | (UserRole.location_id == appointment.location_id)),
            )
            .distinct()
            .order_by(UserRole.user_id)
        ))

    @staticmethod
    def _content(event_type, recipient_scope="PATIENT"):
        if recipient_scope == "RECEPTION":
            # Fixed administrative texts: no patient identity, no service, no clinical reason.
            return {
                "APPOINTMENT_BOOKED": ("Prenotazione dal portale", "Un paziente ha prenotato una visita dal portale."),
                "APPOINTMENT_CANCELLED": ("Disdetta dal portale", "Un paziente ha annullato una visita dal portale."),
                "APPOINTMENT_RESCHEDULED": ("Spostamento dal portale", "Un paziente ha spostato una visita dal portale."),
                "APPOINTMENT_CLOSURE_REQUIRED": ("Visita da chiudere", "Una visita avviata richiede la chiusura amministrativa."),
            }[event_type]
        content = {
            "APPOINTMENT_BOOKED": ("Visita prenotata", "Una visita è stata prenotata."),
            "APPOINTMENT_RESCHEDULED": ("Visita spostata", "L'orario di una visita è stato aggiornato."),
            "APPOINTMENT_CANCELLED": ("Visita annullata", "Una visita è stata annullata."),
            "REPORT_FINALIZED": ("Nuovo referto", "Un referto è disponibile."),
            "REPORT_AMENDED": ("Referto aggiornato", "È disponibile una correzione del referto."),
        }
        return content[event_type]


def main():
    from app.v2.platform.config import load_database_settings
    from app.v2.platform.database import create_session_factory, create_v2_engine
    from app.v2.shared.clock import SystemClock

    parser = argparse.ArgumentParser(description="Salus V2 transactional outbox worker")
    parser.add_argument("--once", action="store_true", help="process one batch and exit")
    parser.add_argument("--poll-seconds", type=float, default=2.0)
    parser.add_argument("--metrics-host", default="0.0.0.0")
    parser.add_argument("--metrics-port", type=int, default=9100)
    args = parser.parse_args()
    settings = load_database_settings()
    engine = create_v2_engine(settings)
    stopping = threading.Event()
    metrics = MetricsRegistry()
    operational_logger = configure_structured_logger(
        component="worker", environment=settings.app_env.value
    )
    metrics_server = metrics_thread = None

    def request_stop(_signum, _frame):
        stopping.set()

    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, request_stop)
    try:
        session_factory = create_session_factory(engine)
        worker = OutboxWorker(
            session_factory, SystemClock(), metrics=metrics,
            operational_logger=operational_logger,
        )
        if args.once:
            worker.run_once()
        else:
            metrics_server, metrics_thread = start_metrics_server(
                args.metrics_host, args.metrics_port, metrics,
                session_factory, worker.clock,
            )
            while not stopping.is_set():
                try:
                    processed = worker.run_once()
                except Exception as exc:
                    metrics.observe_worker_poll_failure()
                    operational_logger.emit(
                        logging.ERROR, "outbox_poll", result="failed",
                        error_category=type(exc).__name__,
                    )
                    stopping.wait(max(0.1, args.poll_seconds))
                    continue
                if processed == 0:
                    stopping.wait(max(0.1, args.poll_seconds))
    finally:
        if metrics_server is not None:
            metrics_server.shutdown()
            metrics_server.server_close()
        if metrics_thread is not None:
            metrics_thread.join(timeout=3)
        engine.dispose()


if __name__ == "__main__":
    main()
