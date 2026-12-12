"""Phase 9 Encounter and CareRelationship persistence."""

from __future__ import annotations

from datetime import datetime

from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Identity, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Numeric, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import Base, EntityBase


class CareRelationship(EntityBase):
    __tablename__ = "care_relationships"
    __table_args__ = (
        CheckConstraint("scope IN ('PRE_VISIT','ACTIVE_CARE','FOLLOW_UP','LONGITUDINAL')", name="ck_care_relationships_scope"),
        CheckConstraint("status IN ('ACTIVE','REVOKED','EXPIRED')", name="ck_care_relationships_status"),
        CheckConstraint("valid_until IS NULL OR valid_from <= valid_until", name="ck_care_relationships_range"),
        CheckConstraint("(scope_level IN ('ORGANIZATION','UNRESOLVED') AND location_id IS NULL) OR (scope_level='LOCATION' AND location_id IS NOT NULL)", name="ck_care_relationships_site_scope"),
        ForeignKeyConstraint(["organization_id", "location_id"], ["locations.organization_id", "locations.id"], name="fk_care_relationships_org_location", ondelete="RESTRICT"),
        Index("ix_care_relationships_org_location", "organization_id", "location_id", "status"),
        Index("ix_care_relationships_patient_practitioner", "patient_id", "practitioner_id", "status", "valid_until"),
        Index("ix_care_relationships_appointment", "appointment_id", "status"),
        Index("ix_care_relationships_encounter", "encounter_id", "status"),
        Index(
            "uq_care_relationships_live_appointment_scope",
            "appointment_id", "practitioner_id", "scope",
            unique=True,
            postgresql_where=text("appointment_id IS NOT NULL AND status = 'ACTIVE'"),
        ),
    )

    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    scope_level: Mapped[str] = mapped_column(String(24), nullable=False, default="UNRESOLVED", server_default=text("'UNRESOLVED'"))
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    appointment_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=True)
    encounter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT", use_alter=True), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default=text("'ACTIVE'"))
    valid_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_by: Mapped[int] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    revoked_by: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Encounter(EntityBase):
    __tablename__ = "encounters"
    __table_args__ = (
        # ADR-044: one live (non-CANCELLED) encounter per appointment; a rectified check-in keeps its CANCELLED row.
        Index("uq_encounters_appointment_live", "appointment_id", unique=True, postgresql_where=text("status <> 'CANCELLED'")),
        Index("ix_encounters_appointment", "appointment_id", "status"),
        CheckConstraint("status IN ('PLANNED','IN_PROGRESS','COMPLETED','ENTERED_IN_ERROR','CANCELLED')", name="ck_encounters_status"),
        CheckConstraint(
            "(status <> 'CANCELLED' AND cancelled_at IS NULL AND cancellation_reason_code IS NULL) OR "
            "(status = 'CANCELLED' AND cancelled_at IS NOT NULL AND cancellation_reason_code IS NOT NULL AND started_at IS NULL)",
            name="ck_encounters_cancellation",
        ),
        Index("ix_encounters_patient_time", "patient_id", "created_at"),
        Index("ix_encounters_practitioner_status", "responsible_practitioner_id", "status", "created_at"),
        Index("ix_encounters_org_location_status", "organization_id", "location_id", "status"),
    )

    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    appointment_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("appointments.id", ondelete="RESTRICT"), nullable=False)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    responsible_practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PLANNED", server_default=text("'PLANNED'"))
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    entered_in_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EncounterParticipant(EntityBase):
    __tablename__ = "encounter_participants"
    __table_args__ = (
        UniqueConstraint("encounter_id", "staff_member_id", "role_code", "started_at", name="uq_encounter_participants_assignment"),
        CheckConstraint("status IN ('ACTIVE','ENDED')", name="ck_encounter_participants_status"),
        CheckConstraint("role_code IN ('RESPONSIBLE_DOCTOR','NURSE')", name="ck_encounter_participants_role"),
        CheckConstraint("ended_at IS NULL OR started_at <= ended_at", name="ck_encounter_participants_range"),
        Index("ix_encounter_participants_staff_active", "staff_member_id", "status", "encounter_id"),
        Index("uq_encounter_participants_active_staff", "encounter_id", "staff_member_id", unique=True, postgresql_where=text("status = 'ACTIVE'")),
    )

    encounter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False)
    staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    role_code: Mapped[str] = mapped_column(String(32), nullable=False)
    task_scope: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="ACTIVE", server_default=text("'ACTIVE'"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))


