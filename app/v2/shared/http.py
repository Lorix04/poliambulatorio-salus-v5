"""HTTP concurrency helpers shared by versioned V2 resources."""

from __future__ import annotations

import re
from uuid import UUID

from app.v2.identity.errors import PreconditionFailedError, PreconditionRequiredError


_ETAG_RE = re.compile(
    r'^"(?P<kind>[a-z][a-z0-9_-]*):(?P<public_id>[0-9a-f-]{36}):(?P<version>[1-9][0-9]*)"$'
)


def strong_etag(kind: str, public_id: UUID, version: int) -> str:
    """Return a resource-bound strong entity tag."""

    return f'"{kind}:{public_id}:{version}"'


def require_if_match(value: str | None, kind: str, public_id: UUID) -> int:
    """Validate one exact strong If-Match tag and return its version."""

    if value is None or not value.strip():
        raise PreconditionRequiredError()
    match = _ETAG_RE.fullmatch(value.strip())
    if match is None or match.group("kind") != kind:
        raise PreconditionFailedError()
    try:
        tagged_public_id = UUID(match.group("public_id"))
    except ValueError as exc:
        raise PreconditionFailedError() from exc
    if tagged_public_id != public_id:
        raise PreconditionFailedError()
    return int(match.group("version"))
