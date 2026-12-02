from datetime import datetime
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column
from app.v2.platform.database import EntityBase


class Document(EntityBase):
    __tablename__ = "documents"
    __table_args__ = (
        CheckConstraint("kind IN ('CLINICAL','ADMINISTRATIVE')", name="ck_documents_kind"),
        CheckConstraint("status IN ('PENDING_UPLOAD','AVAILABLE','QUARANTINED','ARCHIVED')", name="ck_documents_status"),
        CheckConstraint("byte_size > 0 AND byte_size <= 10485760", name="ck_documents_size"),
        CheckConstraint("length(sha256)=64", name="ck_documents_hash"),
        Index("ix_documents_kind_status", "kind", "status"),
        Index("ix_documents_hash", "sha256"),
    )
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id"), nullable=False)
    uploader_user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    category: Mapped[str | None] = mapped_column(String(64))
    display_filename: Mapped[str] = mapped_column(String(128), nullable=False)
    declared_mime: Mapped[str] = mapped_column(String(64), nullable=False)
    detected_mime: Mapped[str] = mapped_column(String(64), nullable=False)
    extension: Mapped[str] = mapped_column(String(8), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING_UPLOAD", server_default=text("'PENDING_UPLOAD'"))
    legal_hold: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class DocumentLink(EntityBase):
    __tablename__ = "document_links"
    __table_args__ = (
        CheckConstraint("num_nonnulls(patient_id,encounter_id,report_version_id)=1", name="ck_document_links_one_target"),
        CheckConstraint("status IN ('ACTIVE','REVOKED')", name="ck_document_links_status"),
        UniqueConstraint("document_id", "patient_id", name="uq_document_links_patient"),
        UniqueConstraint("document_id", "encounter_id", name="uq_document_links_encounter"),
        UniqueConstraint("document_id", "report_version_id", name="uq_document_links_report"),
        # Lotto 4 / L2-BL-04 (migration 20261129_0019): one ACTIVE link per document.
        Index("uq_document_links_one_active", "document_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
    )
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), nullable=False)
    patient_id: Mapped[int | None] = mapped_column(ForeignKey("patients_v2.id"))
    encounter_id: Mapped[int | None] = mapped_column(ForeignKey("encounters.id"))
    report_version_id: Mapped[int | None] = mapped_column(ForeignKey("report_versions.id"))
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default=text("'ACTIVE'"))
