"""C02 T2 — MFA schema (migration 20261202_0022): factors, recovery codes, challenges, session MFA state (ADR-042 D1/D4)."""

from __future__ import annotations

import importlib.util
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.v2.identity.models import MfaChallenge, MfaFactor, MfaRecoveryCode, Session as IdentitySession, User, UserRole
from tests_v2.identity_support import NOW, create_user


def _user(identity_database, email="mfa.schema@example.com", roles=("DOCTOR",)) -> int:
    return create_user(identity_database, email=email, roles=roles)


def test_migration_head_follows_0022(identity_database) -> None:
    # C03 added 0023 (appointment administrative closure) on top of the MFA revision.
    with identity_database() as db:
        assert db.scalar(text("SELECT version_num FROM alembic_version")) == "20261212_0027"  # C05.2-final: head moved by 0027 (operation tokens); C05.2: 0026 (assertion lifecycle, catalogs)


def test_factor_kind_payload_constraints(identity_database) -> None:
    user_id = _user(identity_database)
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaFactor(user_id=user_id, kind="TOTP", status="ACTIVE", created_at=NOW))  # TOTP without a seed
        db.flush()
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaFactor(user_id=user_id, kind="WEBAUTHN", status="ACTIVE", created_at=NOW))  # passkey without key material
        db.flush()
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaFactor(user_id=user_id, kind="SMS", status="ACTIVE", created_at=NOW, totp_seed_ciphertext=b"x"))
        db.flush()


def test_one_pending_totp_enrolment_and_unique_credential_ids(identity_database) -> None:
    user_id = _user(identity_database)
    with identity_database.begin() as db:
        db.add(MfaFactor(user_id=user_id, kind="TOTP", status="PENDING", created_at=NOW, totp_seed_ciphertext=b"a"))
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaFactor(user_id=user_id, kind="TOTP", status="PENDING", created_at=NOW, totp_seed_ciphertext=b"b"))
        db.flush()
    with identity_database.begin() as db:
        db.add(MfaFactor(user_id=user_id, kind="WEBAUTHN", status="ACTIVE", created_at=NOW, credential_id=b"cred-1",
                         credential_public_key=b"pk", sign_count=0))
    other = _user(identity_database, email="mfa.schema.2@example.com")
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaFactor(user_id=other, kind="WEBAUTHN", status="ACTIVE", created_at=NOW, credential_id=b"cred-1",
                         credential_public_key=b"pk2", sign_count=0))
        db.flush()


def test_recovery_codes_are_unique_per_user(identity_database) -> None:
    user_id = _user(identity_database)
    with identity_database.begin() as db:
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=b"h" * 32, created_at=NOW))
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaRecoveryCode(user_id=user_id, code_hash=b"h" * 32, created_at=NOW))
        db.flush()


def test_session_mfa_state_defaults_to_challenge_and_is_constrained(identity_database) -> None:
    user_id = _user(identity_database)
    with identity_database.begin() as db:
        link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        session = IdentitySession(user_id=user_id, active_user_role_id=link.id, token_hash=b"t" * 32, csrf_token="c",
                                  created_at=NOW, last_seen_at=NOW, idle_expires_at=NOW + timedelta(minutes=30),
                                  absolute_expires_at=NOW + timedelta(hours=8))
        db.add(session)
        db.flush()
        db.refresh(session)
        assert session.mfa_state == "CHALLENGE"  # fail-closed server default
        db.execute(text("UPDATE sessions SET mfa_state='SATISFIED' WHERE id=:i"), {"i": session.id})
    with identity_database() as db, pytest.raises(IntegrityError):
        db.execute(text("UPDATE sessions SET mfa_state='SKIPPED'"))
        db.flush()


def test_challenge_requires_an_expiry_after_creation(identity_database) -> None:
    with identity_database() as db, pytest.raises(IntegrityError):
        db.add(MfaChallenge(purpose="WEBAUTHN_AUTHENTICATION", challenge=b"x" * 32, created_at=NOW, expires_at=NOW))
        db.flush()


def test_migration_revokes_every_live_session(identity_database) -> None:
    path = Path(__file__).resolve().parents[1] / "migrations/versions/20261202_0022_mfa.py"
    spec = importlib.util.spec_from_file_location("c02_migration_0022", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    user_id = _user(identity_database)
    with identity_database() as db:
        link = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        db.add(IdentitySession(user_id=user_id, active_user_role_id=link.id, token_hash=b"u" * 32, csrf_token="c",
                               created_at=NOW, last_seen_at=NOW, idle_expires_at=NOW + timedelta(minutes=30),
                               absolute_expires_at=NOW + timedelta(hours=8), mfa_state="SATISFIED"))
        db.flush()
        module.revoke_live_sessions(db.connection())
        assert db.scalar(text("SELECT count(*) FROM sessions WHERE revoked_at IS NULL")) == 0
        db.rollback()
