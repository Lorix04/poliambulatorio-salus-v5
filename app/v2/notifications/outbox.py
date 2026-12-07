"""Core product-event producers (C03.1: plus RECEPTION-scope appointment events)."""

from __future__ import annotations

from app.v2.notifications.models import OutboxEvent, PRODUCT_EVENT_TYPES


class ProductOutbox:
    """Append product events inside the caller's business transaction."""

    def __init__(self, clock):
        self.clock = clock

    def emit(
        self,
        db,
        *,
        event_type,
        aggregate_type,
        aggregate_public_id,
        aggregate_version,
        organization_id,
        recipient_scope,
        payload,
        request_id=None,
    ):
        if event_type not in PRODUCT_EVENT_TYPES:
            raise ValueError("Unsupported product event")
        now = self.clock.now()
        row = OutboxEvent(
            organization_id=organization_id,
            event_type=event_type,
            aggregate_type=aggregate_type,
            aggregate_public_id=aggregate_public_id,
            aggregate_version=aggregate_version,
            recipient_scope=recipient_scope,
            payload_json=payload,
            status="PENDING",
            attempts=0,
            available_at=now,
            occurred_at=now,
            created_at=now,
            updated_at=now,
            request_id=request_id,
        )
        db.add(row)
        return row

    def appointment_event(self, db, appointment, event_type, *, request_id=None, recipient_scope="PATIENT_AND_STAFF"):
        return self.emit(
            db,
            event_type=event_type,
            aggregate_type="Appointment",
            aggregate_public_id=appointment.public_id,
            aggregate_version=appointment.version,
            organization_id=appointment.organization_id,
            recipient_scope=recipient_scope,
            payload={
                "schema_version": 1,
                "starts_at": appointment.starts_at.isoformat(),
                "service_name": appointment.service_name_snapshot,
            },
            request_id=request_id,
        )

    def report_event(self, db, report, event_code, *, request_id=None):
        return self.emit(
            db,
            event_type=event_code,
            aggregate_type="Report",
            aggregate_public_id=report.public_id,
            aggregate_version=report.version,
            organization_id=report.organization_id,
            recipient_scope="PATIENT",
            payload={"schema_version": 1},
            request_id=request_id,
        )
