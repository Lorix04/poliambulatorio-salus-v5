"""C08-D OT-01: optional per-user limits on the issue of operation tokens. OFF unless configured: the thresholds are a product
decision (C08-Q1). Counted on the server in the transaction of the issue, under a per-user lock: no interleaving passes them."""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.v2.appointments.models import OperationToken
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import User
from app.v2.platform.config import Settings
from tests_v2.test_c052f_operation_tokens import _headers, _obs
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal
from tests_v2.test_patient_portal import _app

DOCTOR = "doctor.encounter@example.com"


class Ward:
    def __init__(self, factory, runtime_settings, **limits):
        self.factory = factory
        self.fixture, _doctor, encounters, _clinical, self.encounter, self.code, _allergy = start_context(factory)
        self.clock = encounters.clock
        self.app = _app(runtime_settings.model_copy(update=limits), InMemoryIdentityDelivery(), self.clock)

    def issue(self, client, headers, target=None):
        return client.post("/api/v2/operations", headers=headers, json={
            "operation": "clinical.observation.create", "target_type": "Encounter", "target_public_id": str(target or uuid4())})

    def count(self):
        with self.factory() as db:
            return db.scalar(select(func.count()).select_from(OperationToken))


def test_without_configuration_nothing_is_limited(identity_database, runtime_settings):
    assert runtime_settings.operation_tokens_max_open is None and runtime_settings.operation_tokens_max_per_hour is None
    ward = Ward(identity_database, runtime_settings)
    with TestClient(ward.app) as client:
        headers = _headers(client)
        assert [ward.issue(client, headers).status_code for _ in range(60)] == [201] * 60


def test_open_tokens_are_limited_and_settling_one_frees_a_place(identity_database, runtime_settings):
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_open=2)
    with TestClient(ward.app) as client:
        headers = _headers(client)
        used = ward.issue(client, headers, ward.encounter.public_id).json()["data"]
        other = ward.issue(client, headers).json()["data"]
        refused = ward.issue(client, headers)
        assert (refused.status_code, refused.json()["code"]) == (429, "RATE_LIMITED") and ward.count() == 2
        # What is already prepared can always be concluded, read and withdrawn.
        assert _obs(client, headers, ward.encounter, used["key"], ward.code).status_code == 201
        assert ward.issue(client, headers).status_code == 201
        assert ward.issue(client, headers).status_code == 429
        assert client.post(f"/api/v2/operations/{other['operation_id']}/cancel", headers=headers, json={}).status_code == 200
        assert ward.issue(client, headers).status_code == 201


def test_a_pending_operation_is_reported_before_the_limit(identity_database, runtime_settings):
    """The person at the limit must still learn that this very operation is already pending."""
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_open=1)
    with TestClient(ward.app) as client:
        headers = _headers(client)
        assert ward.issue(client, headers, ward.encounter.public_id).status_code == 201
        assert ward.issue(client, headers, ward.encounter.public_id).json()["code"] == "OPERATION_PENDING"


def test_the_hourly_limit_counts_every_issue_also_the_cancelled_ones(identity_database, runtime_settings):
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_per_hour=3)
    with TestClient(ward.app) as client:
        headers = _headers(client)
        for _ in range(3):
            token = ward.issue(client, headers).json()["data"]
            assert client.post(f"/api/v2/operations/{token['operation_id']}/cancel", headers=headers, json={}).status_code == 200
        assert ward.issue(client, headers).status_code == 429


def test_an_expired_token_is_not_open_and_leaves_the_hourly_window(identity_database, runtime_settings):
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_open=1, operation_tokens_max_per_hour=5)
    now = ward.clock.now()
    with identity_database.begin() as db:
        user = db.scalar(select(User.id).where(User.email == DOCTOR))
        for index in range(6):
            db.add(OperationToken(user_id=user, organization_id=ward.fixture.organization_id, operation="clinical.observation.create",
                                  target_type="Encounter", target_public_id=uuid4(), key_digest=bytes([index]) * 32, status="ISSUED",
                                  created_at=now - timedelta(hours=13), usable_until=now - timedelta(hours=1), retain_until=now + timedelta(days=29)))
    with TestClient(ward.app) as client:
        assert ward.issue(client, _headers(client)).status_code == 201


def test_one_user_never_uses_up_the_limit_of_another(identity_database, runtime_settings):
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_open=1)
    staff_principal(identity_database, ward.fixture, "NURSE", "nurse.limit@example.com")
    with TestClient(ward.app) as client:
        headers = _headers(client)
        assert [ward.issue(client, headers).status_code for _ in range(2)] == [201, 429]
    with TestClient(ward.app) as client:
        assert ward.issue(client, _headers(client, "nurse.limit@example.com")).status_code == 201


