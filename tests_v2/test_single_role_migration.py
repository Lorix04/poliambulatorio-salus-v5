"""F30 cutover evidence against synthetic RC1-like identity data."""

from datetime import timedelta
from uuid import uuid4

from alembic import command
from sqlalchemy import text
import pytest

from tests_v2.identity_support import NOW
from tests_v2.test_migrations import current_revision


def _insert_user(connection, email: str) -> int:
    return connection.scalar(
        text(
            "INSERT INTO users "
            "(public_id,email,normalized_email,password_hash,status,credential_version,version,created_at,updated_at) "
            "VALUES (:public_id,:email,:email,'legacy-hash','ACTIVE',1,1,:now,:now) RETURNING id"
        ),
        {"public_id": uuid4(), "email": email, "now": NOW},
    )


def _insert_assignment(connection, user_id: int, role_code: str, **values) -> int:
    role_id = connection.scalar(text("SELECT id FROM roles WHERE code=:code"), {"code": role_code})
    return connection.scalar(
        text(
            "INSERT INTO user_roles "
            "(public_id,user_id,role_id,active,valid_from,valid_until,organization_id,location_id) "
            "VALUES (:public_id,:user_id,:role_id,true,:valid_from,:valid_until,:organization_id,NULL) RETURNING id"
        ),
        {
            "public_id": uuid4(), "user_id": user_id, "role_id": role_id,
            "valid_from": values.get("valid_from"),
            "valid_until": values.get("valid_until"),
            "organization_id": values.get("organization_id"),
        },
    )


def _insert_organization(connection, code: str) -> int:
    return connection.scalar(
        text(
            "INSERT INTO organizations "
            "(public_id,code,name,status,version,created_at,updated_at) "
            "VALUES (:public_id,:code,:code,'ACTIVE',1,:now,:now) RETURNING id"
        ),
        {"public_id": uuid4(), "code": code, "now": NOW},
    )


@pytest.mark.parametrize(
    "role_codes",
    [(), ("PATIENT", "DOCTOR"), ("SYSADMIN", "AUDITOR")],
    ids=["no-assignment", "patient-plus-staff", "sysadmin-plus-staff"],
)
def test_f30_migration_fails_closed_for_ambiguous_rc1_accounts(
    owner_settings, alembic_config, identity_database, role_codes,
) -> None:
    command.downgrade(alembic_config, "20260914_0014")
    engine = identity_database.kw["bind"]
    with engine.begin() as connection:
        user_id = _insert_user(connection, f"ambiguous-{len(role_codes)}@example.com")
        organization_id = _insert_organization(connection, f"AMB{len(role_codes)}") if role_codes else None
        for role_code in role_codes:
            _insert_assignment(
                connection,
                user_id,
                role_code,
                organization_id=None if role_code == "SYSADMIN" else organization_id,
            )
    try:
        with pytest.raises(RuntimeError, match="F30_PREFLIGHT_BLOCKED"):
            command.upgrade(alembic_config, "head")
        assert current_revision(owner_settings) == "20260914_0014"
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM user_roles WHERE user_id=:id"), {"id": user_id})
            connection.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
            if organization_id is not None:
                connection.execute(text("DELETE FROM organizations WHERE id=:id"), {"id": organization_id})
        command.upgrade(alembic_config, "head")


def test_f30_migration_marks_only_unambiguous_assignment_and_revokes_session(
    owner_settings, alembic_config, identity_database,
) -> None:
    command.downgrade(alembic_config, "20260914_0014")
    engine = identity_database.kw["bind"]
    with engine.begin() as connection:
        user_id = _insert_user(connection, "expired-legacy@example.com")
        organization_id = _insert_organization(connection, "EXPIRED")
        assignment_id = _insert_assignment(
            connection,
            user_id,
            "PATIENT",
            organization_id=organization_id,
            valid_until=NOW - timedelta(seconds=1),
        )
        session_id = connection.scalar(
            text(
                "INSERT INTO sessions "
                "(public_id,user_id,active_user_role_id,token_hash,csrf_token,created_at,last_seen_at,idle_expires_at,absolute_expires_at,revoked_at) "
                "VALUES (:public_id,:user_id,:assignment_id,:token_hash,'csrf',:now,:now,:future,:future,NULL) RETURNING id"
            ),
            {
                "public_id": uuid4(), "user_id": user_id,
                "assignment_id": assignment_id, "token_hash": b"f30-cutover-token",
                "now": NOW, "future": NOW + timedelta(hours=1),
            },
        )
    command.upgrade(alembic_config, "head")
    assert current_revision(owner_settings) == "20261212_0027"  # C05.2-final: head moved by 0027 (operation tokens); C05.2: 0026 (assertion lifecycle, catalogs)
    with engine.connect() as connection:
        assert connection.scalar(
            text("SELECT is_current FROM user_roles WHERE id=:id"), {"id": assignment_id}
        ) is True
        assert connection.scalar(
            text("SELECT revoked_at IS NOT NULL FROM sessions WHERE id=:id"), {"id": session_id}
        ) is True
    with pytest.raises(RuntimeError, match="F30_FORWARD_FIX_ONLY"):
        command.downgrade(alembic_config, "20260914_0014")


def test_f30_migration_rejects_incompatible_patient_link(
    owner_settings, alembic_config, identity_database,
) -> None:
    command.downgrade(alembic_config, "20260914_0014")
    engine = identity_database.kw["bind"]
    with engine.begin() as connection:
        user_id = _insert_user(connection, "linked-staff@example.com")
        organization_id = _insert_organization(connection, "LINK")
        _insert_assignment(
            connection, user_id, "DOCTOR", organization_id=organization_id
        )
        patient_id = connection.scalar(
            text(
                "INSERT INTO patients_v2 "
                "(public_id,organization_id,first_name,last_name,date_of_birth,status,version,created_at,updated_at) "
                "VALUES (:public_id,:organization_id,'Paola','Link','1980-01-01','ACTIVE',1,:now,:now) RETURNING id"
            ),
            {"public_id": uuid4(), "organization_id": organization_id, "now": NOW},
        )
        link_id = connection.scalar(
            text(
                "INSERT INTO patient_account_links "
                "(public_id,patient_id,user_id,status,created_at,created_by,activated_at) "
                "VALUES (:public_id,:patient_id,:user_id,'ACTIVE',:now,:user_id,:now) RETURNING id"
            ),
            {"public_id": uuid4(), "patient_id": patient_id, "user_id": user_id, "now": NOW},
        )
    try:
        with pytest.raises(RuntimeError, match="F30_PREFLIGHT_BLOCKED"):
            command.upgrade(alembic_config, "head")
        assert current_revision(owner_settings) == "20260914_0014"
    finally:
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM patient_account_links WHERE id=:id"), {"id": link_id})
            connection.execute(text("DELETE FROM patients_v2 WHERE id=:id"), {"id": patient_id})
            connection.execute(text("DELETE FROM user_roles WHERE user_id=:id"), {"id": user_id})
            connection.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})
            connection.execute(text("DELETE FROM organizations WHERE id=:id"), {"id": organization_id})
        command.upgrade(alembic_config, "head")
