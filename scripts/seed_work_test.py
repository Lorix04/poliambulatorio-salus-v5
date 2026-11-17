"""Populate only an explicitly guarded isolated PostgreSQL test DB.

All identities and clinical content are synthetic. Secrets are read from a
mounted secret file generated locally on the user's computer, never stored in
this distribution. No production data or V1 artifacts are read.
"""
from __future__ import annotations

import argparse
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.v2.demo.generator import generate_demo_dataset
from app.v2.identity.models import Role, User, UserRole
from app.v2.identity.security import PasswordService, normalize_email
from app.v2.organization.models import Location, Organization, Room, StaffMember
from app.v2.platform.config import AppEnvironment, load_settings
from app.v2.platform.database import create_session_factory, create_v2_engine
from app.v2.platform.safety import require_safe_test_database

SEEDS = (2026102801, 2026102802)
ROLE_CODES = {"PATIENT", "RECEPTION", "DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR", "SYSADMIN"}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--password-file', type=Path, required=True)
    args = parser.parse_args()
    if os.environ.get('SALUS_WORK_TEST_INSTALL') != '1':
        raise RuntimeError('Work test marker absent; refusing to seed')
    settings = load_settings(env_file=None)
    require_safe_test_database(settings)
    if settings.app_env is not AppEnvironment.TEST or settings.sqlalchemy_url().database != 'salus_test_work':
        raise RuntimeError('Only APP_ENV=test and database salus_test_work are allowed')
    password = args.password_file.read_text(encoding='utf-8').strip()
    if len(password) < 32 or len(password) > 128:
        raise RuntimeError('Test password file has an invalid length')
    now = datetime.now(timezone.utc).replace(microsecond=0)
    engine = create_v2_engine(settings)
    factory = create_session_factory(engine)
    try:
        for seed in SEEDS:
            code = f'SALUS-DEMO-{seed:08x}'
            with factory() as db:
                exists = db.scalar(select(Organization.id).where(Organization.code == code)) is not None
            if not exists:
                result = generate_demo_dataset(settings, factory, seed=seed, reference_time=now,
                                               storage_root=settings.document_storage_root)
                print(f'Created synthetic organization {code}: {result.created}')

        pwd = PasswordService()
        hash_value = pwd.hash(password)
        with factory.begin() as db:
            roles = {r.code: r for r in db.scalars(select(Role).where(Role.code.in_(ROLE_CODES), Role.active.is_(True)))}
            if set(roles) != ROLE_CODES:
                raise RuntimeError('Required reference roles missing after migrations')
            for index, seed in enumerate(SEEDS, start=1):
                code = f'SALUS-DEMO-{seed:08x}'
                org = db.scalar(select(Organization).where(Organization.code == code))
                if org is None:
                    raise RuntimeError('Synthetic organization missing')
                site_a = db.scalar(select(Location).where(Location.organization_id == org.id))
                if site_a is None:
                    raise RuntimeError('Synthetic location missing')
                # A second physically distinct site per organization.
                site_b = db.scalar(select(Location).where(Location.organization_id == org.id, Location.code == 'WORK-B'))
                if site_b is None:
                    site_b = Location(organization_id=org.id, code='WORK-B', name=f'Sede B - Org {index}',
                                      address=f'Via Sintetica {index}B', status='ACTIVE',
                                      created_at=now, updated_at=now)
                    db.add(site_b)
                    db.flush()
                    db.add(Room(location_id=site_b.id, code='ROOM-B', name='Ambulatorio B',
                                room_type='GENERAL', capacity=1, status='ACTIVE',
                                created_at=now, updated_at=now))
                suffix = f'{seed:08x}'
                # Existing demo accounts are rotated away from the source's known demo password.
                for role_code in ('PATIENT', 'RECEPTION', 'DOCTOR', 'AUDITOR'):
                    email = f'{role_code.lower()}.{suffix}@demo.example.com'
                    user = db.scalar(select(User).where(User.normalized_email == email))
                    if user is None:
                        raise RuntimeError(f'Existing synthetic {role_code} account missing')
                    user.password_hash = hash_value
                    user.status = 'ACTIVE'
                    # Org1 Reception sees both sites; Org2 Reception is restricted to site A.
                    if role_code == 'RECEPTION' and index == 1:
                        assignment = db.scalar(select(UserRole).where(UserRole.user_id == user.id, UserRole.is_current.is_(True)))
                        if assignment is not None:
                            assignment.location_id = None
                for role_code in ('NURSE', 'HEALTH_MANAGER'):
                    email = f'{role_code.lower()}.{suffix}@demo.example.com'
                    user = db.scalar(select(User).where(User.normalized_email == email))
                    if user is None:
                        normalized = normalize_email(email)
                        user = User(email=normalized.email, normalized_email=normalized.lookup_key,
                                    password_hash=hash_value, status='ACTIVE', created_at=now, updated_at=now)
                        db.add(user)
                        db.flush()
                        db.add(UserRole(user_id=user.id, role_id=roles[role_code].id,
                                        active=True, is_current=True, organization_id=org.id,
                                        location_id=site_a.id))
                    staff = db.scalar(select(StaffMember).where(StaffMember.user_id == user.id))
                    if staff is None:
                        db.add(StaffMember(organization_id=org.id, user_id=user.id,
                                           employee_code=f'WORK-{role_code}-{index}',
                                           first_name=role_code.title(), last_name='Sintetico',
                                           email=email, status='ACTIVE', created_at=now, updated_at=now))
            admin_email = 'sysadmin.work@demo.example.com'
            admin = db.scalar(select(User).where(User.normalized_email == admin_email))
            if admin is None:
                normalized = normalize_email(admin_email)
                admin = User(email=normalized.email, normalized_email=normalized.lookup_key,
                             password_hash=hash_value, status='ACTIVE', created_at=now, updated_at=now)
                db.add(admin)
                db.flush()
                db.add(UserRole(user_id=admin.id, role_id=roles['SYSADMIN'].id,
                                active=True, is_current=True, organization_id=None, location_id=None))
            else:
                admin.password_hash = hash_value
                admin.status = 'ACTIVE'
        print('Synthetic account setup complete: seven roles, two organizations, four sites.')
        print('Account emails are role.<seedhex>@demo.example.com; SYSADMIN: sysadmin.work@demo.example.com')
        print('Password is stored ONLY in the private local test-password file.')
        return 0
    finally:
        engine.dispose()


if __name__ == '__main__':
    raise SystemExit(main())
