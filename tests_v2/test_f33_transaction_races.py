"""Independent RC2 races on PostgreSQL, using separate transactions."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError

from app.v2.identity.models import Permission, Role, RolePermission, Session, User, UserRole
from app.v2.organization.models import Location, Organization
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_authorization import ORIGIN, app, login


@pytest.mark.parametrize('expiry', ['assignment', 'idle', 'absolute'])
@pytest.mark.parametrize('lock_table', ['session', 'assignment'])
def test_expiry_after_waiting_for_authorization_locks(
    identity_database, runtime_settings, monkeypatch, expiry, lock_table,
):
    actor_id = create_user(identity_database, email='admin@example.com', roles=('SYSADMIN',))
    target_id = create_user(identity_database, email='target@example.com')

    class Clock:
        instant = NOW
        def now(self):
            return self.instant

    clock = Clock()
    application = app(runtime_settings)
    application.state.identity_service.clock = clock
    application.state.authorization_service.clock = clock
    application.state.clock = clock
    with identity_database() as db:
        target = db.get(User, target_id).public_id
    waiting = Event()

    @event.listens_for(application.state.engine, 'before_cursor_execute')
    def observe(conn, cursor, statement, parameters, context, many):
        if 'FOR SHARE OF s, ur' in statement:
            waiting.set()

    original = application.state.authorization_service.require
    blocker = identity_database()

    def require(*args, **kwargs):
        principal = original(*args, **kwargs)
        if expiry == 'assignment':
            with identity_database.begin() as db:
                db.scalar(select(UserRole).where(UserRole.user_id == actor_id)).valid_until = NOW + timedelta(seconds=1)
        model = Session if lock_table == 'session' else UserRole
        blocker.execute(select(model).where(model.user_id == actor_id).with_for_update())
        return principal

    with TestClient(application) as client:
        context = login(client, 'admin@example.com').json()['data']
        etag = client.get(f'/api/v2/admin/users/{target}').headers['etag']
        waiting.clear()
        monkeypatch.setattr(application.state.authorization_service, 'require', require)
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                client.patch, f'/api/v2/admin/users/{target}/status',
                headers={**ORIGIN, 'X-CSRF-Token': context['csrf_token'], 'If-Match': etag},
                json={'status': 'SUSPENDED', 'reason_code': 'RACE_GATE'},
            )
            try:
                assert waiting.wait(10)
                clock.instant = NOW + {
                    'assignment': timedelta(seconds=1),
                    'idle': timedelta(minutes=30),
                    'absolute': timedelta(hours=8),
                }[expiry]
            finally:
                blocker.rollback()
                blocker.close()
            response = future.result(timeout=15)
    assert response.status_code == 401
    with identity_database() as db:
        assert db.get(User, target_id).status == 'ACTIVE'


@pytest.mark.parametrize('change', ['suspend', 'revoke', 'reassign', 'close', 'organization', 'location', 'permission', 'mapping', 'role'])
def test_authoritative_writer_wins_before_command_lock(
    identity_database, runtime_settings, monkeypatch, change,
):
    actor_id = create_user(identity_database, email='admin@example.com', roles=('SYSADMIN',))
    target_id = create_user(identity_database, email='target@example.com')
    application = app(runtime_settings)
    with identity_database() as db:
        target = db.get(User, target_id).public_id
    waiting = Event()
    armed = Event()

    @event.listens_for(application.state.engine, 'before_cursor_execute')
    def observe(conn, cursor, statement, parameters, context, many):
        if armed.is_set() and 'SELECT status FROM users' in statement:
            waiting.set()

    writer = identity_database()
    original = application.state.authorization_service.require
    original_mapping = None
    def require(*args, **kwargs):
        nonlocal original_mapping
        principal = original(*args, **kwargs)
        actor = writer.get(User, actor_id, with_for_update=True)
        assignment = writer.scalar(select(UserRole).where(UserRole.user_id == actor_id))
        permission = writer.scalar(select(Permission).where(Permission.code == 'identity.user.manage'))
        if change == 'suspend': actor.status = 'SUSPENDED'
        elif change == 'revoke': writer.scalar(select(Session).where(Session.user_id == actor_id)).revoked_at = NOW
        elif change == 'reassign': assignment.role_id = writer.scalar(select(Role.id).where(Role.code == 'AUDITOR'))
        elif change == 'close': assignment.is_current = False
        elif change in {'organization', 'location'}:
            organization = Organization(code='RACE', name='Race fixture', status='ACTIVE', created_at=NOW, updated_at=NOW)
            writer.add(organization)
            writer.flush()
            assignment.organization_id = organization.id
            if change == 'location':
                location = Location(organization_id=organization.id, code='RACE', name='Race fixture', status='ACTIVE', created_at=NOW, updated_at=NOW)
                writer.add(location)
                writer.flush()
                assignment.location_id = location.id
        elif change == 'permission': permission.active = False
        elif change == 'role': writer.get(Role, assignment.role_id).active = False
        elif change == 'mapping':
            row = writer.scalar(select(RolePermission).where(RolePermission.role_id == assignment.role_id, RolePermission.permission_id == permission.id))
            original_mapping = {column.name: getattr(row, column.name) for column in RolePermission.__table__.columns}
            writer.delete(row)
        writer.flush()
        armed.set()
        return principal

    try:
        with TestClient(application) as client:
            context = login(client, 'admin@example.com').json()['data']
            etag = client.get(f'/api/v2/admin/users/{target}').headers['etag']
            monkeypatch.setattr(application.state.authorization_service, 'require', require)
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(client.patch, f'/api/v2/admin/users/{target}/status',
                    headers={**ORIGIN, 'X-CSRF-Token': context['csrf_token'], 'If-Match': etag},
                    json={'status': 'SUSPENDED', 'reason_code': 'RACE_GATE'})
                try:
                    assert waiting.wait(10)
                    writer.commit()
                finally:
                    writer.rollback()
                    writer.close()
                response = future.result(timeout=15)
        assert response.status_code == 401
        with identity_database() as db:
            assert db.get(User, target_id).status == 'ACTIVE'
    finally:
        with identity_database.begin() as db:
            db.scalar(select(Permission).where(Permission.code == 'identity.user.manage')).active = True
            db.scalar(select(Role).where(Role.code == 'SYSADMIN')).active = True
            if original_mapping:
                db.add(RolePermission(**original_mapping))


def test_command_locks_block_all_authorization_writers_and_allow_shared_commands(
    identity_database, runtime_settings, monkeypatch,
):
    actor_id = create_user(identity_database, email='admin@example.com', roles=('SYSADMIN',))
    target_id = create_user(identity_database, email='target@example.com')
    application = app(runtime_settings)
    with identity_database() as db:
        target = db.get(User, target_id).public_id
        role_id = db.scalar(select(Role.id).where(Role.code == 'SYSADMIN'))
        permission_id = db.scalar(select(Permission.id).where(Permission.code == 'identity.user.manage'))
    checked = []
    armed = Event()
    original = application.state.authorization_service.require
    def require(*args, **kwargs):
        result = original(*args, **kwargs)
        armed.set()
        return result

    @event.listens_for(application.state.engine, 'after_cursor_execute')
    def verify_locks(conn, cursor, statement, parameters, context, many):
        if not armed.is_set() or 'FOR SHARE OF s, ur' not in statement:
            return
        armed.clear()
        # The protected HTTP command now owns its locks. A separate transaction
        # must time out on every conflicting row; shared reads must still work.
        for table, predicate, values in [
            ('users', 'id=:actor', {'actor': actor_id}),
            ('sessions', 'user_id=:actor', {'actor': actor_id}),
            ('user_roles', 'user_id=:actor', {'actor': actor_id}),
            ('roles', 'id=:role', {'role': role_id}),
            ('permissions', 'id=:permission', {'permission': permission_id}),
            ('role_permissions', 'role_id=:role AND permission_id=:permission', {'role': role_id, 'permission': permission_id}),
        ]:
            with identity_database() as db:
                db.execute(text("SET LOCAL lock_timeout='150ms'"))
                db.execute(text(f'SELECT 1 FROM {table} WHERE {predicate} FOR SHARE'), values).all()
                with pytest.raises(DBAPIError) as raised:
                    db.execute(text(f'SELECT 1 FROM {table} WHERE {predicate} FOR UPDATE'), values).all()
                assert raised.value.orig.sqlstate == '55P03'
                checked.append(table)
                db.rollback()

    with TestClient(application) as client:
        context = login(client, 'admin@example.com').json()['data']
        etag = client.get(f'/api/v2/admin/users/{target}').headers['etag']
        monkeypatch.setattr(application.state.authorization_service, 'require', require)
        response = client.patch(f'/api/v2/admin/users/{target}/status',
            headers={**ORIGIN, 'X-CSRF-Token': context['csrf_token'], 'If-Match': etag},
            json={'status': 'SUSPENDED', 'reason_code': 'RACE_GATE'})
    assert response.status_code == 200
    assert len(checked) == 6
