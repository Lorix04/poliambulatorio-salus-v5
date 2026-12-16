"""Bounded lock waits for the writes that gained a wait with R01 (Q05, alternative B; the general V2 policy is C08 / OT-01).

Used only by the lifecycle transitions, the manual LONGITUDINAL relationship, the Nurse assignment and the creation of a
practitioner. ``lock_timeout`` is set inside the transaction (the ``SET LOCAL`` form of ``set_config``), so it ends with it: no
PostgreSQL, role or pool setting changes. It bounds EACH wait for an advisory or row lock, not the request: a transaction that
meets several holders may wait the limit for each of them.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.v2.identity.errors import IdempotencyInProgressError, LockWaitTimeoutError

LOCK_WAIT_LIMIT_MS = 5000
_ACTIVE = "salus_bounded_lock_waits"


def _lock_not_available(error: OperationalError) -> bool:
    """SQLSTATE 55P03 only: not a deadlock (40P01), a statement timeout (57014) or a lost connection."""
    return getattr(error.orig, "sqlstate", None) == "55P03"


# insert=True: before the authorization guard of identity/service.py, whose FOR SHARE rows are the first possible wait.
@event.listens_for(Session, "after_begin", insert=True)
def _limit_lock_waits(db, transaction, connection) -> None:
    if db.info.get(_ACTIVE) and not transaction.nested:
        connection.execute(text("SELECT set_config('lock_timeout', :limit, true)"), {"limit": f"{LOCK_WAIT_LIMIT_MS}ms"})


@contextmanager
def bounded_lock_waits(db: Session) -> Iterator[None]:
    """``with bounded_lock_waits(db), db.begin():`` — the transaction is the inner block, so it has already been rolled back
    when the timeout is answered as 409 LOCK_WAIT_TIMEOUT (nothing written, no retry). Any other failure passes unchanged."""
    db.info[_ACTIVE] = True
    try:
        yield
    except OperationalError as error:
        if _lock_not_available(error) and not db.in_transaction():
            raise LockWaitTimeoutError() from error
        raise
    finally:
        db.info.pop(_ACTIVE, None)


@contextmanager
def same_key_in_progress() -> Iterator[None]:
    """Around the claim of an idempotency key: its holder may be the same operation about to commit, so a timeout there is
    the uncertain 409 IDEMPOTENCY_REQUEST_IN_PROGRESS and never «nothing was registered»."""
    try:
        yield
    except OperationalError as error:
        if _lock_not_available(error):
            raise IdempotencyInProgressError() from error
        raise
