"""Report aggregate and version-local clinical provenance."""

from datetime import datetime
from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from app.v2.platform.database import EntityBase


class Report(EntityBase):
    __tablename__ = "reports"
    __table_args__ = (
        CheckConstraint("status IN ('DRAFT','FINAL','AMENDED','ENTERED_IN_ERROR')", name="ck_reports_status"),
        UniqueConstraint("encounter_id", "report_type", "sequence", name="uq_reports_episode_type_sequence"),
        ForeignKeyConstraint(["current_version_id", "id"], ["report_versions.id", "report_versions.report_id"], name="fk_reports_current_version", use_alter=True),
        Index("ix_reports_patient_created", "patient_id", "created_at"),
        Index("ix_reports_encounter_status", "encounter_id", "status"),
    )
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    encounter_id: Mapped[int] = mapped_column(ForeignKey("encounters.id"), nullable=False)
    patient_id: Mapped[int] = mapped_column(ForeignKey("patients_v2.id"), nullable=False)
    author_practitioner_id: Mapped[int] = mapped_column(ForeignKey("practitioners.id"), nullable=False)
    report_type: Mapped[str] = mapped_column(String(64), nullable=False)
    sequence: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="DRAFT")
    current_version_id: Mapped[int | None] = mapped_column(BigInteger)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    error_reason_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ReportVersion(EntityBase):
    __tablename__ = "report_versions"
    __table_args__ = (
        UniqueConstraint("report_id", "version_no", name="uq_report_versions_number"),
        UniqueConstraint("id", "report_id", name="uq_report_versions_owner"),
        ForeignKeyConstraint(["based_on_id", "report_id"], ["report_versions.id", "report_versions.report_id"], name="fk_report_versions_source"),
        CheckConstraint("status IN ('DRAFT','FINAL','AMENDED')", name="ck_report_versions_status"),
        CheckConstraint("version_no > 0", name="ck_report_versions_number"),
        CheckConstraint("(status='DRAFT' AND finalized_at IS NULL) OR (status IN ('FINAL','AMENDED') AND finalized_at IS NOT NULL AND length(trim(body)) > 0)", name="ck_report_versions_finalized"),
        CheckConstraint("status <> 'AMENDED' OR (based_on_id IS NOT NULL AND reason_code IS NOT NULL)", name="ck_report_versions_amendment"),
        CheckConstraint(
            "(activity='MIGRATE' AND agent_user_id IS NULL) OR "
            "(activity<>'MIGRATE' AND agent_user_id IS NOT NULL)",
            name="ck_report_versions_migration_agent",
        ),
    )
    report_id: Mapped[int] = mapped_column(ForeignKey("reports.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author_practitioner_id: Mapped[int] = mapped_column(ForeignKey("practitioners.id"), nullable=False)
    agent_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    agent_role: Mapped[str] = mapped_column(String(64), nullable=False)
    activity: Mapped[str] = mapped_column(String(32), nullable=False)
    based_on_id: Mapped[int | None] = mapped_column(BigInteger)
    reason_code: Mapped[str | None] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
