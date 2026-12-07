"""Persistent product outbox and in-app notification inbox."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


PRODUCT_EVENT_TYPES = frozenset(
    {
        "APPOINTMENT_BOOKED",
        "APPOINTMENT_RESCHEDULED",
        "APPOINTMENT_CANCELLED",
        "APPOINTMENT_CLOSURE_REQUIRED",
        "REPORT_FINALIZED",
        "REPORT_AMENDED",
    }
)


class OutboxEvent(EntityBase):
    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint(
            "event_type IN ('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED',"
            "'APPOINTMENT_CANCELLED','APPOINTMENT_CLOSURE_REQUIRED','REPORT_FINALIZED','REPORT_AMENDED')",
            name="ck_outbox_events_type",
        ),
        CheckConstraint(
            "aggregate_type IN ('Appointment','Report')",
            name="ck_outbox_events_aggregate_type",
        ),
        CheckConstraint(
            "(aggregate_type='Appointment' AND event_type IN "
            "('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED','APPOINTMENT_CANCELLED','APPOINTMENT_CLOSURE_REQUIRED')) "
            "OR (aggregate_type='Report' AND event_type IN ('REPORT_FINALIZED','REPORT_AMENDED'))",
            name="ck_outbox_events_type_matches_aggregate",
        ),
        CheckConstraint(
            "recipient_scope IN ('PATIENT','PATIENT_AND_STAFF','RECEPTION')",
            name="ck_outbox_events_recipient_scope",
        ),
        CheckConstraint(
            "status IN ('PENDING','PROCESSING','PROCESSED','DEAD_LETTER')",
            name="ck_outbox_events_status",
        ),
        CheckConstraint(
            "attempts >= 0 AND attempts <= 10",
            name="ck_outbox_events_attempts",
        ),
        CheckConstraint(
            "jsonb_typeof(payload_json) = 'object'",
            name="ck_outbox_events_payload_object",
        ),
        CheckConstraint(
            "payload_json - ARRAY['schema_version','starts_at','service_name'] = '{}'::jsonb",
            name="ck_outbox_events_payload_allowlist",
        ),
        UniqueConstraint(
            "aggregate_type",
            "aggregate_public_id",
            "aggregate_version",
            "event_type",
            "recipient_scope",
            name="uq_outbox_events_logical_event",
        ),
        Index("ix_outbox_events_claim", "status", "available_at", "created_at"),
        Index(
            "ix_outbox_events_aggregate",
            "aggregate_type",
            "aggregate_public_id",
            "aggregate_version",
        ),
    )

    organization_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(32), nullable=False)
    aggregate_public_id: Mapped[UUID] = mapped_column(nullable=False)
    aggregate_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    recipient_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_json: Mapped[dict[str, object]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="PENDING", server_default=text("'PENDING'")
    )
    attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    processing_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_category: Mapped[str | None] = mapped_column(String(64))
    request_id: Mapped[str | None] = mapped_column(String(128))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Notification(EntityBase):
    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(
            "notification_type IN ('APPOINTMENT_BOOKED','APPOINTMENT_RESCHEDULED',"
            "'APPOINTMENT_CANCELLED','APPOINTMENT_CLOSURE_REQUIRED','REPORT_FINALIZED','REPORT_AMENDED')",
            name="ck_notifications_type",
        ),
        CheckConstraint(
            "state IN ('UNREAD','READ','ARCHIVED')",
            name="ck_notifications_state",
        ),
        UniqueConstraint(
            "source_event_public_id",
            "recipient_user_id",
            "notification_type",
            name="uq_notifications_delivery",
        ),
        Index(
            "ix_notifications_recipient_state_created",
            "recipient_user_id",
            "state",
            "created_at",
        ),
    )

    recipient_user_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    source_event_public_id: Mapped[UUID] = mapped_column(nullable=False)
    notification_type: Mapped[str] = mapped_column(String(48), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    message: Mapped[str] = mapped_column(String(320), nullable=False)
    resource_type: Mapped[str] = mapped_column(String(32), nullable=False)
    resource_public_id: Mapped[UUID] = mapped_column(nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="UNREAD", server_default=text("'UNREAD'")
    )
    version: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1, server_default=text("1")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
