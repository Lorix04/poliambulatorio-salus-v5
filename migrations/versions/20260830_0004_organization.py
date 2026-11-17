"""Create Phase 4 organization and master-data schema.

Revision ID: 20260830_0004
Revises: 20260830_0003
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = "20260830_0004"
down_revision: str | None = "20260830_0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def entity_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True, nullable=False),
        sa.Column("public_id", sa.Uuid(), nullable=False),
        sa.UniqueConstraint("public_id"),
    ]


def versioned_columns(status_default: str = "ACTIVE") -> list[sa.Column]:
    return [
        sa.Column("status", sa.String(32), server_default=status_default, nullable=False),
        sa.Column("version", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    ]


def upgrade() -> None:
    op.create_table(
        "organizations", *entity_columns(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        *versioned_columns(),
        sa.UniqueConstraint("code"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_organizations_status"),
    )
    op.create_table(
        "specialties", *entity_columns(),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("normalized_name", sa.String(160), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        *versioned_columns(),
        sa.UniqueConstraint("code"), sa.UniqueConstraint("normalized_name"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_specialties_status"),
    )
    op.create_index("ix_specialties_status", "specialties", ["status"])
    op.create_table(
        "locations", *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("address", sa.String(320), nullable=True),
        *versioned_columns(),
        sa.UniqueConstraint("organization_id", "code", name="uq_locations_org_code"),
        sa.UniqueConstraint("organization_id", "id", name="uq_locations_org_id"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_locations_status"),
    )
    op.create_index("ix_locations_org_status", "locations", ["organization_id", "status"])
    op.create_table(
        "rooms", *entity_columns(),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("room_type", sa.String(64), nullable=False),
        sa.Column("capacity", sa.Integer(), nullable=False),
        *versioned_columns(),
        sa.UniqueConstraint("location_id", "code", name="uq_rooms_location_code"),
        sa.CheckConstraint("capacity > 0", name="ck_rooms_capacity_positive"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_rooms_status"),
    )
    op.create_index("ix_rooms_location_type_status", "rooms", ["location_id", "room_type", "status"])
    op.create_table(
        "healthcare_services", *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("specialty_id", sa.BigInteger(), sa.ForeignKey("specialties.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False), sa.Column("name", sa.String(160), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("buffer_before_minutes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("buffer_after_minutes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("required_room_type", sa.String(64), nullable=True),
        sa.Column("price_amount", sa.Numeric(10, 2), nullable=True),
        sa.Column("price_currency", sa.String(3), server_default="EUR", nullable=False),
        *versioned_columns("DRAFT"),
        sa.UniqueConstraint("organization_id", "code", name="uq_services_org_code"),
        sa.CheckConstraint("duration_minutes > 0", name="ck_services_duration_positive"),
        sa.CheckConstraint("buffer_before_minutes >= 0 AND buffer_after_minutes >= 0", name="ck_services_buffers_nonnegative"),
        sa.CheckConstraint("price_amount IS NULL OR price_amount >= 0", name="ck_services_price_nonnegative"),
        sa.CheckConstraint("price_currency = 'EUR'", name="ck_services_currency_eur"),
        sa.CheckConstraint("status IN ('DRAFT','ACTIVE','INACTIVE','ARCHIVED')", name="ck_services_status"),
    )
    op.create_index("ix_services_specialty_status", "healthcare_services", ["specialty_id", "status"])
    op.create_index("ix_services_room_type_status", "healthcare_services", ["required_room_type", "status"])
    op.create_table(
        "patients_v2", *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("normalized_fiscal_code", sa.String(32), nullable=True),
        sa.Column("first_name", sa.String(100), nullable=False), sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("date_of_birth", sa.Date(), nullable=False), sa.Column("email", sa.String(320), nullable=True),
        sa.Column("phone", sa.String(64), nullable=True), sa.Column("address", sa.String(320), nullable=True),
        *versioned_columns(),
        sa.UniqueConstraint("organization_id", "normalized_fiscal_code", name="uq_patients_org_fiscal_code"),
        sa.CheckConstraint("status IN ('ACTIVE','ARCHIVED','DECEASED')", name="ck_patients_status"),
    )
    op.create_index("ix_patients_org_status", "patients_v2", ["organization_id", "status"])
    op.create_index("ix_patients_name_dob", "patients_v2", ["last_name", "first_name", "date_of_birth"])
    op.create_table(
        "staff_members", *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("user_id", sa.BigInteger(), sa.ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("employee_code", sa.String(64), nullable=False),
        sa.Column("first_name", sa.String(100), nullable=False), sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(320), nullable=False), *versioned_columns(),
        sa.UniqueConstraint("user_id"),
        sa.UniqueConstraint("organization_id", "employee_code", name="uq_staff_org_employee_code"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_staff_status"),
    )
    op.create_index("ix_staff_org_status", "staff_members", ["organization_id", "status"])
    op.create_table(
        "practitioners", *entity_columns(),
        sa.Column("staff_member_id", sa.BigInteger(), sa.ForeignKey("staff_members.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("registration_scheme", sa.String(64), nullable=False),
        sa.Column("registration_number", sa.String(128), nullable=False), *versioned_columns(),
        sa.UniqueConstraint("staff_member_id"),
        sa.UniqueConstraint("registration_scheme", "registration_number", name="uq_practitioners_registration"),
        sa.CheckConstraint("status IN ('ACTIVE','INACTIVE','ARCHIVED')", name="ck_practitioners_status"),
    )
    op.create_index("ix_practitioners_status", "practitioners", ["status"])
    op.create_table(
        "practitioner_roles", *entity_columns(),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("code", sa.String(64), nullable=False),
        sa.Column("specialty_id", sa.BigInteger(), sa.ForeignKey("specialties.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True), sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        *versioned_columns(),
        sa.UniqueConstraint("practitioner_id", "code", "specialty_id", "location_id", "valid_from", name="uq_practitioner_roles_scope", postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_from < valid_until", name="ck_practitioner_roles_range"),
        sa.CheckConstraint("status IN ('ACTIVE','EXPIRED','REVOKED')", name="ck_practitioner_roles_status"),
    )
    op.create_table(
        "professional_credentials", *entity_columns(),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("issuer", sa.String(160), nullable=False), sa.Column("credential_number", sa.String(128), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False), sa.Column("valid_until", sa.Date(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True), *versioned_columns("PENDING"),
        sa.UniqueConstraint("issuer", "credential_number", name="uq_credentials_issuer_number"),
        sa.CheckConstraint("valid_from < valid_until", name="ck_credentials_range"),
        sa.CheckConstraint("status IN ('PENDING','VALID','EXPIRED','REVOKED')", name="ck_credentials_status"),
    )
    op.create_index("ix_credentials_practitioner_until", "professional_credentials", ["practitioner_id", "valid_until"])
    op.create_table(
        "practitioner_services", *entity_columns(),
        sa.Column("practitioner_id", sa.BigInteger(), sa.ForeignKey("practitioners.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("healthcare_service_id", sa.BigInteger(), sa.ForeignKey("healthcare_services.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("location_id", sa.BigInteger(), sa.ForeignKey("locations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True), sa.Column("valid_until", sa.DateTime(timezone=True), nullable=True),
        *versioned_columns(),
        sa.UniqueConstraint("practitioner_id", "healthcare_service_id", "location_id", name="uq_practitioner_services_scope", postgresql_nulls_not_distinct=True),
        sa.CheckConstraint("valid_until IS NULL OR valid_from IS NULL OR valid_from < valid_until", name="ck_practitioner_services_range"),
        sa.CheckConstraint("status IN ('ACTIVE','EXPIRED','REVOKED')", name="ck_practitioner_services_status"),
    )
    op.create_index("ix_practitioner_services_service_status", "practitioner_services", ["healthcare_service_id", "status"])
    op.create_table(
        "clinical_codes", *entity_columns(),
        sa.Column("organization_id", sa.BigInteger(), sa.ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("category", sa.String(64), nullable=False), sa.Column("system", sa.String(160), nullable=False),
        sa.Column("code", sa.String(128), nullable=False), sa.Column("version_label", sa.String(64), nullable=False),
        sa.Column("display", sa.String(320), nullable=False), *versioned_columns(),
        sa.UniqueConstraint("system", "code", "version_label", name="uq_clinical_codes_version"),
        sa.CheckConstraint("status IN ('ACTIVE','RETIRED')", name="ck_clinical_codes_status"),
    )
    op.create_index("ix_clinical_codes_category_status", "clinical_codes", ["category", "status"])
    op.add_column("user_roles", sa.Column("organization_id", sa.BigInteger(), nullable=True))
    op.add_column("user_roles", sa.Column("location_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key("fk_user_roles_organization", "user_roles", "organizations", ["organization_id"], ["id"], ondelete="RESTRICT")
    op.create_foreign_key("fk_user_roles_location_scope", "user_roles", "locations", ["organization_id", "location_id"], ["organization_id", "id"], ondelete="RESTRICT")
    op.create_check_constraint("ck_user_roles_location_requires_org", "user_roles", "location_id IS NULL OR organization_id IS NOT NULL")
    op.create_index("ix_user_roles_scope", "user_roles", ["organization_id", "location_id", "active"])


def downgrade() -> None:
    op.drop_index("ix_user_roles_scope", table_name="user_roles")
    op.drop_constraint("ck_user_roles_location_requires_org", "user_roles", type_="check")
    op.drop_constraint("fk_user_roles_location_scope", "user_roles", type_="foreignkey")
    op.drop_constraint("fk_user_roles_organization", "user_roles", type_="foreignkey")
    op.drop_column("user_roles", "location_id")
    op.drop_column("user_roles", "organization_id")
    for table in (
        "clinical_codes", "practitioner_services", "professional_credentials",
        "practitioner_roles", "practitioners", "staff_members", "patients_v2",
        "healthcare_services", "rooms", "locations", "specialties", "organizations",
    ):
        op.drop_table(table)
