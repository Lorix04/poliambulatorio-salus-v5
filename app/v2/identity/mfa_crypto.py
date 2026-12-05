"""MFA key derivation and cryptographic helpers (C02, ADR-042 D1/D2).

Only maintained primitives from the `cryptography` package are used: HKDF-SHA256 for purpose-bound sub-keys, AES-256-GCM
for TOTP seeds at rest (bound to their owner through the associated data) and HMAC-SHA256 for recovery codes, which
are high-entropy random values and need no password hashing. No protocol is invented here; TOTP and WebAuthn verification
are delegated to pyotp and py_webauthn.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_LENGTH = 10
# 31 unambiguous symbols (no 0/O, 1/I/L): 10 symbols ~ 49.5 bits per code.
_RECOVERY_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_SEED_FORMAT = b"\x01"
_SEED_AAD = b"salus-totp-seed-v1|"


@dataclass(frozen=True)
class MfaKeys:
    seed_key: bytes
    recovery_key: bytes
    dedicated: bool


def _hkdf(master: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"salus-v5-mfa", info=info).derive(master)


def mfa_keys(settings) -> MfaKeys:
    """Sub-keys for seeds and recovery codes. Without MFA_ENCRYPTION_KEY (allowed outside production_like only, enforced
    by Settings) the master is derived from AUTH_THROTTLE_HMAC_KEY with a distinct HKDF label (domain separation)."""
    dedicated = settings.mfa_encryption_key_bytes()
    master = dedicated if dedicated is not None else _hkdf(settings.auth_throttle_hmac_key_bytes(), b"salus-mfa-fallback-v1")
    return MfaKeys(
        seed_key=_hkdf(master, b"salus-mfa-seed-v1"),
        recovery_key=_hkdf(master, b"salus-mfa-recovery-v1"),
        dedicated=dedicated is not None,
    )


def encrypt_seed(key: bytes, seed: str, *, owner: bytes) -> bytes:
    nonce = os.urandom(12)
    return _SEED_FORMAT + nonce + AESGCM(key).encrypt(nonce, seed.encode("ascii"), _SEED_AAD + owner)


def decrypt_seed(key: bytes, blob: bytes, *, owner: bytes) -> str:
    if not blob or blob[:1] != _SEED_FORMAT or len(blob) < 1 + 12 + 16:
        raise ValueError("TOTP seed has an unknown format")
    try:
        plain = AESGCM(key).decrypt(blob[1:13], blob[13:], _SEED_AAD + owner)
    except InvalidTag as exc:
        raise ValueError("TOTP seed cannot be decrypted") from exc
    return plain.decode("ascii")


def normalize_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch not in " -\t\r\n")


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    codes: set[str] = set()
    while len(codes) < count:
        raw = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH))
        codes.add(f"{raw[:5]}-{raw[5:]}")
    return sorted(codes)


def hash_recovery_code(key: bytes, code: str) -> bytes:
    return hmac.new(key, normalize_recovery_code(code).encode("ascii", "ignore"), hashlib.sha256).digest()
