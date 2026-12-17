"""Bounded lock waits of the authenticated V2 writes (Q05: R01 for the writes that had gained a wait, C08 for all of them).

General policy (C08): `authenticated_mutation` calls ``bound_request`` and the session dependency answers through
``answered_lock_waits``, so every write of an authenticated request has the limit, whatever service it reaches. Outside the
policy: sign-in, second factor and throttling (their counters must be written), reads, the outbox worker, offline tools.
``bounded_lock_waits`` stays for the services that bound their own transaction, also when they are called without a request.

LOCK_WAIT_TIMEOUT means «nothing was registered». Once a transaction of the request has committed a write that would be false:
from there on the limit is not set any more and any timeout keeps its uncertain meaning.

``lock_timeout`` is set inside the transaction (the ``SET LOCAL`` form of ``set_config``), so it ends with it: no
PostgreSQL, role or pool setting changes. It bounds EACH wait for an advisory or row lock, not the request: a transaction that
meets several holders may wait the limit for each of them. No statement or total timeout is set here: a deadlock (40P01), a
cancelled statement (57014) and a lost connection are different events and stay visible as server errors.
One exception: the commands on accounts (authorization/api.py) answer their own deadlock, two administrators acting on each
other, as a refusal, under the same condition ``nothing_registered``.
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
_REQUEST = "salus_bounded_request"
_WRITING = "salus_request_is_writing"
_COMMITTED = "salus_request_has_committed"


def _lock_not_available(error: OperationalError) -> bool:
    """SQLSTATE 55P03 only: not a deadlock (40P01), a statement timeout (57014) or a lost connection."""
    return getattr(error.orig, "sqlstate", None) == "55P03"


# insert=True: before the authorization guard of identity/service.py, whose FOR SHARE rows are the first possible wait.
@event.listens_for(Session, "after_begin", insert=True)
def _limit_lock_waits(db, transaction, connection) -> None:
    if transaction.nested:
        return
    if db.info.get(_ACTIVE) or (db.info.get(_REQUEST) and not db.info.get(_COMMITTED)):
        connection.execute(text("SELECT set_config('lock_timeout', :limit, true)"), {"limit": f"{LOCK_WAIT_LIMIT_MS}ms"})


@event.listens_for(Session, "after_flush")
def _flushed(db, _context) -> None:
    if db.info.get(_REQUEST):                    # called only when there was something to write
        db.info[_WRITING] = True


@event.listens_for(Session, "do_orm_execute")
def _executed(state) -> None:
    if state.session.info.get(_REQUEST) and (state.is_insert or state.is_update or state.is_delete):
        state.session.info[_WRITING] = True


@event.listens_for(Session, "after_commit")
def _committed(db) -> None:
    if db.get_nested_transaction() is None and db.info.pop(_WRITING, False):      # a savepoint commits nothing
        db.info[_COMMITTED] = True


@event.listens_for(Session, "after_rollback")
def _rolled_back(db) -> None:
    if db.get_nested_transaction() is None:
        db.info.pop(_WRITING, None)


def nothing_registered(db: Session) -> bool:
    """The failed transaction has been rolled back and no earlier one of the same request has committed a write."""
    return not db.in_transaction() and not db.info.get(_COMMITTED)


def bound_request(db: Session) -> None:
    """From here on the transactions of this session belong to one authenticated write."""
    db.info[_REQUEST] = True


@contextmanager
def answered_lock_waits(db: Session) -> Iterator[None]:
    """Around the whole use of the session by a request: the only place where a timeout of the general policy becomes an answer."""
    try:
        yield
    except OperationalError as error:
        if db.info.get(_REQUEST) and _lock_not_available(error) and nothing_registered(db):
            raise LockWaitTimeoutError() from error
        raise


@contextmanager
def bounded_lock_waits(db: Session) -> Iterator[None]:
    """``with bounded_lock_waits(db), db.begin():`` — the transaction is the inner block, so it has already been rolled back
    when the timeout is answered as 409 LOCK_WAIT_TIMEOUT (nothing written, no retry). Any other failure passes unchanged."""
    previous = db.info.get(_ACTIVE, False)
    db.info[_ACTIVE] = True
    try:
        yield
    except OperationalError as error:
        if _lock_not_available(error) and nothing_registered(db):
            raise LockWaitTimeoutError() from error
        raise
    finally:
        db.info[_ACTIVE] = previous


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
