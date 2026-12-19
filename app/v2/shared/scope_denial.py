"""Refusals of authorization and their audit event (audit-policy.md «Un denial è ACCESS_DENIED»).

A refusal is raised with one of the markers below and recorded once, by the outermost service method, through
``audited_denials``: in its own transaction, after the refused command rolled back, with constant metadata and the requested
identifier only (no free text, no clinical value). The public answer is the one of the marker and never depends on whether the
target exists elsewhere or not at all.

Not a refusal, so raised with the ordinary errors and never recorded as ACCESS_DENIED: invalid data, stale versions, state
conflicts, unknown catalogue entries, the replay of a consumed key, a resource of the caller's own perimeter that is inactive.

Delivery: the refusal comes first. If the event cannot be written (lock timeout, database error, session just ended) the command stays refused with
the same answer, the event is lost and a technical line without identifiers is logged: no delivery guarantee is claimed. An
event that belongs to a SUCCESSFUL write is different: it is written in the same transaction and its failure undoes the write.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import NoReturn
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.v2.identity.errors import ForbiddenError, IdentityError, ResourceNotFoundError
from app.v2.shared.lock_wait import bounded_lock_waits

_LOG = logging.getLogger("salus.v2.api")


class AuditedRefusal:
    """Mixin of the markers. ``target`` names the resource that was refused when it is not the one of the whole command."""

    reason_code: str | None = None

    def __init__(self, *, target: tuple[str, UUID | None] | None = None) -> None:
        super().__init__()
        self.target = target
        self.recorded = False


class OutOfScope(AuditedRefusal, ResourceNotFoundError):
    """Unknown, or outside what the caller may see (organization, site, care relationship, assignment): the masked 404."""

    reason_code = "OUT_OF_SCOPE"


class OutsidePerimeter(OutOfScope):
    """C08 Q03: the practitioner named by a site-bound manager is not pertinent to the site. Public answer: the same 404 as an
    identifier that does not exist (permission-matrix.md, Matrice 403/404)."""


class SiteScopeDenied(AuditedRefusal, ForbiddenError):
    """C07 (permission-matrix.md:108): an administrative write that leaves the site of the active assignment. 403."""

    reason_code = "OUT_OF_SCOPE"


class RoleRefused(AuditedRefusal, ForbiddenError):
    """The active role may not do this, whatever the resource. 403, no reason_code."""


def require_site_scope(principal, location_id: int | None) -> None:
    """A site-bound principal (location_id set) may write only on its own site and must name it; an organization-wide
    principal (location_id NULL) is unchanged."""
    if principal.location_id is not None and location_id != principal.location_id:
        raise SiteScopeDenied()


def absent(db, model, public_id: UUID, organization_id: int | None) -> ResourceNotFoundError:
    """The 404 for a resource not found among the usable ones: a plain one when it belongs to the caller's organization (it is
    inactive: a state, not a refusal), otherwise the audited one. The public answer is the same."""
    own = db.scalar(select(model.id).where(model.public_id == public_id, model.organization_id == organization_id))
    return ResourceNotFoundError() if own is not None else OutOfScope(target=(model.__name__, public_id))


def record_denial(audit, db, principal, *, permission_code: str, target_type: str | None, target_public_id: UUID | None,
                  request_id: str | None, reason_code: str | None) -> None:
    """One ACCESS_DENIED in its own transaction. Called only while a refusal is being answered: whatever the session still
    holds belongs to the refused command."""
    metadata = {"permission_code": permission_code, **({"reason_code": reason_code} if reason_code else {})}
    try:
        if db.in_transaction():
            db.rollback()
        with bounded_lock_waits(db), db.begin():
            audit.append(db, event_code="ACCESS_DENIED", outcome="DENIED", actor_user_id=principal.user_id,
                         actor_session_id=principal.session_id, active_role_code=principal.active_role_code,
                         target_type=target_type, target_public_id=target_public_id, request_id=request_id, metadata=metadata)
    except (SQLAlchemyError, IdentityError) as error:      # IdentityError: lock timeout, or the session ended meanwhile
        _LOG.error(json.dumps({"event": "access_denied_not_recorded", "level": "ERROR", "service": "salus-v2",
                               "error_category": type(error).__name__}, sort_keys=True))


@contextmanager
def audited_denials(audit, db, principal, *, permission_code: str, target_type: str | None, target_public_id: UUID | None,
                    request_id: str | None) -> Iterator[None]:
    """``with audited_denials(...), db.begin():`` — the transaction is the inner block, so the refused command has already been
    rolled back when the refusal is recorded."""
    try:
        yield
    except (OutOfScope, SiteScopeDenied, RoleRefused) as refusal:
        if not refusal.recorded:
            refusal.recorded = True
            kind, public_id = refusal.target or (target_type, target_public_id)
            record_denial(audit, db, principal, permission_code=permission_code, target_type=kind, target_public_id=public_id,
                          request_id=request_id, reason_code=refusal.reason_code)
        raise


def deny_outside_perimeter(audit, db, principal, *, permission_code: str, target_type: str,
                           target_public_id: UUID | None, request_id: str | None) -> NoReturn:
    """C07 DEC-C07-01: record the refusal (nothing else is written) and raise 403."""
    with audited_denials(audit, db, principal, permission_code=permission_code, target_type=target_type,
                         target_public_id=target_public_id, request_id=request_id):
        raise SiteScopeDenied()


def deny_role(audit, db, principal, *, permission_code: str, target_type: str | None,
              target_public_id: UUID | None, request_id: str | None) -> NoReturn:
    """A command refused by role before any lookup: the same answer and the same record for every identifier."""
    with audited_denials(audit, db, principal, permission_code=permission_code, target_type=target_type,
                         target_public_id=target_public_id, request_id=request_id):
        raise RoleRefused()


@contextmanager
def replayed_result() -> Iterator[None]:
    """C061-SEC-03: the replay of a consumed key whose result is no longer visible is answered 404 and is not a denial."""
    try:
        yield
    except OutOfScope as refusal:
        raise ResourceNotFoundError() from refusal
