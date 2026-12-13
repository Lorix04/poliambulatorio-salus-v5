"""C06 EXT-C052F-01 gate (user's independent audit of C05.2-final): can two tabs of the SAME account obtain distinct
operation tokens for the same logical operation and write twice? Real PostgreSQL, API under the runtime role.

The client protocol (frontend/v2/js/doctor-logic.mjs createServerOperation.prepare) is: list the caller's pending
operations of the target; stop on IN_PROGRESS / NOT_RECONCILABLE / COMPLETED; cancel NOT_EXECUTED tokens of the same
operation; issue a new token. The list and the issue are two separate requests, so the server has no atomic link between
"nothing is pending" and "a new token was issued". These tests replay the interleavings deterministically (request order
is fixed by the test, no timing) and report each case of the gate separately:

  G1 same token sent by two tabs            -> one write (pinned in test_c052f_operation_tokens.py, two_tabs_same_token)
  G2 tab B lists AFTER tab A issued          -> A's unused token is cancelled by B, A's late write is refused; one write
  G3 both tabs list BEFORE either issues     -> two tokens, TWO writes: the residual window (REPRODUCED)
  G4 intentional identical new measurement   -> two writes, by design (pinned in test_c052f_operation_tokens.py)
  G5 two different authorized users          -> independent pending lists; each write is legitimate
"""
from __future__ import annotations

from fastapi.testclient import TestClient

from app.v2.clinical.models import Observation
from tests_v2.l2_support import second_doctor
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs, _setup


def _pending(client, headers, encounter, operation="clinical.observation.create"):
    response = client.get("/api/v2/operations", headers=headers, params={"target_public_id": str(encounter.public_id)})
    assert response.status_code == 200, response.text
    return [row for row in response.json()["items"] if row["operation"] == operation]


def test_g2_tab_b_after_tab_a_issued_cancels_the_unused_token_and_a_writes_nothing(identity_database, runtime_settings) -> None:
    _fixture, _encounters, encounter, code_id, _allergy, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        assert _pending(client, headers, encounter) == []                      # tab A: nothing pending
        a = _issue(client, headers, encounter)                                  # tab A: token issued, not yet sent
        listed = _pending(client, headers, encounter)                           # tab B: sees A's unused token
        assert [row["status"] for row in listed] == ["NOT_EXECUTED"]
        assert client.post(f"/api/v2/operations/{listed[0]['operation_id']}/cancel", headers=headers).status_code == 200
        b = _issue(client, headers, encounter)                                  # tab B: its own token
        assert _obs(client, headers, encounter, b["key"], code_id).status_code == 201
        late = _obs(client, headers, encounter, a["key"], code_id)              # tab A: late write with the cancelled token
        assert late.status_code == 409 and late.json()["code"] == "OPERATION_CANCELLED", late.text
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_g3_both_tabs_list_before_either_issues_and_only_one_write_happens(identity_database, runtime_settings) -> None:
    """EXT-C052F-01 CLOSED by ADR-049 Rev2. Before Rev2 (C05.2-final contract, reproduced in evidence B03) both tabs read an
    empty pending list, both obtained a token and both writes committed. Rev2: the second issue of the same account for the
    same operation and target is refused with 409 OPERATION_PENDING naming the first operation, so tab B must reconcile
    it (status, then acknowledge or cancel) and can never write a second time unknowingly."""
    _fixture, _encounters, encounter, code_id, _allergy, app = _setup(identity_database, runtime_settings)
    with TestClient(app) as client:
        headers = _headers(client)
        assert _pending(client, headers, encounter) == []                      # tab A
        assert _pending(client, headers, encounter) == []                      # tab B, same instant
        a = _issue(client, headers, encounter)
        b = client.post("/api/v2/operations", headers=headers, json={
            "operation": "clinical.observation.create", "target_type": "Encounter", "target_public_id": str(encounter.public_id)})
        assert b.status_code == 409 and b.json()["code"] == "OPERATION_PENDING"
        assert b.json()["details"] == {"operation_ids": [a["operation_id"]]}
        assert _obs(client, headers, encounter, a["key"], code_id).status_code == 201
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1


def test_g5_another_authorized_account_never_sees_or_cancels_these_tokens(identity_database, runtime_settings) -> None:
    """Pending lists are per account: another Doctor of the organization neither sees nor cancels this account's tokens,
    so a second user can never turn this user's operation into a duplicate or a refusal (writes of a second user are
    separate logical operations by definition)."""
    fixture, _encounters, encounter, code_id, _allergy, app = _setup(identity_database, runtime_settings)
    second_doctor(identity_database, fixture, email="doctor.c06.b@example.com", code="C06B", location_id=fixture.location_id)
    with TestClient(app) as first:
        h1 = _headers(first)
        a = _issue(first, h1, encounter)
    with TestClient(app) as second:
        h2 = _headers(second, "doctor.c06.b@example.com")
        assert _pending(second, h2, encounter) == []
        assert second.post(f"/api/v2/operations/{a['operation_id']}/cancel", headers=h2).status_code == 404
    with TestClient(app) as first:
        h1 = _headers(first)
        assert _obs(first, h1, encounter, a["key"], code_id).status_code == 201
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1
