"""C08 independent review (RV2-1, RV2-3, RV2-4): an administrator changes an account while its holder recovers the password or
activates the invitation, and the reasons of the portal commands are codes. The second writer is a real connection that holds the
rows as the administrative command does; the order is fixed by waiting until PostgreSQL reports who blocks whom."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text, update

from app.v2.identity.errors import InvalidTokenError
from app.v2.identity.models import Invitation, PasswordResetToken, User
from tests_v2.identity_support import create_user
from tests_v2.mfa_support import mutation_headers
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_c08_sysadmin import STAFF, _invite, world  # noqa: F401
from tests_v2.test_identity_api import identity_app, login


def _while_held(factory, user_id, change, action):
    """`action` starts while another transaction holds the account; `change` and the commit of the holder come first."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with factory() as db, db.begin():
            holder = db.scalar(text("SELECT pg_backend_pid()"))
            db.execute(select(User.id).where(User.id == user_id).with_for_update())
            running = pool.submit(action)
            waited = _wait_for_lock_wait(factory, holder, timeout=5)
            change(db)
        return waited, running


def test_a_recovery_that_meets_a_suspension_issues_nothing(world):  # noqa: F811
    factory, ids, _, client = world
    service = client.app.state.identity_service

    def ask():
        with factory() as db:
            return service.request_password_reset(db, email=STAFF, request_id=None)
    waited, running = _while_held(factory, ids[STAFF], lambda db: db.execute(update(User).where(User.id == ids[STAFF]).values(status="SUSPENDED")), ask)
    assert running.result(timeout=10) is False and waited, "a token was issued for an account being suspended"
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(PasswordResetToken)) == 0


def test_an_activation_that_meets_the_withdrawal_of_the_account_is_refused_without_a_deadlock(world):  # noqa: F811
    factory, _, _, client = world
    public_id, _ = _invite(world)
    service = client.app.state.identity_service
    token = service.delivery.deliveries[-1].token
    with factory() as db:
        user_id = db.scalar(select(User.id).where(User.public_id == public_id))

    def activate():
        with factory() as db:
            service.activate_invitation(db, raw_token=token, new_password="Una-frase-sintetica-lunga-08", request_id=None)

    def withdraw(db):
        db.execute(update(User).where(User.id == user_id).values(status="DISABLED"))
        db.execute(update(Invitation).where(Invitation.user_id == user_id).values(status="REVOKED", revoked_at=func.now()))
    waited, running = _while_held(factory, user_id, withdraw, activate)
    assert waited
    with pytest.raises(InvalidTokenError):
        running.result(timeout=10)
    with factory() as db:
        assert db.execute(select(User.status, User.password_hash).where(User.id == user_id)).one() == ("DISABLED", None)


@pytest.mark.parametrize("command", ["portal-invitations", "portal-link/revoke"])
def test_the_reason_of_a_portal_command_is_a_code_and_never_free_text(world, runtime_settings, command):  # noqa: F811
    """The reason stays in the audit, where the administrator reads the events of the invitations. The code passes the validation
    and is then refused by the perimeter (an account without an organization)."""
    create_user(world[0], email="desk.c08@example.com", roles=("RECEPTION",))
    with TestClient(identity_app(runtime_settings)) as client:
        headers = mutation_headers(login(client, "desk.c08@example.com").json()["data"]["csrf_token"])
        for reason, status in (("Nome Cognome, testo libero", 422), ("PORTAL_REQUEST", 403)):
            assert client.post(f"/api/v2/patients/{uuid4()}/{command}", headers=headers, json={"reason_code": reason}).status_code == status