class Observation(EntityBase):
    __tablename__ = "observations"
    __table_args__ = (
        CheckConstraint("status IN ('PRELIMINARY','FINAL','CORRECTED','ENTERED_IN_ERROR')", name="ck_observations_status"),
        CheckConstraint("value_type IN ('QUANTITY','TEXT','BOOLEAN')", name="ck_observations_value_type"),
        CheckConstraint(
            "(value_type='QUANTITY' AND value_numeric IS NOT NULL AND value_text IS NULL AND value_boolean IS NULL) OR "
            "(value_type='TEXT' AND value_numeric IS NULL AND value_text IS NOT NULL AND value_boolean IS NULL) OR "
            "(value_type='BOOLEAN' AND value_numeric IS NULL AND value_text IS NULL AND value_boolean IS NOT NULL)",
            name="ck_observations_typed_value",
        ),
        CheckConstraint("status <> 'CORRECTED' OR replaces_observation_id IS NOT NULL", name="ck_observations_correction_source"),
        UniqueConstraint("replaces_observation_id", name="uq_observations_replacement"),
        Index("ix_observations_patient_effective", "patient_id", "effective_at"),
        Index("ix_observations_encounter_status", "encounter_id", "status"),
    )

    encounter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    author_staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    clinical_code_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    value_numeric: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    value_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    value_boolean: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    unit_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_low: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    reference_high: Mapped[Decimal | None] = mapped_column(Numeric(18, 6), nullable=True)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    replaces_observation_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("observations.id", ondelete="RESTRICT"), nullable=True)
    correction_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Allergy(EntityBase):
    __tablename__ = "allergies"
    __table_args__ = (
        CheckConstraint("assertion IN ('UNKNOWN','KNOWN_ABSENT','PRESENT')", name="ck_allergies_assertion"),
        CheckConstraint("clinical_status IN ('ACTIVE','RESOLVED','ENTERED_IN_ERROR','SUPERSEDED')", name="ck_allergies_status"),  # C05.2 ADR-048
        CheckConstraint("assertion <> 'PRESENT' OR clinical_code_id IS NOT NULL", name="ck_allergies_present_code"),
        Index("ix_allergies_patient_status", "patient_id", "clinical_status"),
        Index("uq_allergies_active_coded_item", "patient_id", "clinical_code_id", unique=True, postgresql_where=text("assertion = 'PRESENT' AND clinical_status = 'ACTIVE' AND clinical_code_id IS NOT NULL AND verification_status <> 'REFUTED'")),
    )
    encounter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    recorder_staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    clinical_code_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=True)
    assertion: Mapped[str] = mapped_column(String(24), nullable=False)
    # C05.2 ADR-048: verification state (provenance stays recorder/encounter/recorded_at) and correction chain.
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False, default="UNCONFIRMED", server_default=text("'UNCONFIRMED'"))
    replaces_allergy_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    clinical_status: Mapped[str] = mapped_column(String(24), nullable=False, default="ACTIVE", server_default=text("'ACTIVE'"))
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))


class MedicationStatement(EntityBase):
    __tablename__ = "medication_statements"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','COMPLETED','ENTERED_IN_ERROR','SUPERSEDED')", name="ck_medication_statements_status"),  # C05.2 ADR-048
        CheckConstraint("ended_at IS NULL OR started_at IS NULL OR started_at <= ended_at", name="ck_medication_statements_range"),
        Index("ix_medication_statements_patient_status", "patient_id", "status"),
    )
    encounter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    recorder_staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    clinical_code_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    dosage_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # C05.2 ADR-048: verification state (provenance stays recorder/encounter/recorded_at) and correction chain.
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False, default="UNCONFIRMED", server_default=text("'UNCONFIRMED'"))
    replaces_medication_statement_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))


class Problem(EntityBase):
    __tablename__ = "problems"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','RESOLVED','ENTERED_IN_ERROR','SUPERSEDED')", name="ck_problems_status"),  # C05.2 ADR-048
        CheckConstraint("resolved_at IS NULL OR onset_at IS NULL OR onset_at <= resolved_at", name="ck_problems_range"),
        Index("ix_problems_patient_status", "patient_id", "status"),
    )
    encounter_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=True)
    patient_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("patients_v2.id", ondelete="RESTRICT"), nullable=False)
    recorder_staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    clinical_code_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    onset_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # C05.2 ADR-048: verification state (provenance stays recorder/encounter/recorded_at) and correction chain.
    verification_status: Mapped[str] = mapped_column(String(24), nullable=False, default="UNCONFIRMED", server_default=text("'UNCONFIRMED'"))
    replaces_problem_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))


class AssertionAssessment(EntityBase):
    """C05.2 ADR-048: append-only record of a verify/correct/invalidate/resolve operation on an assertion (no free text)."""
    __tablename__ = "assertion_assessments"
    assertion_kind: Mapped[str] = mapped_column(String(24), nullable=False)
    allergy_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("allergies.id", ondelete="RESTRICT"), nullable=True)
    problem_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("problems.id", ondelete="RESTRICT"), nullable=True)
    medication_statement_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("medication_statements.id", ondelete="RESTRICT"), nullable=True)
    acting_encounter_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("encounters.id", ondelete="RESTRICT"), nullable=False)
    actor_staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False)
    operation: Mapped[str] = mapped_column(String(24), nullable=False)
    method_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    from_status: Mapped[str] = mapped_column(String(24), nullable=False)
    to_status: Mapped[str] = mapped_column(String(24), nullable=False)
    from_verification: Mapped[str] = mapped_column(String(24), nullable=False)
    to_verification: Mapped[str] = mapped_column(String(24), nullable=False)
    target_version: Mapped[int] = mapped_column(BigInteger, nullable=False)
    replacement_allergy_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("allergies.id", ondelete="RESTRICT"), nullable=True)
    replacement_problem_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("problems.id", ondelete="RESTRICT"), nullable=True)
    replacement_medication_statement_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("medication_statements.id", ondelete="RESTRICT"), nullable=True)
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ObservationDefinition(EntityBase):
    """C05.2 ADR-048 §6 / D-15: per-organization controlled definition of an observation code (QA/demo content only)."""
    __tablename__ = "observation_definitions"
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    clinical_code_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("clinical_codes.id", ondelete="RESTRICT"), nullable=False)
    value_type: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ObservationDefinitionUnit(Base):
    """C05.2 ADR-048 §6: allowed unit codes of an observation definition."""
    __tablename__ = "observation_definition_units"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    definition_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("observation_definitions.id", ondelete="RESTRICT"), nullable=False)
    unit_code: Mapped[str] = mapped_column(String(32), nullable=False)


class ReportType(EntityBase):
    """C05.2 ADR-048 §6 / D-15: per-organization controlled report type (QA/demo content only)."""
    __tablename__ = "report_types"
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))
