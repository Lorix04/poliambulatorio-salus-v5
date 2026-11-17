"""Phase 4 organization, patient and professional master-data models."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer,
    Numeric, String, Text, UniqueConstraint, text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.v2.platform.database import EntityBase


class VersionedMaster(EntityBase):
    __abstract__ = True
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="ACTIVE")
    version: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Organization(VersionedMaster):
    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_organizations_status"),
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)


class Location(VersionedMaster):
    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_locations_org_code"),
        UniqueConstraint("organization_id", "id", name="uq_locations_org_id"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_locations_status"),
        Index("ix_locations_org_status", "organization_id", "status"),
    )
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    address: Mapped[str | None] = mapped_column(String(320), nullable=True)


class Room(VersionedMaster):
    __tablename__ = "rooms"
    __table_args__ = (
        UniqueConstraint("location_id", "code", name="uq_rooms_location_code"),
        CheckConstraint("capacity > 0", name="ck_rooms_capacity_positive"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_rooms_status"),
        Index("ix_rooms_location_type_status", "location_id", "room_type", "status"),
    )
    location_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    room_type: Mapped[str] = mapped_column(String(64), nullable=False)
    capacity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)


class Specialty(VersionedMaster):
    __tablename__ = "specialties"
    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_specialties_status"),
        Index("ix_specialties_status", "status"),
    )
    code: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    normalized_name: Mapped[str] = mapped_column(String(160), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class HealthcareService(VersionedMaster):
    __tablename__ = "healthcare_services"
    __table_args__ = (
        UniqueConstraint("organization_id", "code", name="uq_services_org_code"),
        CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
        CheckConstraint("buffer_before_minutes >= 0 AND buffer_after_minutes >= 0", name="ck_services_buffers_nonnegative"),
        CheckConstraint("price_amount IS NULL OR price_amount >= 0", name="ck_services_price_nonnegative"),
        CheckConstraint("price_currency = 'EUR'", name="ck_services_currency_eur"),
        CheckConstraint("status IN ('DRAFT','ACTIVE','INACTIVE','ARCHIVED')", name="ck_services_status"),
        Index("ix_services_specialty_status", "specialty_id", "status"),
        Index("ix_services_room_type_status", "required_room_type", "status"),
    )
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    specialty_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("specialties.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False)
    buffer_before_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    buffer_after_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    required_room_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    price_amount: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    price_currency: Mapped[str] = mapped_column(String(3), nullable=False, default="EUR", server_default=text("'EUR'"))


class Patient(VersionedMaster):
    __tablename__ = "patients_v2"
    __table_args__ = (
        UniqueConstraint("organization_id", "normalized_fiscal_code", name="uq_patients_org_fiscal_code"),
        CheckConstraint("status IN ('ACTIVE','ARCHIVED','DECEASED')", name="ck_patients_status"),
        Index("ix_patients_org_status", "organization_id", "status"),
        Index("ix_patients_name_dob", "last_name", "first_name", "date_of_birth"),
    )
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    normalized_fiscal_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    date_of_birth: Mapped[date] = mapped_column(Date, nullable=False)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    phone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    address: Mapped[str | None] = mapped_column(String(320), nullable=True)


class StaffMember(VersionedMaster):
    __tablename__ = "staff_members"
    __table_args__ = (
        UniqueConstraint("organization_id", "employee_code", name="uq_staff_org_employee_code"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_staff_status"),
        Index("ix_staff_org_status", "organization_id", "status"),
    )
    organization_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False)
    user_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True, unique=True)
    employee_code: Mapped[str] = mapped_column(String(64), nullable=False)
    first_name: Mapped[str] = mapped_column(String(100), nullable=False)
    last_name: Mapped[str] = mapped_column(String(100), nullable=False)
    email: Mapped[str] = mapped_column(String(320), nullable=False)


class Practitioner(VersionedMaster):
    __tablename__ = "practitioners"
    __table_args__ = (
        UniqueConstraint("registration_scheme", "registration_number", name="uq_practitioners_registration"),
        CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_practitioners_status"),
        Index("ix_practitioners_status", "status"),
    )
    staff_member_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False, unique=True)
    registration_scheme: Mapped[str] = mapped_column(String(64), nullable=False)
    registration_number: Mapped[str] = mapped_column(String(128), nullable=False)


class PractitionerRole(VersionedMaster):
    __tablename__ = "practitioner_roles"
    __table_args__ = (
        UniqueConstraint("practitioner_id", "code", "specialty_id", "location_id", "valid_from", name="uq_practitioner_roles_scope", postgresql_nulls_not_distinct=True),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_from < valid_until", name="ck_practitioner_roles_range"),
        CheckConstraint("status IN ('ACTIVE','EXPIRED','REVOKED')", name="ck_practitioner_roles_status"),
    )
    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    specialty_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("specialties.id", ondelete="RESTRICT"), nullable=True)
    location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ProfessionalCredential(VersionedMaster):
    __tablename__ = "professional_credentials"
    __table_args__ = (
        UniqueConstraint("issuer", "credential_number", name="uq_credentials_issuer_number"),
        CheckConstraint("valid_from < valid_until", name="ck_credentials_range"),
        CheckConstraint("status IN ('PENDING','VALID','EXPIRED','REVOKED')", name="ck_credentials_status"),
        Index("ix_credentials_practitioner_until", "practitioner_id", "valid_until"),
    )
    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    issuer: Mapped[str] = mapped_column(String(160), nullable=False)
    credential_number: Mapped[str] = mapped_column(String(128), nullable=False)
    valid_from: Mapped[date] = mapped_column(Date, nullable=False)
    valid_until: Mapped[date] = mapped_column(Date, nullable=False)
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PractitionerService(VersionedMaster):
    __tablename__ = "practitioner_services"
    __table_args__ = (
        UniqueConstraint("practitioner_id", "healthcare_service_id", "location_id", name="uq_practitioner_services_scope", postgresql_nulls_not_distinct=True),
        CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_from < valid_until", name="ck_practitioner_services_range"),
        CheckConstraint("status IN ('ACTIVE','EXPIRED','REVOKED')", name="ck_practitioner_services_status"),
        Index("ix_practitioner_services_service_status", "healthcare_service_id", "status"),
    )
    practitioner_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False)
    healthcare_service_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=False)
    location_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True)
    valid_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    valid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ClinicalCode(VersionedMaster):
    __tablename__ = "clinical_codes"
    __table_args__ = (
        UniqueConstraint("system", "code", "version_label", name="uq_clinical_codes_version"),
        CheckConstraint("status IN ('ACTIVE','RETIRED')", name="ck_clinical_codes_status"),
        Index("ix_clinical_codes_category_status", "category", "status"),
    )
    organization_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    system: Mapped[str] = mapped_column(String(160), nullable=False)
    code: Mapped[str] = mapped_column(String(128), nullable=False)
    version_label: Mapped[str] = mapped_column(String(64), nullable=False)
    display: Mapped[str] = mapped_column(String(320), nullable=False)
