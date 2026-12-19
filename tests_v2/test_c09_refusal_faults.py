"""C09: what happens to a refusal and to its event when the database does not cooperate. Two promises only: a refused command stays
refused with the same answer, and a write that needs its event is undone without it. No delivery guarantee for the event of a refusal."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import logging

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.v2.clinical.models import Observation
from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError, SessionRevokedError
from app.v2.identity.models import AuditEvent, User
from app.v2.shared import lock_wait
from tests_v2.test_c09_refusal_audit import ADMIN, REQUEST, _assess, _encounter, _observe, _signed, clinic, denials, office  # noqa: F401


@pytest.fixture
def technical_log(identity_database, monkeypatch):
    lines = []
    handler = logging.Handler(); handler.emit = lambda record: lines.append(record.getMessage())
    logger = logging.getLogger("salus.v2.api"); logger.addHandler(handler)
    monkeypatch.setattr(logger, "disabled", False)       # Alembic disables it in this process; configure_structured_logger enables it
    yield lines
    logger.removeHandler(handler)


@pytest.mark.parametrize("who, call, error", [("other", lambda c: _encounter(c, "other", "start"), ResourceNotFoundError),
                                              ("nurse", lambda c: _assess(c, "nurse", "VERIFY"), ForbiddenError)])
def test_a_locked_user_row_never_changes_the_refusal_and_the_lost_event_is_reported(clinic, identity_database, monkeypatch, technical_log, who, call, error):  # noqa: F811
    """A real fault: another session holds the row of the user, which the foreign key of the event needs."""
    monkeypatch.setattr(lock_wait, "LOCK_WAIT_LIMIT_MS", 300)
    with identity_database() as holder:
        holder.execute(select(User.id).where(User.id == clinic[who].user_id).with_for_update())
        with identity_database() as db, pytest.raises(error) as refused:
            call(clinic)(db)
        assert not db.in_transaction()
        holder.rollback()
    assert refused.value.code == error.code
    assert denials(identity_database) == []                   # lost, and said so: the line names no person and no resource
    assert len(technical_log) == 1 and "access_denied_not_recorded" in technical_log[0] and "LockWaitTimeoutError" in technical_log[0]
    assert str(clinic["encounter"].public_id) not in technical_log[0] and REQUEST not in technical_log[0]
    with identity_database() as db, pytest.raises(error):     # the fault is over: the next refusal is recorded
        call(clinic)(db)
    assert len(denials(identity_database)) == 1


def test_a_database_error_while_recording_keeps_the_refusal(clinic, identity_database, monkeypatch, technical_log):  # noqa: F811
    """Simulation (patched writer), for the errors that cannot be provoked without stopping the database."""
    def broken(*_args, **_kwargs):
        raise OperationalError("INSERT", {}, Exception("connection lost"))
    monkeypatch.setattr(clinic["encounters"].audit, "append", broken)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _encounter(clinic, "other", "start")(db)
    assert len(technical_log) == 1 and "OperationalError" in technical_log[0] and "connection lost" not in technical_log[0]


def test_an_accepted_write_is_undone_when_its_event_cannot_be_written(clinic, identity_database, monkeypatch):  # noqa: F811
    """The opposite case (simulation): the event is part of the write, so the observation does not survive without it."""
    def count():
        with identity_database() as db:
            return db.scalar(select(func.count()).select_from(Observation))

    before, written = count(), []
    def broken(db, **_kwargs):
        written.append(db.scalar(select(func.count()).select_from(Observation)))      # the write is already in this transaction
        raise OperationalError("INSERT", {}, Exception("connection lost"))
    monkeypatch.setattr(clinic["clinical"].audit, "append", broken)
    with identity_database() as db, pytest.raises(OperationalError):
        _observe(clinic, "doctor")(db)
    assert written == [before + 1] and count() == before


def test_two_concurrent_refusals_leave_two_events(clinic, identity_database):  # noqa: F811
    def refused():
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            _observe(clinic, "other")(db)
    with ThreadPoolExecutor(8) as pool:
        for job in [pool.submit(refused) for _ in range(16)]:
            job.result()
    assert len(denials(identity_database)) == 16


def test_a_denial_is_append_only_also_for_the_runtime_role(clinic, identity_database):  # noqa: F811
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _observe(clinic, "other")(db)
    with identity_database() as db:
        granted = {name: db.scalar(text("SELECT has_table_privilege('salus_app','audit_events',:p)"), {"p": name}) for name in ("INSERT", "UPDATE", "DELETE", "TRUNCATE")}
        assert granted == {"INSERT": True, "UPDATE": False, "DELETE": False, "TRUNCATE": False}
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED")) == 1


def test_a_connection_lost_before_the_record_keeps_the_refusal(clinic, identity_database, monkeypatch, technical_log):  # noqa: F811
    """RV-C09-04-5 (simulation): giving the transaction back may fail too, and the answer is still the refusal."""
    from app.v2.shared import scope_denial
    with identity_database() as db:
        real = db.rollback

        def broken():
            raise OperationalError("ROLLBACK", {}, Exception("connection lost"))
        db.scalar(select(User.id).limit(1)); monkeypatch.setattr(db, "rollback", broken)
        scope_denial.record_denial(clinic["encounters"].audit, db, clinic["other"], permission_code="encounter.manage", target_type=None,
                                   target_public_id=None, request_id=REQUEST, reason_code="OUT_OF_SCOPE")
        monkeypatch.setattr(db, "rollback", real); db.rollback()
    assert len(technical_log) == 1 and "OperationalError" in technical_log[0]


def test_a_session_revoked_before_the_record_keeps_the_refusal(clinic, identity_database, monkeypatch, technical_log):  # noqa: F811
    """RV-C09-03-3 (simulation): the transaction guard refuses the event because the session has just been revoked. The refusal
    was already decided; the next request of that session says it is revoked."""
    def revoked(*_args, **_kwargs):
        raise SessionRevokedError()
    monkeypatch.setattr(clinic["encounters"].audit, "append", revoked)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        _encounter(clinic, "other", "start")(db)
    assert len(technical_log) == 1 and "SessionRevokedError" in technical_log[0]


@pytest.mark.parametrize("target, status", [("missing", 404), ("self", 403)])
def test_an_administrative_refusal_survives_the_loss_of_its_event(office, identity_database, monkeypatch, technical_log, target, status):  # noqa: F811
    """RV-C09-03-1 (simulation): the refusals on another account follow the same rule."""
    refs, client = office
    session = _signed(client, ADMIN)
    with identity_database() as db:
        own = db.scalar(select(User.public_id).where(User.email == ADMIN))
    audit = client.app.state.identity_service.audit
    real = audit.append

    def broken(*args, **kwargs):
        if kwargs.get("event_code") == "ACCESS_DENIED":
            raise OperationalError("INSERT", {}, Exception("connection lost"))
        return real(*args, **kwargs)
    monkeypatch.setattr(audit, "append", broken)
    answer = client.post(f"/api/v2/admin/users/{own if target == 'self' else refs['missing']}/mfa/reset", headers=session, json={"reason_code": "DEVICE_LOST", "identity_verified": True})
    assert answer.status_code == status, answer.text
    lost = [line for line in technical_log if "access_denied_not_recorded" in line]
    assert len(lost) == 1 and "OperationalError" in lost[0] and str(refs["missing"]) not in lost[0]


def test_a_refusal_for_lack_of_permission_survives_the_loss_of_its_event(office, identity_database, monkeypatch, technical_log):  # noqa: F811
    """RV-C09-01-3 (simulation): the gate of every endpoint follows the same rule."""
    _refs, client = office
    session = _signed(client, ADMIN)

    def broken(*_args, **_kwargs):
        raise OperationalError("INSERT", {}, Exception("connection lost"))
    monkeypatch.setattr(client.app.state.authorization_service.audit, "append", broken)
    answers = [client.post("/api/v2/audit-exports", headers=session, json={"reason_code": "QA"}), client.get("/api/v2/patients", headers=session)]
    assert [(answer.status_code, answer.json()["code"]) for answer in answers] == [(403, "FORBIDDEN")] * 2
    lost = [line for line in technical_log if "access_denied_not_recorded" in line]
    assert len(lost) == 2 and all("OperationalError" in line for line in lost)
