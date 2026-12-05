"""Shared helpers for the C02 MFA tests (raw login without fixture completion, mutable clock, factor seeding)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.mfa_crypto import encrypt_seed, mfa_keys
from app.v2.identity.models import AuditEvent, MfaFactor, User
from tests_v2.identity_support import NOW, PASSWORD
from tests_v2.test_identity_api import ORIGIN


class StepClock:
    """Mutable UTC clock for tests that need time to advance (TOTP steps, expiries)."""

    def __init__(self, instant: datetime = NOW) -> None:
        self.instant = instant

    def now(self) -> datetime:
        return self.instant

    def advance(self, **delta) -> None:
        self.instant = self.instant + timedelta(**delta)


def context_for(email: str) -> str:
    lowered = email.lower()
    if "sysadmin" in lowered:
        return "ADMINISTRATION"
    return "PATIENT" if ("patient" in lowered or "mario" in lowered) else "STAFF"


def raw_login(client: TestClient, email: str, password: str = PASSWORD):
    return client.post("/api/v2/auth/login", headers=ORIGIN,
                       json={"email": email, "password": password, "account_context": context_for(email)})


def mutation_headers(csrf: str) -> dict[str, str]:
    return {**ORIGIN, "X-CSRF-Token": csrf}


def seed_active_totp(identity_database, settings, email: str, secret: str | None = None) -> str:
    """Create an ACTIVE TOTP factor exactly as enrolment would store it (encrypted seed bound to the factor)."""
    secret = secret or pyotp.random_base32()
    with identity_database.begin() as db:
        user_id = db.scalar(select(User.id).where(User.email == email))
        factor = MfaFactor(user_id=user_id, kind="TOTP", status="ACTIVE", created_at=NOW, activated_at=NOW,
                           totp_seed_ciphertext=b"\x01placeholder-replaced-below-000000000000")
        db.add(factor)
        db.flush()
        factor.totp_seed_ciphertext = encrypt_seed(mfa_keys(settings).seed_key, secret, owner=str(factor.public_id).encode())
    return secret


def code_at(secret: str, instant: datetime) -> str:
    return pyotp.TOTP(secret).at(instant)


def audit_count(identity_database, code: str) -> int:
    with identity_database() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))
