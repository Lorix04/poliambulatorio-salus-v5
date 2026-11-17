"""Identity cryptographic, pseudonymization and local-delivery tests."""

import hashlib
import os
import stat
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest

from app.v2.identity import delivery as delivery_module
from app.v2.identity.audit import AuditPolicyError, AuditWriter
from app.v2.identity.delivery import (
    IdentityDeliveryUnavailable,
    LocalFileIdentityDelivery,
)
from app.v2.identity.security import (
    EmailPolicyError, PasswordPolicyError, PasswordService, digest_secret,
    hash_auth_throttle, hash_client_address, issue_secret, normalize_email,
    validate_password,
)
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW


def test_password_policy_counts_unicode_codepoints_without_trimming() -> None:
    assert validate_password("🙂" * 15) == "🙂" * 15
    assert validate_password(" " * 15) == " " * 15
    with pytest.raises(PasswordPolicyError):
        validate_password("🙂" * 14)
    with pytest.raises(PasswordPolicyError):
        validate_password("x" * 129)


def test_argon2id_profile_and_verify_update() -> None:
    service = PasswordService()
    encoded = service.hash("Una password sicura 2026")
    assert encoded.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert service.verify("Una password sicura 2026", encoded)
    assert not service.verify("password errata lunga", encoded)
    verified, replacement = service.verify_and_update("Una password sicura 2026", encoded)
    assert verified is True
    assert replacement is None


def test_email_normalization_is_external_trim_casefolded_and_idempotent() -> None:
    first = normalize_email("  Mario.Rossi@EXAMPLE.COM  ")
    second = normalize_email(first.email)
    assert first.lookup_key == "mario.rossi@example.com"
    assert second == first
    assert normalize_email("utente@bücher.example.com").lookup_key.endswith("@bücher.example.com")
    with pytest.raises(EmailPolicyError):
        normalize_email("not-an-email")


def test_opaque_secret_is_32_random_bytes_and_only_digest_is_storable() -> None:
    raw_one, digest_one = issue_secret()
    raw_two, digest_two = issue_secret()
    assert raw_one != raw_two
    assert digest_one == digest_secret(raw_one)
    assert digest_two == digest_secret(raw_two)
    assert len(digest_one) == 32
    assert raw_one.encode() not in digest_one


def test_audit_metadata_is_allowlisted() -> None:
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    with pytest.raises(AuditPolicyError):
        writer.append(
            object(), event_code="LOGIN_FAILED", outcome="FAILURE",
            metadata={"password": "never"},
        )


def test_hmac_pseudonymization_is_deterministic_scoped_and_not_plain_sha256() -> None:
    audit_key = bytes.fromhex("11" * 32)
    other_audit_key = bytes.fromhex("33" * 32)
    throttle_key = bytes.fromhex("22" * 32)
    source = "198.51.100.42"
    first = hash_client_address(source, "2026-08-30", key=audit_key)
    assert first == hash_client_address(source, "2026-08-30", key=audit_key)
    assert first != hash_client_address(source, "2026-08-30", key=other_audit_key)
    assert first != hash_auth_throttle(source, "", key=throttle_key)
    assert first != hashlib.sha256(source.encode()).digest()
    assert len(first) == 32

    dictionary = ["127.0.0.1", "192.0.2.1", source, "203.0.113.10"]
    wrong_key = bytes.fromhex("44" * 32)
    assert all(
        hash_client_address(candidate, "2026-08-30", key=wrong_key) != first
        for candidate in dictionary
    )


@pytest.mark.parametrize("relative", ["frontend", "static", "public"])
def test_local_delivery_rejects_every_repository_path(relative: str) -> None:
    repository = Path(__file__).resolve().parents[1]
    with pytest.raises(IdentityDeliveryUnavailable):
        LocalFileIdentityDelivery(repository / relative, repository_root=repository)


