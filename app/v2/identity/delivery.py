"""Controlled delivery adapters for invitation and reset secrets."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from uuid import uuid4


class IdentityDeliveryUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class DeliveredIdentitySecret:
    kind: str
    recipient: str
    token: str
    expires_at: datetime


class IdentityDelivery(Protocol):
    def deliver(
        self, *, kind: str, recipient: str, token: str, expires_at: datetime
    ) -> None: ...


class InMemoryIdentityDelivery:
    available = True

    def __init__(self) -> None:
        self.deliveries: list[DeliveredIdentitySecret] = []

    def deliver(
        self, *, kind: str, recipient: str, token: str, expires_at: datetime
    ) -> None:
        self.deliveries.append(
            DeliveredIdentitySecret(kind, recipient, token, expires_at)
        )


class LocalFileIdentityDelivery:
    """Development/demo sink rooted outside the repository in a private run dir."""

    available = True

    def __init__(self, root: Path, *, repository_root: Path | None = None) -> None:
        repository = (
            repository_root.resolve()
            if repository_root is not None
            else Path(__file__).resolve().parents[3]
        )
        candidate = root.expanduser()
        if not candidate.is_absolute():
            candidate = Path.cwd() / candidate
        resolved = candidate.resolve()
        if resolved == repository or resolved.is_relative_to(repository):
            raise IdentityDeliveryUnavailable(
                "IdentityDelivery path must be outside the repository"
            )
        self.base_root = resolved
        self.repository_root = repository
        self.root = resolved / f"salus-identity-{uuid4()}"
        self._prepared = False

    def _prepare_private_root(self) -> None:
        if self._prepared:
            if self.root.resolve() != self.root:
                raise IdentityDeliveryUnavailable(
                    "IdentityDelivery private directory was replaced"
                )
            return
        self.base_root.mkdir(parents=True, exist_ok=True)
        try:
            os.mkdir(self.root, mode=0o700)
        except OSError as exc:
            raise IdentityDeliveryUnavailable(
                "Unable to create a private IdentityDelivery directory"
            ) from exc
        actual_root = self.root.resolve()
        if (
            actual_root != self.root
            or not actual_root.is_relative_to(self.base_root)
            or actual_root == self.repository_root
            or actual_root.is_relative_to(self.repository_root)
        ):
            raise IdentityDeliveryUnavailable(
                "IdentityDelivery directory did not resolve to the private root"
            )
        if os.name != "nt" and stat.S_IMODE(self.root.stat().st_mode) != 0o700:
            raise IdentityDeliveryUnavailable(
                "IdentityDelivery directory permissions are not private"
            )
        self._prepared = True

    def deliver(
        self, *, kind: str, recipient: str, token: str, expires_at: datetime
    ) -> None:
        if kind not in {
            "password-reset",
            "staff-invitation",
            "sysadmin-invitation",
            "patient-invitation",
        }:
            raise IdentityDeliveryUnavailable("Unsupported IdentityDelivery kind")
        self._prepare_private_root()
        path = self.root / f"{kind}-{uuid4()}.txt"
        payload = (
            f"kind={kind}\nrecipient={recipient}\ntoken={token}\n"
            f"expires_at={expires_at.isoformat()}\n"
        )
        try:
            descriptor = os.open(
                path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
        except FileExistsError as exc:
            raise IdentityDeliveryUnavailable(
                "IdentityDelivery file collision"
            ) from exc
        except OSError as exc:
            raise IdentityDeliveryUnavailable(
                "Unable to create the IdentityDelivery secret"
            ) from exc

        # From this point on, this invocation owns the O_EXCL-created path and
        # may remove it if writing or finalization fails.  A collision never
        # reaches this cleanup block.
        stream = None
        try:
            stream = os.fdopen(descriptor, "w", encoding="utf-8")
            descriptor = None
            with stream:
                stream.write(payload)
                stream.flush()
            if os.name != "nt" and stat.S_IMODE(path.stat().st_mode) != 0o600:
                raise IdentityDeliveryUnavailable(
                    "IdentityDelivery file permissions are not private"
                )
        except (IdentityDeliveryUnavailable, OSError) as exc:
            if descriptor is not None:
                try:
                    os.close(descriptor)
                except OSError:
                    pass
            elif stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
            try:
                path.unlink(missing_ok=True)
            except OSError as cleanup_exc:
                raise IdentityDeliveryUnavailable(
                    "Unable to clean up the incomplete IdentityDelivery secret"
                ) from cleanup_exc
            if isinstance(exc, IdentityDeliveryUnavailable):
                raise
            raise IdentityDeliveryUnavailable(
                "Unable to write the IdentityDelivery secret"
            ) from exc


class UnavailableIdentityDelivery:
    available = False

    def deliver(
        self, *, kind: str, recipient: str, token: str, expires_at: datetime
    ) -> None:
        raise IdentityDeliveryUnavailable(
            "No production-capable IdentityDelivery adapter is configured"
        )
