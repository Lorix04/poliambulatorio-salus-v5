"""C08-B (Q03) races: the perimeter is decided again under the lock, on two real connections and in both commit orders.

The second connection plays the other writer with the same locks and the same rows as the application (the practitioner key for
the links, the current user_roles row for `assign_role`). The order is fixed by waiting until PostgreSQL reports who blocks whom.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.v2.identity.models import UserRole
from app.v2.scheduling.locks import _lock_id
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_c08_site_perimeter import WRITES, public, request_of, signed_in, state
from tests_v2.test_identity_api import identity_app
from tests_v2.test_r01_site_projection import HM, TODAY, doctor, person, role, template, world  # noqa: F401

KEY = text("SELECT pg_advisory_xact_lock(:key)")


def key_of(pid):
    return {"key": _lock_id(("practitioner", pid, "global"))}


def moved(db, pid, location_id):
    """What `assign_role` does to the assignment: the current row is closed and a new one is inserted."""
    old = db.execute(text("SELECT ur.* FROM user_roles ur JOIN staff_members s ON s.user_id = ur.user_id JOIN practitioners p "
                          "ON p.staff_member_id = s.id WHERE p.id = :p AND ur.is_current FOR UPDATE OF ur"), {"p": pid}).mappings().one()
    db.execute(text("UPDATE user_roles SET is_current = false, active = false, valid_until = now() WHERE id = :i"), {"i": old["id"]})
    db.add(UserRole(user_id=old["user_id"], role_id=old["role_id"], active=True, is_current=True,
                    organization_id=old["organization_id"], location_id=location_id))
    db.flush()


def race(world, runtime_settings, pid, kind, hold, change):
    """The manager of A1 starts the write, waits for the holder; the holder changes the world and commits first."""
    target = public(world, pid)
    with TestClient(identity_app(runtime_settings)) as client, ThreadPoolExecutor(max_workers=1) as pool:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, kind, target, world.a1)
        rows, denied = state(world, target)
        with world.factory() as db, db.begin():
            holder = db.scalar(text("SELECT pg_backend_pid()"))
            hold(db)
            write = pool.submit(client.post, url, json=payload, headers=headers)
            assert _wait_for_lock_wait(world.factory, holder), "the write did not wait: the race was not exercised"
            change(db)
        answer = write.result(timeout=10)
    return answer, state(world, target), (rows, denied)


@pytest.mark.parametrize("kind", WRITES)
def test_the_last_link_that_ends_during_the_wait_refuses_the_write(world, runtime_settings, kind):  # noqa: F811
    pid = person(world, "RACE-LAST")
    template(world, pid, world.a1, TODAY, TODAY + timedelta(days=9))
    answer, after, (rows, denied) = race(
        world, runtime_settings, pid, kind, lambda db: db.execute(KEY, key_of(pid)),
        lambda db: db.execute(text("UPDATE availability_templates SET status='INACTIVE' WHERE practitioner_id=:p"), {"p": pid}))
    assert (answer.status_code, answer.json()["code"]) == (404, "RESOURCE_NOT_FOUND"), answer.text
    assert after == (rows, denied + 1)


@pytest.mark.parametrize("kind", WRITES)
def test_a_doctor_moved_to_another_site_during_the_wait_is_foreign(world, runtime_settings, kind):  # noqa: F811
    """The role assignment is not covered by the practitioner key: the write waits for the row and reads the new one."""
    pid = person(world, "RACE-MOVE")
    doctor(world, pid, "RACE-MOVE", world.a1)
    answer, after, (rows, denied) = race(world, runtime_settings, pid, kind, lambda db: moved(db, pid, world.a2), lambda db: None)
    assert (answer.status_code, answer.json()["code"]) == (404, "RESOURCE_NOT_FOUND"), answer.text
    assert after == (rows, denied + 1)


def test_a_doctor_moved_inside_the_perimeter_stays_writable(world, runtime_settings):  # noqa: F811
    pid = person(world, "RACE-ORG")
    doctor(world, pid, "RACE-ORG", world.a1)
    answer, _, _ = race(world, runtime_settings, pid, "role", lambda db: moved(db, pid, None), lambda db: None)
    assert answer.status_code == 201, answer.text


def test_the_reassignment_waits_for_a_write_that_has_already_decided(world, runtime_settings):  # noqa: F811
    """The other commit order: the write decided while the doctor belonged to the site, so the reassignment follows it."""
    pid = person(world, "RACE-FIRST")
    doctor(world, pid, "RACE-FIRST", world.a1)
    target = public(world, pid)
    with TestClient(identity_app(runtime_settings)) as client, ThreadPoolExecutor(max_workers=2) as pool:
        headers = signed_in(client, HM["a1"])
        url, payload = request_of(world, "role", target, world.a1)
        with world.factory() as db, db.begin():
            db.execute(text("LOCK TABLE audit_events IN EXCLUSIVE MODE"))        # stops the write at its last step
            holder = db.scalar(text("SELECT pg_backend_pid()"))
            write = pool.submit(client.post, url, json=payload, headers=headers)
            assert _wait_for_lock_wait(world.factory, holder)
            writer = db.scalar(text("SELECT pid FROM pg_stat_activity WHERE :h = ANY(pg_blocking_pids(pid))"), {"h": holder})

            def reassign():
                with world.factory() as other, other.begin():
                    moved(other, pid, world.a2)
            reassignment = pool.submit(reassign)
            assert _wait_for_lock_wait(world.factory, writer), "the reassignment did not wait for the write"
            assert not reassignment.done()
        assert write.result(timeout=10).status_code == 201
        reassignment.result(timeout=10)


@pytest.mark.parametrize("table", ["practitioners", "staff_members"])
@pytest.mark.parametrize("kind", ["template", "exception-ADD"])
def test_a_practitioner_deactivated_during_the_wait_gets_no_new_availability(world, runtime_settings, kind, table):  # noqa: F811
    pid = person(world, "RACE-OFF")
    role(world, pid, world.a1)
    who = {"practitioners": "id = :p", "staff_members": "id = (SELECT staff_member_id FROM practitioners WHERE id = :p)"}[table]
    answer, after, (rows, _) = race(
        world, runtime_settings, pid, kind, lambda db: db.execute(KEY, key_of(pid)),
        lambda db: db.execute(text(f"UPDATE {table} SET status='INACTIVE' WHERE {who}"), {"p": pid}))
    assert (answer.status_code, answer.json()["code"]) == (404, "RESOURCE_NOT_FOUND"), answer.text
    assert after[0] == rows