def test_local_delivery_rejects_traversal_resolving_into_repository(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    traversal = repository / "tests_v2" / ".." / "frontend"
    with pytest.raises(IdentityDeliveryUnavailable):
        LocalFileIdentityDelivery(traversal, repository_root=repository)


def test_local_delivery_rejects_symlink_resolving_into_repository(tmp_path: Path) -> None:
    repository = Path(__file__).resolve().parents[1]
    link = tmp_path / "public-link"
    try:
        link.symlink_to(repository / "frontend", target_is_directory=True)
    except OSError as exc:
        if os.name != "nt":
            raise AssertionError("Unable to create the required test symlink") from exc
        junction = subprocess.run(
            [
                "cmd.exe",
                "/d",
                "/c",
                "mklink",
                "/J",
                str(link),
                str(repository / "frontend"),
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        assert junction.returncode == 0, junction.stderr
    with pytest.raises(IdentityDeliveryUnavailable):
        LocalFileIdentityDelivery(link, repository_root=repository)


def test_local_delivery_writes_only_in_private_external_run_directory(
    tmp_path: Path,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    external = tmp_path / "external-delivery"
    delivery = LocalFileIdentityDelivery(external, repository_root=repository)
    delivery.deliver(
        kind="password-reset",
        recipient="synthetic@example.test",
        token="raw-synthetic-token",
        expires_at=NOW + timedelta(minutes=30),
    )
    files = list(delivery.root.glob("*.txt"))
    assert delivery.root.parent == external.resolve()
    assert len(files) == 1
    assert "raw-synthetic-token" in files[0].read_text(encoding="utf-8")
    if os.name == "nt":
        assert sys.version_info >= (3, 12)
        assert delivery.root.is_dir()
    else:
        assert stat.S_IMODE(delivery.root.stat().st_mode) == 0o700
        assert stat.S_IMODE(files[0].stat().st_mode) == 0o600


def test_local_delivery_collision_preserves_preexisting_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    delivery = LocalFileIdentityDelivery(
        tmp_path / "external-delivery", repository_root=repository
    )
    delivery._prepare_private_root()
    fixed_uuid = UUID("11111111-1111-4111-8111-111111111111")
    monkeypatch.setattr(delivery_module, "uuid4", lambda: fixed_uuid)
    path = delivery.root / f"password-reset-{fixed_uuid}.txt"
    sentinel = b"preexisting sentinel bytes\n"
    path.write_bytes(sentinel)
    raw_token = "raw-token-must-not-leak-on-collision"

    with pytest.raises(IdentityDeliveryUnavailable) as raised:
        delivery.deliver(
            kind="password-reset",
            recipient="synthetic@example.test",
            token=raw_token,
            expires_at=NOW + timedelta(minutes=30),
        )

    assert path.exists()
    assert path.read_bytes() == sentinel
    assert raw_token.encode() not in path.read_bytes()
    assert raw_token not in str(raised.value)
    assert raw_token not in caplog.text
    assert raw_token not in path.name


def test_local_delivery_removes_only_owned_file_after_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    delivery = LocalFileIdentityDelivery(
        tmp_path / "external-delivery", repository_root=repository
    )
    delivery._prepare_private_root()
    fixed_uuid = UUID("22222222-2222-4222-8222-222222222222")
    monkeypatch.setattr(delivery_module, "uuid4", lambda: fixed_uuid)
    path = delivery.root / f"password-reset-{fixed_uuid}.txt"
    raw_token = "raw-token-must-not-leak-on-write-failure"
    real_fdopen = os.fdopen

    class FailingStream:
        def __init__(self, descriptor: int, *args, **kwargs) -> None:
            self._stream = real_fdopen(descriptor, *args, **kwargs)

        def __enter__(self):
            self._stream.__enter__()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            return self._stream.__exit__(exc_type, exc_value, traceback)

        def write(self, value: str) -> None:
            self._stream.write(value)
            self._stream.flush()
            raise OSError("simulated post-create write failure")

        def flush(self) -> None:
            self._stream.flush()

        def close(self) -> None:
            self._stream.close()

    monkeypatch.setattr(delivery_module.os, "fdopen", FailingStream)

    with pytest.raises(IdentityDeliveryUnavailable) as raised:
        delivery.deliver(
            kind="password-reset",
            recipient="synthetic@example.test",
            token=raw_token,
            expires_at=NOW + timedelta(minutes=30),
        )

    assert not path.exists()
    assert list(delivery.root.iterdir()) == []
    assert raw_token not in str(raised.value)
    assert raw_token not in caplog.text
    assert raw_token not in path.name


def test_local_delivery_existing_private_directory_fails_closed(
    tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    repository = Path(__file__).resolve().parents[1]
    delivery = LocalFileIdentityDelivery(
        tmp_path / "external-delivery", repository_root=repository
    )
    delivery.root.mkdir(parents=True)
    marker = delivery.root / "preexisting-marker.txt"
    marker.write_bytes(b"owned by another invocation")
    raw_token = "raw-token-must-not-leak-on-directory-collision"

    with pytest.raises(IdentityDeliveryUnavailable) as raised:
        delivery.deliver(
            kind="password-reset",
            recipient="synthetic@example.test",
            token=raw_token,
            expires_at=NOW + timedelta(minutes=30),
        )

    assert marker.read_bytes() == b"owned by another invocation"
    assert raw_token not in str(raised.value)
    assert raw_token not in caplog.text
