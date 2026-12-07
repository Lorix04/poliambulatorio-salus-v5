"""Phase 6 appointment, history, idempotency and occupancy persistence."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


class Appointment(EntityBase):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint("status IN ('BOOKED','CHECKED_IN','FULFILLED','CANCELLED','NO_SHOW')", name="ck_appointments_status"),
        CheckConstraint("starts_at < ends_at", name="ck_appointments_interval"),
        CheckConstraint("occupancy_starts_at < occupancy_ends_at", name="ck_appointments_occupancy_interval"),
        CheckConstraint("duration_minutes > 0", name="ck_appointments_duration_positive"),
        CheckConstraint("buffer_before_minutes >= 0 AND buffer_after_minutes >= 0", name="ck_appointments_buffers_nonnegative"),
        CheckConstraint("price_amount_snapshot IS NULL OR price_amount_snapshot >= 0", name="ck_appointments_price_nonnegative"),
        CheckConstraint("price_currency_snapshot = 'EUR'", name="ck_appointments_currency_eur"),
        Index("ix_appointments_patient_time", "patient_id", "starts_at", "public_id"),
        Index("ix_appointments_practitioner_time", "practitioner_id", "starts_at", "status"),
        Index("ix_appointments_org_time", "organization_id", "starts_at", "public_id"),
    )

    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    room_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False)
    healthcare_service_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occupancy_starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    occupancy_ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    service_code_snapshot: Mapped[str] = mapped_column(String(64), nullable=False)
    service_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_before_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_after_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    price_amount_snapshot: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    price_currency_snapshot: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR", server_default=text("'EUR'"))
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="BOOKED", server_default=text("'BOOKED'"))
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AppointmentHistory(EntityBase):
    __tablename__ = "appointment_history"
    __table_args__ = (
        UniqueConstraint("appointment_id", "sequence", name="uq_appointment_history_sequence"),
        CheckConstraint("event_code IN ('BOOKED','RESCHEDULED','CANCELLED','NO_SHOW','CHECKED_IN','FULFILLED','ADMINISTRATIVELY_CLOSED','CHECK_IN_RECTIFIED')", name="ck_appointment_history_event"),
        CheckConstraint(
            "actor_user_id IS NOT NULL OR reason_code='LEGACY_IMPORT'",
            name="ck_appointment_history_import_actor",
        ),
        Index("ix_appointment_history_time", "appointment_id", "occurred_at"),
    )

    appointment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=False)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_code: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    before_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    after_json: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))


class IdempotencyRecord(EntityBase):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "endpoint", "idempotency_key", name="uq_idempotency_scope_key"),
        CheckConstraint("status IN ('IN_PROGRESS','COMPLETED')", name="ck_idempotency_status"),
        Index("ix_idempotency_expiry", "expires_at"),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    endpoint: Mapped[str] = mapped_column(String(160), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_fingerprint: Mapped[bytes] = mapped_column(LargeBinary(32), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    result_appointment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=True)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ResourceOccupancy(EntityBase):
    __tablename__ = "resource_occupancy"
    __table_args__ = (
        UniqueConstraint("appointment_id", name="uq_resource_occupancy_appointment"),
        UniqueConstraint("schedule_block_id", name="uq_resource_occupancy_schedule_block"),
        CheckConstraint("(appointment_id IS NOT NULL) <> (schedule_block_id IS NOT NULL)", name="ck_resource_occupancy_owner_xor"),
        CheckConstraint("starts_at < ends_at", name="ck_resource_occupancy_interval"),
        Index("ix_resource_occupancy_practitioner_time", "practitioner_id", "starts_at", "ends_at"),
        Index("ix_resource_occupancy_room_time", "room_id", "starts_at", "ends_at"),
    )

    appointment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("appointments.id", ondelete="CASCADE"), nullable=True)
    schedule_block_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("schedule_blocks.id", ondelete="CASCADE"), nullable=True)
    practitioner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    active: Mapped[bool] = mapped_column(nullable=False)
