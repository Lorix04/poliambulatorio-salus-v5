"""Identity migration, constraints and runtime grant tests."""

import pytest
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.v2.identity.models import Permission, Role, Session, User, UserRole
from app.v2.platform.database import create_v2_engine
from tests_v2.identity_support import NOW, PASSWORD, create_user


IDENTITY_TABLES = {
    "users", "roles", "permissions", "role_permissions", "user_roles",
    "sessions", "invitations", "password_reset_tokens", "auth_throttles",
    "audit_events",
}
CORE_ROLES = {
    "PATIENT", "RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER",
    "AUDITOR", "SYSADMIN",
}


def test_identity_schema_and_reference_data_are_exact(owner_settings) -> None:
    engine = create_v2_engine(owner_settings)
    try:
        inspector = inspect(engine)
        assert IDENTITY_TABLES <= set(inspector.get_table_names())
        with engine.connect() as connection:
            assert set(connection.scalars(text("SELECT code FROM roles"))) == CORE_ROLES
            assert connection.scalar(text("SELECT count(*) FROM permissions")) == 37
            assert connection.scalar(text("SELECT count(*) FROM role_permissions")) > 0
            assert connection.scalar(text("SELECT count(*) FROM users")) == 0
    finally:
        engine.dispose()


def test_user_password_state_check_is_enforced(identity_database) -> None:
    with identity_database() as db:
        db.add(User(
            email="invalid@example.com", normalized_email="invalid@example.com",
            password_hash=None, status="ACTIVE", created_at=NOW, updated_at=NOW,
        ))
        with pytest.raises(IntegrityError):
            db.commit()


def test_session_composite_fk_rejects_role_owned_by_other_user(identity_database) -> None:
    first = create_user(identity_database, email="one@example.com")
    second = create_user(identity_database, email="two@example.com", roles=("DOCTOR",))
    with identity_database() as db:
        other_link = db.scalar(select(UserRole).where(UserRole.user_id == second))
        db.add(Session(
            user_id=first,
            active_user_role_id=other_link.id,
            token_hash=b"x" * 32,
            csrf_token="csrf",
            created_at=NOW,
            last_seen_at=NOW,
            idle_expires_at=NOW,
            absolute_expires_at=NOW,
        ))
        with pytest.raises(IntegrityError):
            db.commit()


def test_user_role_preserves_repeat_history_and_allows_only_one_current(
    identity_database,
) -> None:
    user_id = create_user(identity_database)
    with identity_database.begin() as db:
        current = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        db.add(
            UserRole(
                user_id=user_id,
                role_id=current.role_id,
                active=False,
                is_current=False,
                valid_from=NOW - timedelta(seconds=1),
                valid_until=NOW,
            )
        )
    with identity_database() as db:
        assert len(list(db.scalars(select(UserRole).where(UserRole.user_id == user_id)))) == 2
        doctor = db.scalar(select(Role).where(Role.code == "DOCTOR"))
        db.add(UserRole(user_id=user_id, role_id=doctor.id, active=True, is_current=True))
        with pytest.raises(IntegrityError):
            db.commit()


def test_two_concurrent_current_assignments_have_one_database_winner(
    identity_database,
) -> None:
    user_id = create_user(identity_database, roles=())
    barrier = Barrier(2)

    def assign(role_code: str) -> str:
        try:
            with identity_database.begin() as db:
                role = db.scalar(select(Role).where(Role.code == role_code))
                db.add(UserRole(user_id=user_id, role_id=role.id, active=True, is_current=True))
                barrier.wait(timeout=5)
            return "committed"
        except IntegrityError:
            return "conflict"

    with ThreadPoolExecutor(max_workers=2) as executor:
        outcomes = list(executor.map(assign, ("DOCTOR", "NURSE")))
    assert sorted(outcomes) == ["committed", "conflict"]
    with identity_database() as db:
        assert len(list(db.scalars(select(UserRole).where(
            UserRole.user_id == user_id, UserRole.is_current.is_(True)
        )))) == 1


def test_runtime_audit_is_insert_only_and_not_readable(runtime_settings) -> None:
    engine = create_v2_engine(runtime_settings)
    try:
        with engine.connect() as connection:
            privileges = connection.execute(text(
                "SELECT "
                "has_table_privilege(current_user,'public.audit_events','SELECT'),"
                "has_table_privilege(current_user,'public.audit_events','INSERT'),"
                "has_table_privilege(current_user,'public.audit_events','UPDATE'),"
                "has_table_privilege(current_user,'public.audit_events','DELETE'),"
                "has_table_privilege(current_user,'public.audit_events','TRUNCATE')"
            )).one()
            assert privileges == (False, True, False, False, False)
            assert connection.scalar(text(
                "SELECT has_column_privilege(current_user,'public.audit_events','id','SELECT')"
            )) is True
            connection.rollback()
            for statement in (
                "SELECT * FROM audit_events",
                "UPDATE audit_events SET outcome=outcome",
                "DELETE FROM audit_events WHERE false",
                "TRUNCATE audit_events",
            ):
                transaction = connection.begin()
                try:
                    with pytest.raises(DBAPIError):
                        connection.exec_driver_sql(statement)
                finally:
                    transaction.rollback()
    finally:
        engine.dispose()
