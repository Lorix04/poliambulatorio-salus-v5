"""Minimal, non-clinical provenance for controlled legacy imports."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


class MigrationBatch(EntityBase):
    __tablename__ = "migration_batches"
    __table_args__ = (
        UniqueConstraint(
            "source_sha256", "mapping_sha256", "reference_time",
            name="uq_migration_batches_input",
        ),
        CheckConstraint("status IN ('SUCCEEDED')", name="ck_migration_batches_status"),
        Index("ix_migration_batches_created", "created_at"),
    )

    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    source_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    mapping_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    reference_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reconciliation_json: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class LegacyProvenance(EntityBase):
    __tablename__ = "legacy_provenance"
    __table_args__ = (
        UniqueConstraint(
            "migration_batch_id", "legacy_entity", "legacy_id",
            name="uq_legacy_provenance_source",
        ),
        CheckConstraint(
            "outcome IN ('MAPPED','SKIPPED','REJECTED','NEEDS_REMEDIATION')",
            name="ck_legacy_provenance_outcome",
        ),
        CheckConstraint(
            "(outcome='MAPPED' AND target_entity IS NOT NULL AND target_public_id IS NOT NULL) "
            "OR (outcome<>'MAPPED')",
            name="ck_legacy_provenance_mapped_target",
        ),
        Index("ix_legacy_provenance_target", "target_entity", "target_public_id"),
    )

    migration_batch_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("migration_batches.id", ondelete="RESTRICT"), nullable=False
    )
    legacy_entity: Mapped[str] = mapped_column(String(32), nullable=False)
    legacy_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    target_entity: Mapped[str | None] = mapped_column(String(64))
    target_public_id: Mapped[UUID | None] = mapped_column(nullable=True)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False)
    reason_code: Mapped[str | None] = mapped_column(String(64))
