"""Phase 8 historical Patient-to-User portal bindings."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


class PatientAccountLink(EntityBase):
    __tablename__ = "patient_account_links"
    __table_args__ = (
        CheckConstraint("status IN ('PENDING','ACTIVE','REVOKED')", name="ck_patient_account_links_status"),
        CheckConstraint("status <> 'ACTIVE' OR user_id IS NOT NULL", name="ck_patient_account_links_active_user"),
        CheckConstraint("status <> 'ACTIVE' OR activated_at IS NOT NULL", name="ck_patient_account_links_active_time"),
        CheckConstraint("status <> 'REVOKED' OR revoked_at IS NOT NULL", name="ck_patient_account_links_revoked_time"),
        Index(
            "uq_patient_account_links_live_patient",
            "patient_id",
            unique=True,
            postgresql_where=text("status IN ('PENDING','ACTIVE')"),
        ),
        Index(
            "uq_patient_account_links_active_user",
            "user_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE' AND user_id IS NOT NULL"),
        ),
        Index("ix_patient_account_links_patient_status", "patient_id", "status"),
        Index("ix_patient_account_links_user_status", "user_id", "status"),
        Index("ix_patient_account_links_created_at", "created_at"),
    )

    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", server_default=text("'PENDING'"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
