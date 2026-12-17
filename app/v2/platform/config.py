"""Typed, fail-fast runtime configuration for Salus V2."""

from __future__ import annotations

import os
import re
import secrets
import ipaddress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from dotenv import dotenv_values
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL, make_url

_IPV4_MAPPED = ipaddress.ip_network("::ffff:0:0/96")
_MIN_TRUSTED_PREFIX_V4 = 8
_MIN_TRUSTED_PREFIX_V6 = 32
_PROXY_HOSTNAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*")


class ConfigurationError(RuntimeError):
    """A safe startup error that never embeds configuration values."""


@dataclass(frozen=True)
class WebAuthnRelyingParty:
    """C02 / ADR-042 D1: WebAuthn relying party (RP ID) and the exact origins allowed to complete its ceremonies."""

    rp_id: str
    origins: frozenset[str]


def _is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


class AppEnvironment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    DEMO = "demo"
    PRODUCTION_LIKE = "production_like"


class RuntimeDatabaseSettings(BaseSettings):
    """Minimal database configuration shared by API, migrations and worker."""

    model_config = SettingsConfigDict(
        populate_by_name=True,
        extra="ignore",
        case_sensitive=True,
        hide_input_in_errors=True,
    )

    app_env: AppEnvironment = Field(validation_alias="APP_ENV")
    database_url: SecretStr = Field(validation_alias="DATABASE_URL")
    organization_timezone: Literal["Europe/Rome"] = Field(
        default="Europe/Rome", validation_alias="ORGANIZATION_TIMEZONE"
    )
    salus_test_database: str | None = Field(
        default=None, validation_alias="SALUS_TEST_DATABASE"
    )

    @field_validator("salus_test_database", mode="before")
    @classmethod
    def normalize_empty_test_database_acknowledgement(cls, value: object) -> object:
        """Compose emits an empty optional variable outside test; treat it as absent."""

        return None if value == "" else value

    @field_validator("database_url", mode="before")
    @classmethod
    def validate_database_url(cls, value: object) -> SecretStr:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        try:
            url = make_url(raw)
        except Exception as exc:  # SQLAlchemy accepts multiple URL-like inputs.
            raise ValueError("DATABASE_URL is not a valid SQLAlchemy URL") from exc
        if url.drivername != "postgresql+psycopg":
            raise ValueError("DATABASE_URL must use postgresql+psycopg")
        if not url.database:
            raise ValueError("DATABASE_URL must identify a database")
        return SecretStr(raw)

    def sqlalchemy_url(self) -> URL:
        return make_url(self.database_url.get_secret_value())

    def database_dsn(self) -> str:
        """Return the DSN only to infrastructure code; never log this value."""
        return self.database_url.get_secret_value()


