"""C07 (permission-matrix.md:108, audit-policy.md «Un denial è ACCESS_DENIED»): a write refused because it leaves the site scope of the active
assignment. Public answer: 403 FORBIDDEN, like ForbiddenError. The refusal is audited as ACCESS_DENIED in its own
transaction, after the write rolled back, with constant metadata and the requested identifier only (no free text)."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError


class SiteScopeDenied(ForbiddenError):
    """Raised only by the site-scope checks of administrative writes, never by validation, state or conflict errors."""


class OutsidePerimeter(ResourceNotFoundError):
    """C08 Q03: the practitioner named by a site-bound manager is not pertinent to the site. Public answer: the same 404 as an
    identifier that does not exist (permission-matrix.md, Matrice 403/404)."""


def require_site_scope(principal, location_id: int | None) -> None:
    """A site-bound principal (location_id set) may write only on its own site and must name it; an organization-wide
    principal (location_id NULL) is unchanged."""
    if principal.location_id is not None and location_id != principal.location_id:
        raise SiteScopeDenied()


def audit_site_scope_denial(audit, db, principal, *, permission_code: str, target_type: str,
                            target_public_id: UUID | None, request_id: str | None) -> None:
    with db.begin():
        audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                     actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                     target_type=target_type, target_public_id=target_public_id, request_id=request_id,
                     metadata={"permission_code": permission_code, "reason_code": "OUT_OF_SCOPE"})


@contextmanager
def audited_denials(audit, db, principal, *, permission_code: str, target_type: str, target_public_id: UUID | None,
                    request_id: str | None) -> Iterator[None]:
    """``with audited_denials(...), db.begin():`` — the transaction is the inner block, so the refused write has already been
    rolled back when the refusal is audited."""
    try:
        yield
    except (SiteScopeDenied, OutsidePerimeter):
        audit_site_scope_denial(audit, db, principal, permission_code=permission_code, target_type=target_type,
                                target_public_id=target_public_id, request_id=request_id)
        raise


def deny_outside_perimeter(audit, db, principal, *, permission_code: str, target_type: str,
                           target_public_id: UUID | None, request_id: str | None) -> None:
    """C07 DEC-C07-01: audit the refusal (own transaction, nothing else written) and raise 403."""
    audit_site_scope_denial(audit, db, principal, permission_code=permission_code, target_type=target_type,
                            target_public_id=target_public_id, request_id=request_id)
    raise SiteScopeDenied()
