"""Persistent Phase 5 scheduling inputs; free slots are deliberately absent."""

from __future__ import annotations

from datetime import date, datetime, time

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.organization.models import VersionedMaster


class AvailabilityTemplate(VersionedMaster):
    __tablename__ = "availability_templates"
    __table_args__ = (
        UniqueConstraint(
            "practitioner_id",
            "location_id",
            "healthcare_service_id",
            "weekday",
            "local_start",
            "valid_from",
            name="uq_availability_templates_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("weekday BETWEEN 0 AND 6", name="ck_availability_templates_weekday"),
        CheckConstraint("local_start < local_end", name="ck_availability_templates_local_range"),
        CheckConstraint("valid_from <= valid_until", name="ck_availability_templates_date_range"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_availability_templates_status"),
        Index("ix_availability_templates_search", "location_id", "weekday", "valid_from", "valid_until", "status"),
        Index("ix_availability_templates_practitioner", "practitioner_id", "status"),
    )

    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    healthcare_service_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=True)
    weekday: Mapped[int] = mapped_column(Integer, nullable=False)
    local_start: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    local_end: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_until: Mapped[date] = mapped_column(Date, nullable=False)


class AvailabilityException(VersionedMaster):
    __tablename__ = "availability_exceptions"
    __table_args__ = (
        UniqueConstraint(
            "practitioner_id",
            "location_id",
            "healthcare_service_id",
            "local_date",
            "local_start",
            "kind",
            name="uq_availability_exceptions_scope",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("kind IN ('ADD','REMOVE')", name="ck_availability_exceptions_kind"),
        CheckConstraint("local_start < local_end", name="ck_availability_exceptions_local_range"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_availability_exceptions_status"),
        Index("ix_availability_exceptions_search", "location_id", "local_date", "status"),
        Index("ix_availability_exceptions_practitioner", "practitioner_id", "local_date"),
    )

    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    healthcare_service_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=True)
    local_date: Mapped[date] = mapped_column(Date, nullable=False)
    local_start: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    local_end: Mapped[time] = mapped_column(Time(timezone=False), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class ClosureDay(VersionedMaster):
    __tablename__ = "closure_days"
    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "location_id",
            "room_id",
            "closed_date",
            name="uq_closure_days_scope_date",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint("location_id IS NOT NULL OR room_id IS NULL", name="ck_closure_days_room_requires_location"),
        CheckConstraint("status IN ('ACTIVE','REVOKED')", name="ck_closure_days_status"),
        Index("ix_closure_days_search", "organization_id", "closed_date", "status"),
    )

    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True)
    closed_date: Mapped[date] = mapped_column(Date, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)


class ScheduleBlock(VersionedMaster):
    __tablename__ = "schedule_blocks"
    __table_args__ = (
        CheckConstraint("practitioner_id IS NOT NULL OR room_id IS NOT NULL", name="ck_schedule_blocks_resource"),
        CheckConstraint("starts_at < ends_at", name="ck_schedule_blocks_interval"),
        CheckConstraint("status IN ('ACTIVE','CANCELLED')", name="ck_schedule_blocks_status"),
        Index("ix_schedule_blocks_practitioner_time", "practitioner_id", "starts_at", "ends_at"),
        Index("ix_schedule_blocks_room_time", "room_id", "starts_at", "ends_at"),
    )

    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    practitioner_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=True)
    room_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
