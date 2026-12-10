"""Lotto 3 closure (decision 3): aggregated audit of requests that were already blocked by the login throttle.

Individual events stay for processed failures (LOGIN_FAILED), successes (LOGIN_SUCCESS) and the activation of the
rate limit (AUTH_THROTTLE_ACTIVATED). Repeated blocked requests are not written one by one: the bucket keeps the count
and the first/last occurrence, and one append-only AUTH_THROTTLE_SUMMARY is written when the window is closed by a new
failure after expiry, a successful login after expiry, or the stale-bucket cleanup. Existing audit rows are never
updated. RED before the fix: only the first blocked request was audited and count/first/last were lost on reset.
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from app.v2.identity.models import AuditEvent, AuthThrottle
from tests_v2.identity_support import NOW, PASSWORD, create_user, grant_portal_link
from tests_v2.test_l3_auth_throttle import HOST_A, WRONG, _arm, _attempt, _service

SUMMARY_KEYS = {"failure_category", "blocking_layer", "bucket_ref", "blocked_count", "first_blocked_at",
                "last_blocked_at", "window_started_at", "window_end"}


def _events(identity_database, code: str):
    with identity_database() as db:
        return list(db.execute(select(AuditEvent.outcome, AuditEvent.metadata_json, AuditEvent.target_type)
                               .where(AuditEvent.event_code == code).order_by(AuditEvent.id)))


def _block(identity_database, minutes_after: list[int], **kw) -> None:
    for minutes in minutes_after:
        assert _attempt(identity_database, _service(NOW + timedelta(minutes=minutes)), **kw) == "limited"


def test_activation_is_an_individual_event_and_blocked_requests_are_aggregated(identity_database) -> None:
    create_user(identity_database)
    _arm(identity_database, _service())
    _block(identity_database, [1, 2, 7], password=PASSWORD)
    activated = _events(identity_database, "AUTH_THROTTLE_ACTIVATED")
    assert len(activated) == 1
    outcome, metadata, target = activated[0]
    assert outcome == "DENIED" and target == "User"
    assert metadata["failure_category"] == "RATE_LIMITED" and metadata["blocking_layer"] == "backend"
    assert metadata["window_end"] == (NOW + timedelta(minutes=15)).isoformat()
    assert len(metadata["bucket_ref"]) == 32
    assert [m["failure_category"] for _o, m, _t in _events(identity_database, "LOGIN_FAILED")] == ["INVALID_CREDENTIALS"] * 5
    with identity_database() as db:
        row = db.scalar(select(AuthThrottle))
        assert (row.blocked_count, row.first_blocked_at, row.last_blocked_at) == (
            3, NOW + timedelta(minutes=1), NOW + timedelta(minutes=7))
    assert _events(identity_database, "AUTH_THROTTLE_SUMMARY") == []  # window still open


def test_window_reset_by_a_new_failure_writes_the_summary_first(identity_database) -> None:
    create_user(identity_database)
    _arm(identity_database, _service())
    _block(identity_database, [1, 2, 7])
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=20))) == "denied"
    summaries = _events(identity_database, "AUTH_THROTTLE_SUMMARY")
    assert len(summaries) == 1
    outcome, metadata, _target = summaries[0]
    assert outcome == "DENIED" and set(metadata) == SUMMARY_KEYS
    assert metadata["blocked_count"] == 3
    assert metadata["first_blocked_at"] == (NOW + timedelta(minutes=1)).isoformat()
    assert metadata["last_blocked_at"] == (NOW + timedelta(minutes=7)).isoformat()
    assert metadata["window_started_at"] == NOW.isoformat()
    assert metadata["window_end"] == (NOW + timedelta(minutes=15)).isoformat()
    assert metadata["blocking_layer"] == "backend" and metadata["failure_category"] == "RATE_LIMITED"
    activation_ref = _events(identity_database, "AUTH_THROTTLE_ACTIVATED")[0][1]["bucket_ref"]
    assert metadata["bucket_ref"] == activation_ref
    with identity_database() as db:
        row = db.scalar(select(AuthThrottle))
        assert (row.attempt_count, row.blocked_count, row.first_blocked_at, row.last_blocked_at) == (1, 0, None, None)


def test_successful_login_after_expiry_writes_the_summary_before_deleting_the_bucket(identity_database) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    _arm(identity_database, _service())
    _block(identity_database, [3])
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=16)), password=PASSWORD) == "ok"
    summaries = _events(identity_database, "AUTH_THROTTLE_SUMMARY")
    assert [m["blocked_count"] for _o, m, _t in summaries] == [1]


def test_cleanup_of_a_stale_bucket_writes_its_summary(identity_database) -> None:
    create_user(identity_database)
    old = NOW - timedelta(days=2)
    _arm(identity_database, _service(old), host="198.51.100.77")
    assert _attempt(identity_database, _service(old + timedelta(minutes=2)), host="198.51.100.77") == "limited"
    assert _attempt(identity_database, _service(), email="nessuno@example.com", host=HOST_A) == "denied"  # triggers cleanup
    summaries = _events(identity_database, "AUTH_THROTTLE_SUMMARY")
    assert [m["blocked_count"] for _o, m, _t in summaries] == [1]
    assert summaries[0][1]["window_started_at"] == old.isoformat()


def test_no_summary_when_nothing_was_blocked(identity_database) -> None:
    grant_portal_link(identity_database, create_user(identity_database))  # C04.1 F34: PATIENT needs an ACTIVE portal link
    _arm(identity_database, _service())  # threshold reached, but no further blocked request
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=20)), password=PASSWORD) == "ok"
    assert _events(identity_database, "AUTH_THROTTLE_SUMMARY") == []
    assert len(_events(identity_database, "AUTH_THROTTLE_ACTIVATED")) == 1


def test_existing_audit_rows_are_never_rewritten(identity_database) -> None:
    create_user(identity_database)
    _arm(identity_database, _service())
    with identity_database() as db:
        before = [(r.id, r.event_code, r.metadata_json) for r in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    _block(identity_database, [1, 2])
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=20)), password=WRONG) == "denied"
    with identity_database() as db:
        after = [(r.id, r.event_code, r.metadata_json) for r in db.scalars(select(AuditEvent).order_by(AuditEvent.id))]
    assert after[:len(before)] == before


def test_bucket_ref_is_a_keyed_per_window_pseudonym_in_utc(identity_database) -> None:
    # Closure review F2/F6: a permanent unkeyed reference undid the daily rotation of the source address hash.
    create_user(identity_database)
    _arm(identity_database, _service())
    assert _attempt(identity_database, _service(NOW + timedelta(minutes=20))) == "denied"
    for _ in range(4):
        _attempt(identity_database, _service(NOW + timedelta(minutes=21)))
    refs = [m["bucket_ref"] for _o, m, _t in _events(identity_database, "AUTH_THROTTLE_ACTIVATED")]
    assert len(refs) == 2 and refs[0] != refs[1]
    for _o, metadata, _t in _events(identity_database, "AUTH_THROTTLE_ACTIVATED"):
        assert metadata["window_started_at"].endswith("+00:00") and metadata["window_end"].endswith("+00:00")