class Settings(RuntimeDatabaseSettings):
    """Validated API settings. APP_ENV and DATABASE_URL have no defaults."""

    trusted_origins: str = Field(default="", validation_alias="TRUSTED_ORIGINS")
    trusted_proxies: str = Field(default="", validation_alias="TRUSTED_PROXIES")
    document_storage_root: Path | None = Field(default=None, validation_alias="DOCUMENT_STORAGE_ROOT")
    identity_delivery_path: Path | None = Field(
        default=None,
        validation_alias="IDENTITY_DELIVERY_PATH",
    )
    audit_ip_hmac_key: SecretStr = Field(validation_alias="AUDIT_IP_HMAC_KEY")
    auth_throttle_hmac_key: SecretStr = Field(
        validation_alias="AUTH_THROTTLE_HMAC_KEY"
    )
    # C02 / ADR-042: master key for TOTP seed encryption and recovery-code hashing. Required in production_like;
    # elsewhere a purpose-bound key is derived from AUTH_THROTTLE_HMAC_KEY (see app/v2/identity/mfa_crypto.py).
    mfa_encryption_key: SecretStr | None = Field(default=None, validation_alias="MFA_ENCRYPTION_KEY")
    # C02 / ADR-042 D1: optional explicit WebAuthn RP ID; when unset it is derived from TRUSTED_ORIGINS.
    webauthn_rp_id: str | None = Field(default=None, validation_alias="WEBAUTHN_RP_ID")

    # C08 OT-01 (ADR-049): optional limits on the operation tokens of one user. Unset = no limit: the thresholds are a product
    # decision (C08-Q1), never a default chosen by the code.
    operation_tokens_max_open: int | None = Field(default=None, ge=1, validation_alias="OPERATION_TOKENS_MAX_OPEN")
    operation_tokens_max_per_hour: int | None = Field(default=None, ge=1, validation_alias="OPERATION_TOKENS_MAX_PER_HOUR")

    @field_validator("operation_tokens_max_open", "operation_tokens_max_per_hour", mode="before")
    @classmethod
    def normalize_empty_limit(cls, value: object) -> object:
        """Compose emits an empty optional variable; treat it as absent."""

        return None if value == "" else value

    @field_validator("mfa_encryption_key", mode="before")
    @classmethod
    def validate_mfa_key(cls, value: object) -> SecretStr | None:
        if value is None or value == "":
            return None
        return cls.validate_hmac_key(value)

    @field_validator("audit_ip_hmac_key", "auth_throttle_hmac_key", mode="before")
    @classmethod
    def validate_hmac_key(cls, value: object) -> SecretStr:
        raw = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        try:
            decoded = bytes.fromhex(raw)
        except ValueError as exc:
            raise ValueError("HMAC key must be exactly 32 bytes encoded as 64 hex characters") from exc
        if len(decoded) != 32 or len(raw) != 64:
            raise ValueError("HMAC key must be exactly 32 bytes encoded as 64 hex characters")
        return SecretStr(raw.lower())

    @model_validator(mode="after")
    def validate_distinct_hmac_keys(self) -> "Settings":
        if secrets.compare_digest(
            self.audit_ip_hmac_key.get_secret_value(),
            self.auth_throttle_hmac_key.get_secret_value(),
        ):
            raise ValueError("Identity HMAC keys must be distinct")
        if self.mfa_encryption_key is not None and any(
            secrets.compare_digest(self.mfa_encryption_key.get_secret_value(), other.get_secret_value())
            for other in (self.audit_ip_hmac_key, self.auth_throttle_hmac_key)
        ):
            raise ValueError("MFA_ENCRYPTION_KEY must differ from the HMAC keys")
        if self.app_env is AppEnvironment.PRODUCTION_LIKE and self.mfa_encryption_key is None:
            raise ValueError("MFA_ENCRYPTION_KEY is required for production_like")
        return self

    def webauthn_relying_party(self) -> WebAuthnRelyingParty | None:
        """WebAuthn RP for the trusted origins, or None when no origin can host a credential (fail closed).

        Browsers refuse an IP address as RP ID, so only origins with a domain name qualify. Without WEBAUTHN_RP_ID the
        RP ID is the single domain-name host among TRUSTED_ORIGINS (none or several -> WebAuthn is not offered). An
        explicit WEBAUTHN_RP_ID must be a domain name matching at least one trusted origin (equal or parent domain).
        """
        by_host: dict[str, set[str]] = {}
        for origin in self.trusted_origin_set():
            host = (urlsplit(origin).hostname or "").lower()
            if host and not _is_ip_literal(host):
                by_host.setdefault(host, set()).add(origin)
        configured = (self.webauthn_rp_id or "").strip().lower()
        if configured:
            if _is_ip_literal(configured) or not _PROXY_HOSTNAME.fullmatch(configured):
                raise ConfigurationError("WEBAUTHN_RP_ID must be a domain name")
            origins = frozenset(
                origin for host, values in by_host.items()
                if host == configured or host.endswith("." + configured) for origin in values
            )
            if not origins:
                raise ConfigurationError("WEBAUTHN_RP_ID does not match any TRUSTED_ORIGINS host")
            return WebAuthnRelyingParty(configured, origins)
        if len(by_host) != 1:
            return None
        ((host, values),) = by_host.items()
        return WebAuthnRelyingParty(host, frozenset(values))

    def mfa_encryption_key_bytes(self) -> bytes | None:
        return None if self.mfa_encryption_key is None else bytes.fromhex(self.mfa_encryption_key.get_secret_value())

    def audit_ip_hmac_key_bytes(self) -> bytes:
        return bytes.fromhex(self.audit_ip_hmac_key.get_secret_value())

    def auth_throttle_hmac_key_bytes(self) -> bytes:
        return bytes.fromhex(self.auth_throttle_hmac_key.get_secret_value())

    def trusted_origin_set(self) -> frozenset[str]:
        """Return a normalized exact-origin allowlist; an empty list fails closed."""

        origins: set[str] = set()
        for candidate in self.trusted_origins.split(","):
            origin = candidate.strip().rstrip("/")
            if not origin:
                continue
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in {"http", "https"}
                or not parsed.netloc
                or parsed.path
                or parsed.query
                or parsed.fragment
                or "*" in origin
            ):
                raise ConfigurationError("TRUSTED_ORIGINS contains an invalid origin")
            origins.add(origin)
        return frozenset(origins)

    def _trusted_proxy_entries(
        self,
    ) -> tuple[tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...], tuple[str, ...]]:
        """Parse TRUSTED_PROXIES: explicit CIDRs and `dns:<hostname>` entries; anything else fails at startup."""
        networks = []
        hostnames = []
        for candidate in self.trusted_proxies.split(","):
            candidate = candidate.strip()
            if not candidate:
                continue
            if candidate.startswith("dns:"):
                hostname = candidate[4:]
                if not _PROXY_HOSTNAME.fullmatch(hostname):
                    raise ConfigurationError("TRUSTED_PROXIES contains an invalid proxy hostname")
                hostnames.append(hostname.lower())
                continue
            try:
                network = ipaddress.ip_network(candidate, strict=False)
            except ValueError as exc:
                raise ConfigurationError("TRUSTED_PROXIES contains an invalid network") from exc
            if network.prefixlen < (_MIN_TRUSTED_PREFIX_V4 if network.version == 4 else _MIN_TRUSTED_PREFIX_V6):
                # /0 and near catch-all splits (e.g. 0.0.0.0/1,128.0.0.0/1) would trust (almost) every client.
                raise ConfigurationError("TRUSTED_PROXIES must not trust every address")
            if network.version == 6 and network.subnet_of(_IPV4_MAPPED):
                # Client addresses are folded to IPv4 before matching, so such an entry could never match.
                raise ConfigurationError("TRUSTED_PROXIES must list IPv4 networks in IPv4 form")
            networks.append(network)
        return tuple(networks), tuple(dict.fromkeys(hostnames))

    def trusted_proxy_networks(self) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
        """Explicit CIDR allowlist; forwarded headers otherwise stay untrusted."""
        return self._trusted_proxy_entries()[0]

    def trusted_proxy_hostnames(self) -> tuple[str, ...]:
        """Proxies identified by service name (`dns:frontend`), resolved at runtime with a short TTL (ADR-039)."""
        return self._trusted_proxy_entries()[1]

