"""Identity value policies and cryptographic primitives."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from importlib.resources import files

from email_validator import EmailNotValidError, validate_email
from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher


MIN_PASSWORD_CODEPOINTS = 15
MAX_PASSWORD_CODEPOINTS = 128


def _common_passwords() -> frozenset[str]:
    content = files("app.v2.identity").joinpath("common_passwords.txt").read_text(encoding="utf-8")
    return frozenset(
        line.casefold()
        for line in content.splitlines()
        if line.strip() and not line.startswith("#")
    )


COMMON_PASSWORDS = _common_passwords()


class PasswordPolicyError(ValueError):
    pass


class EmailPolicyError(ValueError):
    pass


@dataclass(frozen=True, slots=True)
class NormalizedEmail:
    email: str
    lookup_key: str


def normalize_email(value: str) -> NormalizedEmail:
    stripped = value.strip()
    try:
        canonical = validate_email(stripped, check_deliverability=False).normalized
    except EmailNotValidError as exc:
        raise EmailPolicyError("Invalid email address") from exc
    return NormalizedEmail(email=canonical, lookup_key=canonical.casefold())


def validate_password(password: str) -> str:
    length = len(password)
    if length < MIN_PASSWORD_CODEPOINTS or length > MAX_PASSWORD_CODEPOINTS:
        raise PasswordPolicyError(
            f"Password must contain {MIN_PASSWORD_CODEPOINTS} to "
            f"{MAX_PASSWORD_CODEPOINTS} Unicode code points"
        )
    # Passwords are deliberately neither normalized nor stripped: their exact
    # Unicode code points are the credential.  The deny-list is case-insensitive
    # only, which is deterministic without silently changing the supplied value.
    if password.casefold() in COMMON_PASSWORDS:
        raise PasswordPolicyError("Password is present in the common-password blocklist")
    return password


class PasswordService:
    """Explicit Salus Argon2id profile; no environment-dependent autotuning."""

    def __init__(self) -> None:
        self._password_hash = PasswordHash(
            (
                Argon2Hasher(
                    memory_cost=19456,
                    time_cost=2,
                    parallelism=1,
                    salt_len=16,
                    hash_len=32,
                ),
            )
        )
        self._dummy_hash = self.hash("Salus dummy password value")

    def hash(self, password: str) -> str:
        return self._password_hash.hash(validate_password(password))

    def verify(self, password: str, encoded_hash: str) -> bool:
        try:
            return self._password_hash.verify(password, encoded_hash)
        except Exception:
            return False

    def verify_and_update(self, password: str, encoded_hash: str) -> tuple[bool, str | None]:
        try:
            return self._password_hash.verify_and_update(password, encoded_hash)
        except Exception:
            return False, None

    def dummy_verify(self, password: str) -> None:
        self.verify(password, self._dummy_hash)


def issue_secret() -> tuple[str, bytes]:
    raw = secrets.token_urlsafe(32)
    return raw, digest_secret(raw)


def digest_secret(raw: str) -> bytes:
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _framed_hmac_sha256(
    *, key: bytes, domain: str, fields: tuple[str, ...]
) -> bytes:
    """Return a domain-separated HMAC over unambiguously framed UTF-8 fields."""

    framed = bytearray(domain.encode("ascii"))
    for field in fields:
        encoded = field.encode("utf-8")
        framed.extend(len(encoded).to_bytes(4, "big"))
        framed.extend(encoded)
    return hmac.new(key, bytes(framed), hashlib.sha256).digest()


def hash_client_address(
    address: str | None, window: str, *, key: bytes
) -> bytes | None:
    if not address:
        return None
    return _framed_hmac_sha256(
        key=key,
        domain="salus:audit-ip:v1",
        fields=(window, address),
    )


def hash_auth_throttle(
    identifier: str, client_host: str | None, *, key: bytes
) -> bytes:
    return _framed_hmac_sha256(
        key=key,
        domain="salus:auth-throttle:v1",
        fields=(identifier, client_host or ""),
    )
