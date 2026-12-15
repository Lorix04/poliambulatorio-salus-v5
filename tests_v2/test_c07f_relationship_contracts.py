"""C07 final closure (user approvals 2026-12-14): two contracts of the MANUAL LONGITUDINAL care relationship.

1. Closed list of MANUAL revocation reasons (C07_DESIGN_DECISIONS.md §2, approved list): END_OF_CARE, PATIENT_REQUEST,
   PRACTITIONER_UNAVAILABLE, CREATED_IN_ERROR, DUPLICATE_RELATIONSHIP, ADMINISTRATIVE_CORRECTION. No free text, no
   OTHER. API 422 VALIDATION_ERROR first, service backstop REASON_NOT_ALLOWED. Automatic revocations of booking,
   check-in, reschedule and other lifecycles keep their internal codes. Historical rows are never rewritten.
2. Temporal contract of creation, explicit `activation`:
   - NOW: no `valid_from` in the body; the start is the server clock read inside the creation transaction, after the
     pair's advisory lock (the browser clock is never authoritative);
   - SCHEDULED: `valid_from` required, with an explicit offset; it must be strictly later than the server clock read
     after the lock; a start that is past by then is refused (422), never turned into an immediate activation.
   Common: valid_until required, later than the start and than now, at most 365 days (absolute duration) after the start;
   [start, end) half-open; no access before the start nor from the end. Instants are stored in UTC.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.v2.clinical.care_relationships import CareRelationshipService, _longitudinal_lock_key
from app.v2.clinical.models import CareRelationship
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import CareRelationshipStartError, ReasonNotAllowedError
from app.v2.identity.models import AuditEvent
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_c07_care_relationship_rules import PATH, SITE_MANAGER, _headers, rules  # noqa: F401 (fixture)
from tests_v2.test_encounters import staff_principal
from tests_v2.test_identity_api import identity_app

REVOKE_REASONS = ["END_OF_CARE", "PATIENT_REQUEST", "PRACTITIONER_UNAVAILABLE", "CREATED_IN_ERROR",
                  "DUPLICATE_RELATIONSHIP", "ADMINISTRATIVE_CORRECTION"]


class MovableClock:
    """A test clock the test can move (boundaries, latency, a clock that advances while a lock is awaited)."""
    def __init__(self, instant):
        self.instant = instant

    def now(self):
        return self.instant


def _body(scenario, *, activation="SCHEDULED", start=None, until=None, include_start=True, reason="CONTINUITY_OF_CARE"):
    start = start if start is not None else NOW + timedelta(hours=1)
    until = until if until is not None else (start if activation == "SCHEDULED" else NOW) + timedelta(days=30)
    body = {"activation": activation, "patient_public_id": str(scenario.patient_public_id),
            "practitioner_public_id": str(scenario.practitioner_public_id),
            "location_public_id": str(scenario.location_public_id),
            "valid_until": until.isoformat() if isinstance(until, datetime) else until, "reason_code": reason}
    if include_start:
        body["valid_from"] = start.isoformat() if isinstance(start, datetime) else start
    return body


def _service(clock):
    return CareRelationshipService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))


def _manager(identity_database, scenario, email="c07f-contract-manager@example.com"):
    return replace(staff_principal(identity_database, scenario, "HEALTH_MANAGER", email), location_id=scenario.location_id)


def _create(service, db, manager, scenario, **kwargs):
    values = dict(patient_public_id=scenario.patient_public_id, practitioner_public_id=scenario.practitioner_public_id,
                  location_public_id=scenario.location_public_id, reason_code="CONTINUITY_OF_CARE")
    values.update(kwargs)
    return service.create_longitudinal(db, manager, **values)


def _row(factory, public_id):
    with factory() as db:
        return db.scalar(select(CareRelationship).where(CareRelationship.public_id == public_id))


def _rows(factory, scenario):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(CareRelationship).where(
            CareRelationship.patient_id == scenario.patient_id, CareRelationship.source == "MANUAL"))


def _created_then_revoke(client, headers, scenario, reason):
    created = client.post(PATH, json=_body(scenario), headers=headers)
    assert created.status_code == 201, created.text
    data = created.json()["data"]
    return data, client.post(f"/api/v2/care-relationships/{data['public_id']}/revoke", json=reason,
                             headers={**headers, "If-Match": f'"care-relationship:{data["public_id"]}:{data["version"]}"'})


# --- 1. closed list of manual revocation reasons --------------------------------------------------------------------

@pytest.mark.parametrize("reason", REVOKE_REASONS)
def test_each_closed_revocation_reason_is_accepted_and_audited_verbatim(rules, identity_database, runtime_settings, reason):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        data, revoked = _created_then_revoke(client, _headers(client, SITE_MANAGER), scenario, {"reason_code": reason})
    assert revoked.status_code == 200, revoked.text
    assert _row(identity_database, data["public_id"]).reason_code == reason
    with identity_database() as db:
        event = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_REVOKED")).one()
    assert event.metadata_json == {"reason_code": reason}


@pytest.mark.parametrize("payload", [
    {"reason_code": "QA_END"}, {"reason_code": "OTHER"}, {"reason_code": "end_of_care"}, {"reason_code": ""},
    {"reason_code": "Il paziente ha chiesto di cambiare medico"}, {"reason_code": "MARIO_ROSSI_RSSMRA80A01H501U"},
    {"reason_code": "END_OF_CARE" + "_X" * 30}, {"reason_code": "A" * 1000}, {"reason_code": 1}, {"reason_code": None}, {},
    {"reason_code": "END_OF_CARE", "note": "testo libero"},
])
def test_a_revocation_reason_outside_the_closed_list_is_422_and_changes_nothing(rules, identity_database, runtime_settings, payload):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        data, refused = _created_then_revoke(client, _headers(client, SITE_MANAGER), scenario, payload)
    assert refused.status_code == 422, refused.text
    assert refused.json()["code"] == "VALIDATION_ERROR"
    assert "RSSMRA" not in refused.text and "paziente" not in refused.text   # the refused value is not echoed
    row = _row(identity_database, data["public_id"])
    assert (row.status, row.version, row.reason_code) == ("ACTIVE", 1, "CONTINUITY_OF_CARE")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_REVOKED")) == 0


def test_service_backstop_refuses_a_revocation_reason_outside_the_list(rules, identity_database):
    scenario, _other = rules
    service, manager = _service(MovableClock(NOW)), _manager(identity_database, scenario)
    with identity_database() as db:
        row = _create(service, db, manager, scenario, activation="SCHEDULED", valid_from=NOW + timedelta(hours=1),
                      valid_until=NOW + timedelta(days=10))
    with identity_database() as db, pytest.raises(ReasonNotAllowedError):
        service.revoke_longitudinal(db, manager, public_id=row.public_id, expected_version=1, reason_code="QA_END")
    assert _row(identity_database, row.public_id).status == "ACTIVE"


@pytest.mark.parametrize("activation, start", [("NOW", NOW + timedelta(hours=1)), ("SCHEDULED", None), ("LATER", NOW + timedelta(hours=1))])
def test_service_backstop_refuses_a_mode_that_disagrees_with_the_start(rules, identity_database, activation, start):
    """Mutation-test follow-up (FM8): the service itself (not only the API model) refuses NOW with a client start,
    SCHEDULED without a start and an unknown mode, and creates nothing."""
    scenario, _other = rules
    service, manager = _service(MovableClock(NOW)), _manager(identity_database, scenario)
    count = lambda db: db.scalar(select(func.count()).select_from(CareRelationship))
    with identity_database() as db:
        before = count(db)
    with identity_database() as db, pytest.raises(CareRelationshipStartError):
        _create(service, db, manager, scenario, activation=activation, valid_from=start, valid_until=NOW + timedelta(days=10))
    with identity_database() as db:
        assert count(db) == before


def test_historical_revocations_keep_their_codes(rules, identity_database):
    """No rewrite of history: a legacy row revoked with a code outside the list keeps it after new revocations."""
    scenario, _other = rules
    with identity_database.begin() as db:
        legacy = CareRelationship(organization_id=scenario.organization_id, patient_id=scenario.patient_id,
                                  practitioner_id=scenario.practitioner_id, location_id=scenario.location_id, scope_level="LOCATION",
                                  source="MANUAL", scope="LONGITUDINAL", status="REVOKED", valid_from=NOW - timedelta(days=9),
                                  valid_until=NOW + timedelta(days=9), revoked_at=NOW - timedelta(days=1), reason_code="QA_END",
                                  created_by=scenario.principal.user_id, version=2, created_at=NOW, updated_at=NOW)
        db.add(legacy)
        db.flush()
        legacy_id = legacy.public_id
    service, manager = _service(MovableClock(NOW)), _manager(identity_database, scenario)
    with identity_database() as db:
        row = _create(service, db, manager, scenario, activation="NOW", valid_from=None, valid_until=NOW + timedelta(days=10))
    with identity_database() as db:
        service.revoke_longitudinal(db, manager, public_id=row.public_id, expected_version=1, reason_code="END_OF_CARE")
    assert _row(identity_database, legacy_id).reason_code == "QA_END"
    # The automatic revocations (booking cancel/reschedule, check-in rectification) keep their internal codes: they do not
    # go through revoke_longitudinal and stay covered by test_c031_check_in_rectification.py and the appointment suites.


# --- 2. NOW / SCHEDULED ---------------------------------------------------------------------------------------------

def test_now_takes_the_server_clock_and_access_is_immediate(rules, identity_database, runtime_settings):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_body(scenario, activation="NOW", include_start=False), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 201, response.text
    row = _row(identity_database, response.json()["data"]["public_id"])
    assert row.valid_from == NOW and row.valid_from.utcoffset() == timedelta(0)
    with identity_database() as db:
        assert "dossier.read" in _service(MovableClock(NOW)).effective_capabilities(db, patient_id=scenario.patient_id, practitioner_id=scenario.practitioner_id)


@pytest.mark.parametrize("body_change, field", [
    (dict(activation="NOW", include_start=True), "valid_from"),                  # NOW never takes a client start
    (dict(activation="SCHEDULED", include_start=False), "valid_from"),           # SCHEDULED needs one
    (dict(activation="LATER"), "activation"),
])
def test_mode_and_start_must_agree(rules, identity_database, runtime_settings, body_change, field):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_body(scenario, **body_change), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422, response.text
    assert _rows(identity_database, scenario) == 0


def test_a_body_without_activation_is_refused_documented_incompatibility(rules, identity_database, runtime_settings):
    scenario, _other = rules
    body = _body(scenario)
    body.pop("activation")
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=body, headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422 and _rows(identity_database, scenario) == 0


@pytest.mark.parametrize("offset, accepted", [(timedelta(seconds=-1), False), (timedelta(0), False), (timedelta(seconds=1), True)])
def test_scheduled_start_must_be_strictly_future_on_the_server_clock(rules, identity_database, runtime_settings, offset, accepted):
    """No backdating, no tolerance: a start at or before the server instant is refused, never made immediate."""
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_body(scenario, start=NOW + offset, until=NOW + timedelta(days=30)), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == (201 if accepted else 422), response.text
    if not accepted:
        assert response.json()["code"] == "VALIDATION_ERROR"
        assert _rows(identity_database, scenario) == 0


def test_a_wrong_client_clock_is_not_authoritative(rules, identity_database, runtime_settings):
    """A client two hours behind computes a start that is already past for the server: refused. NOW ignores the client."""
    scenario, _other = rules
    client_now = NOW - timedelta(hours=2)
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, SITE_MANAGER)
        late = client.post(PATH, json=_body(scenario, start=client_now + timedelta(minutes=5), until=NOW + timedelta(days=3)), headers=headers)
        now = client.post(PATH, json=_body(scenario, activation="NOW", include_start=False, until=NOW + timedelta(days=3)), headers=headers)
    assert late.status_code == 422
    assert now.status_code == 201 and _row(identity_database, now.json()["data"]["public_id"]).valid_from == NOW


def test_latency_a_start_that_becomes_past_while_the_lock_is_awaited_is_refused(rules, identity_database):
    """SCHEDULED is re-checked after the advisory lock: the clock moves past the start while the creation waits."""
    scenario, _other = rules
    clock = MovableClock(NOW)
    service, manager = _service(clock), _manager(identity_database, scenario)
    holder = identity_database()
    try:
        holder.begin()
        holder.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _longitudinal_lock_key(scenario.organization_id, scenario.patient_id, scenario.practitioner_id)})
        blocker = holder.scalar(text("SELECT pg_backend_pid()"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            def attempt():
                with identity_database() as db:
                    return _create(service, db, manager, scenario, activation="SCHEDULED", valid_from=NOW + timedelta(seconds=30),
                                   valid_until=NOW + timedelta(days=10))
            waiting = pool.submit(attempt)
            try:
                assert _wait_for_lock_wait(identity_database, blocker), "the creation did not wait on the pair lock"
                clock.instant = NOW + timedelta(seconds=31)
            finally:
                holder.rollback()
            error = waiting.exception(timeout=15)
    finally:
        holder.close()
    assert getattr(error, "code", None) == "VALIDATION_ERROR" and getattr(error, "status_code", None) == 422
    assert _rows(identity_database, scenario) == 0


def test_now_uses_the_instant_read_after_the_lock(rules, identity_database):
    scenario, _other = rules
    clock = MovableClock(NOW)
    service, manager = _service(clock), _manager(identity_database, scenario)
    holder = identity_database()
    try:
        holder.begin()
        holder.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _longitudinal_lock_key(scenario.organization_id, scenario.patient_id, scenario.practitioner_id)})
        blocker = holder.scalar(text("SELECT pg_backend_pid()"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            def attempt():
                with identity_database() as db:
                    return _create(service, db, manager, scenario, activation="NOW", valid_from=None, valid_until=NOW + timedelta(days=10))
            waiting = pool.submit(attempt)
            try:
                assert _wait_for_lock_wait(identity_database, blocker)
                clock.instant = NOW + timedelta(minutes=2)
            finally:
                holder.rollback()
            created = waiting.result(timeout=15)
    finally:
        holder.close()
    assert _row(identity_database, created.public_id).valid_from == NOW + timedelta(minutes=2)


def test_day_and_year_change_are_stored_as_the_exact_utc_instant(rules, identity_database):
    scenario, _other = rules
    server_now = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)                  # 22:00 in Rome
    service, manager = _service(MovableClock(server_now)), _manager(identity_database, scenario)
    start = datetime.fromisoformat("2026-12-31T23:30:00+01:00")                         # 22:30Z, same civil day in Rome
    until = datetime.fromisoformat("2027-01-01T00:30:00+01:00")                         # next civil day and year
    with identity_database() as db:
        row = _create(service, db, manager, scenario, activation="SCHEDULED", valid_from=start, valid_until=until)
    stored = _row(identity_database, row.public_id)
    assert stored.valid_from == datetime(2026, 12, 31, 22, 30, tzinfo=timezone.utc)
    assert stored.valid_until == datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("value, instant", [
    ("2026-10-25T02:30:00+02:00", datetime(2026, 10, 25, 0, 30, tzinfo=timezone.utc)),   # ambiguous wall time, first
    ("2026-10-25T02:30:00+01:00", datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc)),   # ambiguous wall time, second
    ("2027-03-28T03:30:00+02:00", datetime(2027, 3, 28, 1, 30, tzinfo=timezone.utc)),    # just after the spring gap
])
def test_dst_wall_times_need_an_explicit_offset_and_keep_their_instant(rules, identity_database, runtime_settings, value, instant):
    scenario, _other = rules
    clock = MovableClock(datetime(2026, 10, 1, tzinfo=timezone.utc))
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        response = client.post(PATH, json=_body(scenario, start=value, until=(instant + timedelta(days=5)).isoformat()), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 201, response.text
    assert _row(identity_database, response.json()["data"]["public_id"]).valid_from == instant


@pytest.mark.parametrize("value", ["2026-10-25T02:30:00", "2027-03-28T02:30:00", "2026-11-02"])
def test_a_wall_time_without_offset_is_never_interpreted(rules, identity_database, runtime_settings, value):
    """Ambiguous (25 Oct 02:30) or nonexistent (28 Mar 02:30) Rome wall times, or a bare date: 422, no guess."""
    scenario, _other = rules
    clock = MovableClock(datetime(2026, 10, 1, tzinfo=timezone.utc))
    with TestClient(identity_app(runtime_settings, clock=clock)) as client:
        response = client.post(PATH, json=_body(scenario, start=value, until="2027-04-30T10:00:00+02:00"), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422 and _rows(identity_database, scenario) == 0


@pytest.mark.parametrize("activation, extra, accepted", [
    ("SCHEDULED", timedelta(0), True), ("SCHEDULED", timedelta(seconds=1), False),
    ("NOW", timedelta(0), True), ("NOW", timedelta(seconds=1), False),
])
def test_exact_365_day_limit_for_both_modes(rules, identity_database, runtime_settings, activation, extra, accepted):
    scenario, _other = rules
    start = NOW + timedelta(hours=1) if activation == "SCHEDULED" else NOW
    body = _body(scenario, activation=activation, start=start, include_start=activation == "SCHEDULED",
                 until=start + timedelta(days=365) + extra)
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=body, headers=_headers(client, SITE_MANAGER))
    assert response.status_code == (201 if accepted else 422), response.text


def test_the_365_day_limit_is_an_absolute_duration_across_dst(rules, identity_database):
    scenario, _other = rules
    service, manager = _service(MovableClock(datetime(2026, 12, 1, tzinfo=timezone.utc))), _manager(identity_database, scenario)
    start = datetime.fromisoformat("2026-12-10T09:00:00+01:00")
    with identity_database() as db:
        row = _create(service, db, manager, scenario, activation="SCHEDULED", valid_from=start, valid_until=start + timedelta(days=365))
    stored = _row(identity_database, row.public_id)
    assert stored.valid_until - stored.valid_from == timedelta(days=365)


@pytest.mark.parametrize("until_offset", [timedelta(0), timedelta(seconds=-1)])
def test_now_needs_an_end_in_the_future(rules, identity_database, runtime_settings, until_offset):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        response = client.post(PATH, json=_body(scenario, activation="NOW", include_start=False, until=NOW + until_offset), headers=_headers(client, SITE_MANAGER))
    assert response.status_code == 422 and _rows(identity_database, scenario) == 0


def test_no_early_access_and_no_access_from_the_end_half_open_interval(rules, identity_database):
    scenario, _other = rules
    start, until = NOW + timedelta(hours=1), NOW + timedelta(days=2)
    service, manager = _service(MovableClock(NOW)), _manager(identity_database, scenario)
    with identity_database() as db:
        _create(service, db, manager, scenario, activation="SCHEDULED", valid_from=start, valid_until=until)

    def caps(instant):
        with identity_database() as db:
            return _service(MovableClock(instant)).effective_capabilities(db, patient_id=scenario.patient_id, practitioner_id=scenario.practitioner_id)
    assert "dossier.read" not in caps(start - timedelta(seconds=1))
    assert "dossier.read" in caps(start)
    assert "dossier.read" in caps(until - timedelta(seconds=1))
    assert "dossier.read" not in caps(until)


def test_now_overlapping_a_scheduled_relationship_is_a_duplicate(rules, identity_database, runtime_settings):
    scenario, _other = rules
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, SITE_MANAGER)
        scheduled = client.post(PATH, json=_body(scenario, start=NOW + timedelta(days=1), until=NOW + timedelta(days=5)), headers=headers)
        now = client.post(PATH, json=_body(scenario, activation="NOW", include_start=False, until=NOW + timedelta(days=2)), headers=headers)
        before = client.post(PATH, json=_body(scenario, activation="NOW", include_start=False, until=NOW + timedelta(days=1)), headers=headers)
    assert scheduled.status_code == 201 and now.status_code == 409 and now.json()["code"] == "CARE_RELATIONSHIP_CONFLICT"
    assert before.status_code == 201                                                     # [NOW, +1d) touches [+1d, +5d): adjacent
