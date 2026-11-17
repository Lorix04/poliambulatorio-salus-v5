"""Create deterministic Phase 3 permission catalog and role mappings.

Revision ID: 20260830_0003
Revises: 20260827_0002
Classification: DOWNGRADE_SAFE.
"""

from typing import Sequence

from alembic import op


revision: str = "20260830_0003"
down_revision: str | None = "20260827_0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


PERMISSIONS = (
    ("identity.user.read", "Read identity account metadata"),
    ("identity.user.manage", "Manage identity account lifecycle"),
    ("identity.role.read", "Read role catalog"),
    ("identity.user_role.manage", "Manage user role assignments"),
    ("identity.session.manage", "Revoke user sessions"),
    ("organization.read", "Read organization master data"),
    ("organization.manage", "Manage organization master data"),
    ("catalog.read", "Read locations, practitioners and service catalog"),
    ("catalog.manage", "Manage clinical and service catalog"),
    ("staff.read", "Read staff master data"),
    ("staff.manage", "Manage staff and practitioner master data"),
    ("patient.read.demographics", "Read patient demographics in scope"),
    ("patient.create", "Create patient master records"),
    ("patient.update", "Update patient demographics in scope"),
    ("patient.portal.invite", "Invite a patient portal account"),
    ("appointment.search", "Search publishable appointment availability"),
    ("appointment.create", "Create appointments in scope"),
    ("appointment.manage", "Manage appointments in scope"),
    ("appointment.check_in", "Check in and mark no-show"),
    ("clinical.dossier.read", "Read a relationship-scoped clinical dossier"),
    ("observation.create", "Create encounter observations"),
    ("encounter.manage", "Manage assigned encounters"),
    ("report.manage", "Draft, finalize and amend reports"),
    ("document.read", "Read authorized document content"),
    ("care_relationship.manage", "Manage longitudinal care relationships"),
    ("audit.read", "Read authorized audit metadata"),
    ("audit.export", "Export authorized audit metadata"),
    ("notification.read", "Read own in-app notifications"),
)

ROLE_MAPPINGS = {
    "PATIENT": {"catalog.read", "appointment.search", "appointment.create", "notification.read"},
    "RECEPTION": {
        "catalog.read", "patient.read.demographics", "patient.create", "patient.update",
        "patient.portal.invite", "appointment.search", "appointment.create",
        "appointment.manage", "appointment.check_in", "notification.read",
    },
    "DOCTOR": {
        "catalog.read", "appointment.search", "clinical.dossier.read",
        "observation.create", "encounter.manage", "report.manage", "document.read",
        "notification.read",
    },
    "NURSE": {
        "catalog.read", "appointment.search", "clinical.dossier.read",
        "observation.create", "encounter.manage", "document.read", "notification.read",
    },
    "HEALTH_MANAGER": {
        "organization.read", "organization.manage", "catalog.read", "catalog.manage",
        "staff.read", "staff.manage", "appointment.manage", "care_relationship.manage",
        "notification.read",
    },
    "AUDITOR": {"identity.user.read", "identity.role.read", "organization.read", "catalog.read", "staff.read", "audit.read", "audit.export", "notification.read"},
    "SYSADMIN": {"identity.user.read", "identity.user.manage", "identity.role.read", "identity.user_role.manage", "identity.session.manage", "notification.read"},
}


def upgrade() -> None:
    connection = op.get_bind()
    for index, (code, display_name) in enumerate(PERMISSIONS, start=1):
        public_id = f"10000000-0000-4000-8000-{index:012d}"
        connection.exec_driver_sql(
            "INSERT INTO permissions(public_id,code,display_name,active) "
            "VALUES (%s::uuid,%s,%s,true) ON CONFLICT (code) DO UPDATE SET "
            "public_id=EXCLUDED.public_id,display_name=EXCLUDED.display_name,active=true",
            (public_id, code, display_name),
        )
    for role_code, permission_codes in ROLE_MAPPINGS.items():
        for permission_code in sorted(permission_codes):
            connection.exec_driver_sql(
                "INSERT INTO role_permissions(role_id,permission_id) "
                "SELECT r.id,p.id FROM roles r,permissions p WHERE r.code=%s AND p.code=%s "
                "ON CONFLICT DO NOTHING",
                (role_code, permission_code),
            )


def downgrade() -> None:
    connection = op.get_bind()
    codes = tuple(code for code, _ in PERMISSIONS)
    connection.exec_driver_sql(
        "DELETE FROM role_permissions WHERE permission_id IN "
        "(SELECT id FROM permissions WHERE code = ANY(%s))",
        (list(codes),),
    )
    connection.exec_driver_sql(
        "DELETE FROM permissions WHERE code = ANY(%s)", (list(codes),)
    )
