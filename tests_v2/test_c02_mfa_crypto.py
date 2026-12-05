"""C02 T1 — MFA key configuration and cryptographic helpers (ADR-042 D1/D2). Pure unit tests, no database."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.v2.identity.mfa_crypto import (
    RECOVERY_CODE_COUNT,
    decrypt_seed,
    encrypt_seed,
    generate_recovery_codes,
    hash_recovery_code,
    mfa_keys,
    normalize_recovery_code,
)
from app.v2.platform.config import Settings

SAFE_URL = "postgresql+psycopg://owner:test-secret@localhost:5433/salus_test_ci"
AUDIT = "11" * 32
THROTTLE = "22" * 32
MFA = "33" * 32


def settings(app_env: str = "test", **extra: str) -> Settings:
    values = {"APP_ENV": app_env, "DATABASE_URL": SAFE_URL, "AUDIT_IP_HMAC_KEY": AUDIT, "AUTH_THROTTLE_HMAC_KEY": THROTTLE}
    if app_env == "test":
        values["SALUS_TEST_DATABASE"] = "1"
    values.update(extra)
    return Settings(_env_file=None, **values)


def test_dedicated_mfa_key_is_used_when_configured() -> None:
    keys = mfa_keys(settings(MFA_ENCRYPTION_KEY=MFA))
    assert keys.dedicated is True
    assert keys.seed_key != bytes.fromhex(MFA)  # sub-keys are derived per purpose, never the raw secret
    assert len(keys.seed_key) == 32 and len(keys.recovery_key) == 32 and keys.seed_key != keys.recovery_key


def test_outside_production_like_a_purpose_bound_key_is_derived_from_the_throttle_key() -> None:
    keys = mfa_keys(settings())
    assert keys.dedicated is False
    assert len(keys.seed_key) == 32 and keys.seed_key not in (bytes.fromhex(THROTTLE), bytes.fromhex(AUDIT))
    assert mfa_keys(settings()).seed_key == keys.seed_key  # deterministic across restarts


def test_production_like_fails_closed_without_a_dedicated_mfa_key() -> None:
    with pytest.raises(ValidationError) as caught:
        settings("production_like", TRUSTED_ORIGINS="https://salus.example.invalid")
    assert "MFA_ENCRYPTION_KEY is required for production_like" in str(caught.value)


def test_mfa_key_must_differ_from_the_hmac_keys() -> None:
    with pytest.raises(ValidationError):
        settings(MFA_ENCRYPTION_KEY=THROTTLE)


def test_seed_encryption_round_trip_is_bound_to_its_owner() -> None:
    key = mfa_keys(settings(MFA_ENCRYPTION_KEY=MFA)).seed_key
    blob = encrypt_seed(key, "JBSWY3DPEHPK3PXP", owner=b"factor:42")
    assert decrypt_seed(key, blob, owner=b"factor:42") == "JBSWY3DPEHPK3PXP"
    assert encrypt_seed(key, "JBSWY3DPEHPK3PXP", owner=b"factor:42") != blob  # random nonce
    with pytest.raises(ValueError):
        decrypt_seed(key, blob, owner=b"factor:43")  # a ciphertext copied to another factor is useless
    with pytest.raises(ValueError):
        decrypt_seed(bytes(32), blob, owner=b"factor:42")


def test_recovery_codes_are_unique_readable_and_hashed_with_a_key() -> None:
    codes = generate_recovery_codes()
    assert len(codes) == RECOVERY_CODE_COUNT == 10 and len(set(codes)) == 10
    assert all(len(normalize_recovery_code(c)) == 10 for c in codes)
    key = mfa_keys(settings(MFA_ENCRYPTION_KEY=MFA)).recovery_key
    code = codes[0]
    assert hash_recovery_code(key, code) == hash_recovery_code(key, f"  {code.lower()} ")
    assert hash_recovery_code(key, code) != hash_recovery_code(bytes(32), code)
    assert normalize_recovery_code("ab-cd") != normalize_recovery_code("abcd-e")