def _safe_validation_summary(exc: ValidationError) -> str:
    fields: list[str] = []
    for error in exc.errors(include_input=False, include_url=False):
        location = ".".join(str(part) for part in error["loc"])
        fields.append(f"{location or 'configuration'} ({error['type']})")
    return ", ".join(fields)


def _load_settings_type(settings_type, env_file: str | Path | None):
    """Load process environment first and a local dotenv only when permitted."""

    selected_env_file: str | Path | None = env_file
    process_environment = os.environ.get("APP_ENV")

    if process_environment == AppEnvironment.PRODUCTION_LIKE.value:
        selected_env_file = None
    elif process_environment is None and env_file is not None:
        dotenv_environment = dotenv_values(env_file).get("APP_ENV")
        if dotenv_environment == AppEnvironment.PRODUCTION_LIKE.value:
            raise ConfigurationError(
                "APP_ENV=production_like must be supplied by the process environment"
            )

    try:
        return settings_type(_env_file=selected_env_file)
    except ValidationError as exc:
        raise ConfigurationError(
            f"Invalid Salus V2 configuration: {_safe_validation_summary(exc)}"
        ) from None


def load_settings(env_file: str | Path | None = ".env") -> Settings:
    return _load_settings_type(Settings, env_file)


def load_database_settings(
    env_file: str | Path | None = ".env",
) -> RuntimeDatabaseSettings:
    """Load only the settings required by migration and worker processes."""
    return _load_settings_type(RuntimeDatabaseSettings, env_file)
