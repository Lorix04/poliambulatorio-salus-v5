"""Append-only consent evidence and immutable published privacy notices."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


class PrivacyNoticeVersion(EntityBase):
    __tablename__ = "privacy_notice_versions"
    __table_args__ = (
        UniqueConstraint("organization_id", "version_code", name="uq_privacy_notice_org_version"),
        CheckConstraint(
            "(version_code='V1-LEGACY' AND created_by IS NULL) OR "
            "(version_code<>'V1-LEGACY' AND created_by IS NOT NULL)",
            name="ck_privacy_notice_creator",
        ),
        CheckConstraint("status IN ('DRAFT','PUBLISHED','RETIRED')", name="ck_privacy_notice_status"),
        Index("ix_privacy_notice_org_status", "organization_id", "status", "published_at"),
        Index(
            "uq_privacy_notice_one_published",
            "organization_id",
            unique=True,
            postgresql_where=text("status = 'PUBLISHED'"),
        ),
    )

    organization_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    version_code: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="DRAFT")
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    created_by: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ConsentRecord(EntityBase):
    __tablename__ = "consent_records"
    __table_args__ = (
        CheckConstraint("status IN ('GRANTED','WITHDRAWN','CORRECTED')", name="ck_consent_status"),
        CheckConstraint("decision IN ('GRANTED','WITHDRAWN')", name="ck_consent_decision"),
        CheckConstraint(
            "(status='CORRECTED' AND supersedes_id IS NOT NULL AND reason_code IS NOT NULL) "
            "OR (status<>'CORRECTED' AND supersedes_id IS NULL)",
            name="ck_consent_correction",
        ),
        UniqueConstraint("supersedes_id", name="uq_consent_single_correction"),
        Index("ix_consent_patient_purpose_time", "patient_id", "purpose_code", "recorded_at", "id"),
        Index("ix_consent_notice", "privacy_notice_version_id"),
    )

    patient_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False
    )
    privacy_notice_version_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("privacy_notice_versions.id", ondelete="RESTRICT"), nullable=False
    )
    actor_user_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("users.id", ondelete="RESTRICT")
    )
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    decision: Mapped[str] = mapped_column(String(16), nullable=False)
    purpose_code: Mapped[str] = mapped_column(String(64), nullable=False)
    collection_channel: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    supersedes_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("consent_records.id", ondelete="RESTRICT")
    )
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
