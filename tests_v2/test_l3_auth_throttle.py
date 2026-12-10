"""Lotto 3 SEC-03: login throttle per HMAC(normalized_identifier, client address), 5 failures / 15 minutes.

Contract (identity-policy.md "Throttle autenticazione", ADR-020, ADR-039): the request registering the fifth failure
AND THE FOLLOWING ONES in the window answer a generic 429 RATE_LIMITED - including a correct password; only a
successful login before the threshold resets the bucket; the throttle never sets User.LOCKED; blocked attempts do not
run password hashing and are audited once per window.
Tests marked RED reproduced the C01.1 finding (correct password during the lockout returned 200 with a session).
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from fastapi.testclient import TestClient
from sqlalchemy import func, select, update

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import RateLimitedError, UnauthenticatedError
from app.v2.identity.models import AuditEvent, AuthThrottle, Session, User
from app.v2.identity.security import PasswordService
from app.v2.identity.service import IdentityService
from app.v2.platform.config import Settings
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, PASSWORD, THROTTLE_HMAC_KEY, create_user, grant_portal_link
from tests_v2.test_identity_api import ORIGIN, identity_app

EMAIL = "mario.rossi@example.com"
WRONG = "Password errata abbastanza lunga"
HOST_A, HOST_B = "198.51.100.10", "198.51.100.20"


class CountingPasswords(PasswordService):
    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    def verify_and_update(self, password, encoded_hash):
        self.calls += 1
        return super().verify_and_update(password, encoded_hash)

    def dummy_verify(self, password):
        self.calls += 1
        return super().dummy_verify(password)


def _service(at=NOW, passwords=None) -> IdentityService:
    return IdentityService(
        clock=FrozenClock(at), delivery=InMemoryIdentityDelivery(), auth_throttle_hmac_key=THROTTLE_HMAC_KEY,
        audit_ip_hmac_key=AUDIT_HMAC_KEY, password_service=passwords,
    )


def _attempt(identity_database, service, *, password=WRONG, email=EMAIL, host=HOST_A, context="PATIENT") -> str:
    try:
        with identity_database() as db:
            service.login(db, email=email, password=password, requested_context=context, client_host=host, request_id=None)
    except RateLimitedError:
        return "limited"
    except UnauthenticatedError:
        return "denied"
    return "ok"


def _arm(identity_database, service, **kw) -> list[str]:
    return [_attempt(identity_database, service, **kw) for _ in range(5)]


def _count(identity_database, model, *where) -> int:
    with identity_database() as db:
        return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


# --- RED: the documented contract ------------------------------------------------------------------------------------

def test_correct_password_during_lockout_is_rate_limited_without_session(identity_database) -> None:
    create_user(identity_database)
    service = _service()
    assert _arm(identity_database, service) == ["denied"] * 4 + ["limited"]
    assert _attempt(identity_database, service, password=PASSWORD) == "limited"
    assert _count(identity_database, Session) == 0
    assert _attempt(identity_database, service, password=PASSWORD) == "limited"


def test_blocked_attempts_do_not_run_password_hashing(identity_database) -> None:
    create_user(identity_database)
    passwords = CountingPasswords()
    service = _service(passwords=passwords)
    _arm(identity_database, service)
    _arm(identity_database, service, email="nessuno@example.com")
    before = passwords.calls
    for password in (WRONG, PASSWORD):
        assert _attempt(identity_database, service, password=password) == "limited"
        assert _attempt(identity_database, service, password=password, email="nessuno@example.com") == "limited"
    assert passwords.calls == before


def test_blocked_attempts_are_counted_and_aggregated_not_audited_one_by_one(identity_database) -> None:
    # Closure decision 3: 5 processed failures + 1 activation event; the 20 blocked requests are aggregated in the
    # bucket (count, first/last) and summarised when the window closes (test_l3_throttle_audit.py).
    create_user(identity_database)
    service = _service()
    _arm(identity_database, service)
    assert [_attempt(identity_database, service) for _ in range(20)] == ["limited"] * 20
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.attempt_count)) == 25
        assert db.scalar(select(AuthThrottle.blocked_count)) == 20
        events = list(db.execute(
            select(AuditEvent.outcome, AuditEvent.metadata_json).where(AuditEvent.event_code == "LOGIN_FAILED")
        ))
    categories = [metadata["failure_category"] for _outcome, metadata in events]
    assert categories == ["INVALID_CREDENTIALS"] * 5
    assert all(outcome == "FAILURE" for outcome, _ in events)
    assert _count(identity_database, AuditEvent, AuditEvent.event_code == "AUTH_THROTTLE_ACTIVATED") == 1


def test_concurrent_correct_logins_during_lockout_are_all_rate_limited(identity_database) -> None:
    create_user(identity_database)
    service = _service()
    _arm(identity_database, service)
    gate = Barrier(5)

    def correct(_index: int) -> str:
        gate.wait()
        return _attempt(identity_database, service, password=PASSWORD)

    with ThreadPoolExecutor(max_workers=5) as executor:
        outcomes = list(executor.map(correct, range(5)))
    assert outcomes == ["limited"] * 5
    assert _count(identity_database, Session) == 0


def test_concurrent_wrong_attempts_never_exceed_the_budget(identity_database) -> None:
    create_user(identity_database)
    service = _service()
    gate = Barrier(10)

    def wrong(_index: int) -> str:
        gate.wait()
        return _attempt(identity_database, service)

    with ThreadPoolExecutor(max_workers=10) as executor:
        outcomes = list(executor.map(wrong, range(10)))
    assert outcomes.count("denied") == 4
    assert outcomes.count("limited") == 6
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.attempt_count)) == 10
        assert db.scalar(select(AuthThrottle.blocked_count)) == 5
    assert _count(identity_database, AuditEvent, AuditEvent.event_code == "LOGIN_FAILED") == 5
    assert _count(identity_database, AuditEvent, AuditEvent.event_code == "AUTH_THROTTLE_ACTIVATED") == 1


def test_blocked_attempt_counter_saturates_instead_of_overflowing(identity_database) -> None:
    # auth_throttles.attempt_count is SMALLINT; blocked attempts are cheap, so the counter must not overflow (500).
    create_user(identity_database)
    service = _service()
    _arm(identity_database, service)
    with identity_database.begin() as db:
        db.execute(update(AuthThrottle).values(attempt_count=32767))
    assert _attempt(identity_database, service) == "limited"
    assert _attempt(identity_database, service, password=PASSWORD) == "limited"
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.attempt_count)) == 32767


def test_stale_bucket_cleanup_skips_rows_locked_by_concurrent_logins(identity_database) -> None:
    create_user(identity_database)
    _arm(identity_database, _service(NOW - timedelta(days=2)), host=HOST_B)  # stale bucket (window ended > 1 day ago)
    with identity_database() as holder, ThreadPoolExecutor(max_workers=1) as executor:
        holder.execute(select(AuthThrottle).with_for_update())  # a concurrent login holds the stale row
        pending = executor.submit(_attempt, identity_database, _service(), host=HOST_A)
        try:
            outcome = pending.result(timeout=10)  # must not wait for the holder
        finally:
            holder.rollback()
        assert outcome == "denied"
    assert _count(identity_database, AuthThrottle) == 2
    assert _attempt(identity_database, _service(), host=HOST_A) == "denied"
    assert _count(identity_database, AuthThrottle) == 1


def test_failure_on_own_bucket_stale_for_more_than_a_day_restarts_the_window(identity_database) -> None:
    # The caller's bucket is locked before the cleanup runs: the cleanup must not delete it (StaleDataError otherwise).
    create_user(identity_database)
    _arm(identity_database, _service(NOW - timedelta(days=2)))
    assert _attempt(identity_database, _service()) == "denied"
    with identity_database() as db:
        assert db.scalar(select(AuthThrottle.attempt_count)) == 1
        assert db.scalar(select(AuthThrottle.window_end)) == NOW + timedelta(minutes=15)


def test_stale_bucket_cleanup_is_bounded_per_failure(identity_database) -> None:
    from app.v2.identity.service import THROTTLE_CLEANUP_BATCH
    with identity_database.begin() as db:
        for index in range(THROTTLE_CLEANUP_BATCH + 3):
            db.add(AuthThrottle(bucket_hash=index.to_bytes(32, "big"), attempt_count=1,
                                window_started_at=NOW - timedelta(days=3), window_end=NOW - timedelta(days=2)))
    assert _attempt(identity_database, _service(), email="nessuno@example.com") == "denied"
    assert _count(identity_database, AuthThrottle) == 3 + 1  # 3 stale rows left for the next failure + own bucket


def test_identifier_with_control_characters_is_a_counted_generic_failure(identity_database) -> None:
    # Review L3-S4: a NUL byte reached the users SELECT -> psycopg DataError -> 500 (attempt not counted, identifier logged).
    service = _service()
    outcomes = [_attempt(identity_database, service, email="l3\x00nul@example.com") for _ in range(5)]
    assert outcomes == ["denied"] * 4 + ["limited"]
    assert _attempt(identity_database, service, email="l3\x07bell@example.com") == "denied"


def test_identifier_with_control_characters_gets_the_generic_401_over_http(identity_database, runtime_settings) -> None:
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post("/api/v2/auth/login", headers=ORIGIN,
                               json={"email": "l3\u0000nul@example.com", "password": WRONG, "account_context": "PATIENT"})
    assert response.status_code == 401
    assert response.json()["code"] == "UNAUTHENTICATED"


# --- controls that must stay true ----------------------------------------------------------------------------------

def test_lockout_expires_after_fifteen_minutes_and_valid_login_resets_the_bucket(identity_database) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    _arm(identity_database, _service())
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=14, seconds=59)), password=PASSWORD) == "limited"
    later = _service(NOW + timedelta(minutes=15))
    assert _attempt(identity_database, later, password=PASSWORD) == "ok"
    assert _count(identity_database, AuthThrottle) == 0
    assert [_attempt(identity_database, later) for _ in range(4)] == ["denied"] * 4


def test_success_before_threshold_resets_the_counter(identity_database) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    service = _service()
    assert [_attempt(identity_database, service) for _ in range(4)] == ["denied"] * 4
    assert _attempt(identity_database, service, password=PASSWORD) == "ok"
    assert [_attempt(identity_database, service) for _ in range(4)] == ["denied"] * 4


def test_lockout_is_scoped_to_identifier_and_client_not_global(identity_database) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    grant_portal_link(identity_database, create_user(identity_database, email="anna.bianchi@example.com"))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    service = _service()
    _arm(identity_database, service, host=HOST_A)
    assert _attempt(identity_database, service, password=PASSWORD, host=HOST_B) == "ok"
    assert _attempt(identity_database, service, password=PASSWORD, email="anna.bianchi@example.com", host=HOST_A) == "ok"
    assert _attempt(identity_database, service, password=PASSWORD, host=HOST_A) == "limited"


def test_identifier_normalisation_shares_one_bucket(identity_database) -> None:
    create_user(identity_database)
    service = _service()
    outcomes = [_attempt(identity_database, service, email=variant) for variant in
                (EMAIL, "MARIO.ROSSI@EXAMPLE.COM", " Mario.Rossi@Example.com ", EMAIL.upper(), "mario.rossi@EXAMPLE.com")]
    assert outcomes == ["denied"] * 4 + ["limited"]
    assert _count(identity_database, AuthThrottle) == 1


def test_wrong_context_and_inactive_account_during_lockout_are_rate_limited(identity_database) -> None:
    create_user(identity_database)
    create_user(identity_database, email="sospeso@example.com", status="SUSPENDED")
    service = _service()
    _arm(identity_database, service)
    assert _attempt(identity_database, service, password=PASSWORD, context="STAFF") == "limited"
    _arm(identity_database, service, email="sospeso@example.com")
    assert _attempt(identity_database, service, password=PASSWORD, email="sospeso@example.com") == "limited"


def test_throttle_never_locks_the_account(identity_database) -> None:
    create_user(identity_database)
    service = _service()
    _arm(identity_database, service)
    [_attempt(identity_database, service) for _ in range(5)]
    with identity_database() as db:
        assert db.scalar(select(User.status).where(User.normalized_email == EMAIL)) == "ACTIVE"


def test_blocked_existing_and_unknown_accounts_get_identical_responses(
    identity_database, runtime_settings: Settings
) -> None:
    create_user(identity_database)
    body = {"password": WRONG, "account_context": "PATIENT"}
    with TestClient(identity_app(runtime_settings)) as client:
        for email in (EMAIL, "nessuno@example.com"):
            for _ in range(5):
                client.post("/api/v2/auth/login", headers=ORIGIN, json={"email": email, **body})
        blocked = [
            client.post("/api/v2/auth/login", headers={**ORIGIN, "X-Request-ID": "l3-same"},
                        json={"email": email, **{**body, "password": password}})
            for email in (EMAIL, "nessuno@example.com") for password in (WRONG, PASSWORD)
        ]
    assert {response.status_code for response in blocked} == {429}
    assert len({response.content for response in blocked}) == 1
    assert len({tuple(sorted((k, v) for k, v in response.headers.items() if k != "date")) for response in blocked}) == 1
    assert "set-cookie" not in blocked[0].headers