def test_concurrent_issues_on_different_targets_never_pass_the_limit(identity_database, runtime_settings):
    ward = Ward(identity_database, runtime_settings, operation_tokens_max_open=1)
    with TestClient(ward.app) as client, TestClient(ward.app) as elsewhere, ThreadPoolExecutor(max_workers=2) as pool:
        # two sessions of the same person: the requests of one session already wait for each other on the session row
        headers, others = _headers(client), _headers(elsewhere)
        with identity_database() as db, db.begin():
            db.execute(text("LOCK TABLE operation_tokens IN SHARE ROW EXCLUSIVE MODE"))     # both stop at their INSERT or behind the other
            holder = db.scalar(text("SELECT pg_backend_pid()"))
            first = pool.submit(ward.issue, client, headers)
            assert _wait_for_lock_wait(identity_database, holder)
            writer = db.scalar(text("SELECT pid FROM pg_stat_activity WHERE :h = ANY(pg_blocking_pids(pid))"), {"h": holder})
            second = pool.submit(ward.issue, elsewhere, others)
            assert _wait_for_lock_wait(identity_database, writer), "the second issue did not wait for the first one"
        assert sorted((first.result(10).status_code, second.result(10).status_code)) == [201, 429]
    assert ward.count() == 1


def _qa_limits():
    """The thresholds approved for QA (C08.1), read from the file that gives them to every instance of the application."""
    web = yaml.safe_load((Path(__file__).resolve().parents[1] / "compose.work-test.yml").read_text("utf-8"))["services"]["web"]["environment"]
    values = [re.fullmatch(r"\$\{SALUS_" + name + r":-(\d+)\}", web[name]) for name in ("OPERATION_TOKENS_MAX_OPEN", "OPERATION_TOKENS_MAX_PER_HOUR")]
    return [int(value[1]) for value in values]


def test_the_thresholds_approved_for_qa_are_configured():
    assert _qa_limits() == [50, 300]


@pytest.mark.parametrize("reached", ["open", "hour"])
def test_at_the_approved_thresholds_only_a_new_operation_stops(identity_database, runtime_settings, reached):
    """Execution, replay, reconciliation, acknowledgement and withdrawal of what was already issued keep working, on every instance."""
    max_open, max_per_hour = _qa_limits()
    limits = {"operation_tokens_max_open": max_open, "operation_tokens_max_per_hour": max_per_hour}
    ward = Ward(identity_database, runtime_settings, **limits)
    other_instance = _app(runtime_settings.model_copy(update=limits), InMemoryIdentityDelivery(), ward.clock)
    now, total = ward.clock.now(), max_open if reached == "open" else max_per_hour
    with TestClient(ward.app) as client, TestClient(other_instance) as elsewhere:
        headers, others = _headers(client), _headers(elsewhere)
        used = ward.issue(client, headers, ward.encounter.public_id).json()["data"]
        spare = ward.issue(client, headers).json()["data"]
        with identity_database.begin() as db:
            user = db.scalar(select(User.id).where(User.email == DOCTOR))
            closed = {} if reached == "open" else {"status": "CANCELLED", "cancelled_at": now}
            for index in range(total - 3):
                db.add(OperationToken(**{"user_id": user, "organization_id": ward.fixture.organization_id, "operation": "clinical.observation.create",
                                         "target_type": "Encounter", "target_public_id": uuid4(), "key_digest": index.to_bytes(32, "big"), "status": "ISSUED",
                                         "created_at": now, "usable_until": now + timedelta(hours=12), "retain_until": now + timedelta(days=30), **closed}))
        assert ward.issue(client, headers).status_code == 201, "the last place is usable"
        for session, own in ((client, headers), (elsewhere, others)):
            assert (ward.issue(session, own).status_code, ward.count()) == (429, total)
        first = _obs(elsewhere, others, ward.encounter, used["key"], ward.code)
        again = _obs(client, headers, ward.encounter, used["key"], ward.code)
        assert (first.status_code, again.status_code) == (201, 201) and again.json()["data"]["public_id"] == first.json()["data"]["public_id"]
        listed = client.get("/api/v2/operations", params={"target_public_id": str(ward.encounter.public_id)})
        assert [(item["operation_id"], item["status"]) for item in listed.json()["items"]] == [(used["operation_id"], "COMPLETED")]
        assert client.get(f"/api/v2/operations/{used['operation_id']}").json()["data"]["status"] == "COMPLETED"
        assert client.post(f"/api/v2/operations/{used['operation_id']}/acknowledge", headers=headers, json={}).status_code == 200
        assert client.post(f"/api/v2/operations/{spare['operation_id']}/cancel", headers=headers, json={}).status_code == 200
        assert ward.issue(client, headers).status_code == (201 if reached == "open" else 429)


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_a_meaningless_limit_stops_the_start(value):
    with pytest.raises(Exception, match="OPERATION_TOKENS_MAX_OPEN|operation_tokens_max_open"):
        Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+psycopg://u:p@h/salus_test", SALUS_TEST_DATABASE="1",
                 AUDIT_IP_HMAC_KEY="11" * 32, AUTH_THROTTLE_HMAC_KEY="22" * 32, OPERATION_TOKENS_MAX_OPEN=value)


def test_an_empty_variable_means_no_limit():
    settings = Settings(_env_file=None, APP_ENV="test", DATABASE_URL="postgresql+psycopg://u:p@h/salus_test", SALUS_TEST_DATABASE="1",
                        AUDIT_IP_HMAC_KEY="11" * 32, AUTH_THROTTLE_HMAC_KEY="22" * 32, OPERATION_TOKENS_MAX_OPEN="", OPERATION_TOKENS_MAX_PER_HOUR="40")
    assert (settings.operation_tokens_max_open, settings.operation_tokens_max_per_hour) == (None, 40)
