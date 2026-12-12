"""C05.2 ADR-048: HTTP contract of the assertion lifecycle commands (A verify, B correct, C invalidate, D resolve).

POST /api/v2/encounters/{acting}/assertions/{kind}/{public_id}/{verification|correction|entered-in-error|resolution}
with a strong If-Match "<allergy|problem|medication>:<public_id>:<version>". Runs through the real app with the runtime
database role, so it also proves the column-level grants of migration 0026 are sufficient (and nothing more is needed).
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.clinical.models import Allergy, AssertionAssessment, Problem
from app.v2.identity.delivery import InMemoryIdentityDelivery
from tests_v2.test_clinical_record import start_context
from tests_v2.test_patient_portal import ORIGIN, _app, _login

TAG = {"allergies": "allergy", "problems": "problem", "medications": "medication"}


def _setup(factory, runtime_settings):
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(factory)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    return encounters.clock, encounter, code_id, allergy_id, app


def _doctor(client):
    context = _login(client, "doctor.encounter@example.com")
    return {**ORIGIN, "X-CSRF-Token": context["csrf_token"]}


def _path(encounter, kind, public_id, action):
    return f"/api/v2/encounters/{encounter.public_id}/assertions/{kind}/{public_id}/{action}"


def _create(client, headers, encounter, kind, body):
    response = client.post(f"/api/v2/encounters/{encounter.public_id}/{kind}", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _if_match(kind, data):
    return f'"{TAG[kind]}:{data["public_id"]}:{data["version"]}"'


def _count(factory, model):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(model))


def test_verification_requires_a_strong_if_match_and_returns_the_new_etag(identity_database, runtime_settings) -> None:
    _clock, encounter, _code, allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        allergy = _create(client, headers, encounter, "allergies", {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"})
        body = {"method_code": "PATIENT_CONFIRMATION", "outcome": "CONFIRMED"}
        path = _path(encounter, "allergies", allergy["public_id"], "verification")
        assert client.post(path, headers=headers, json=body).status_code == 428
        wrong_kind = f'"problem:{allergy["public_id"]}:1"'
        assert client.post(path, headers={**headers, "If-Match": wrong_kind}, json=body).status_code == 412
        stale = f'"allergy:{allergy["public_id"]}:7"'
        assert client.post(path, headers={**headers, "If-Match": stale}, json=body).status_code == 412
        assert _count(identity_database, AssertionAssessment) == 0
        done = client.post(path, headers={**headers, "If-Match": _if_match("allergies", allergy)}, json=body)
        assert done.status_code == 200, done.text
        data = done.json()["data"]
        assert data["target"]["verification_status"] == "CONFIRMED" and data["target"]["version"] == 2
        assert data["target"]["is_current"] is True and data["replacement"] is None
        assert done.headers["ETag"] == f'"allergy:{allergy["public_id"]}:2"'
        # decisions 4-5: provenance (recorder) stays distinct from the verification history (who, when, how)
        assert data["target"]["recorder"]["display_name"] and data["target"]["superseded_by_public_id"] is None
        history = data["target"]["history"]
        assert len(history) == 1 and history[0]["operation"] == "VERIFY" and history[0]["method_code"] == "PATIENT_CONFIRMATION"
        assert history[0]["from_verification"] == "UNCONFIRMED" and history[0]["to_verification"] == "CONFIRMED"
        assert history[0]["actor"]["display_name"] and history[0]["recorded_at"] and history[0]["reason_code"] is None
        again = client.post(path, headers={**headers, "If-Match": done.headers["ETag"]}, json=body)
        assert again.status_code == 409 and again.json()["code"] == "INVALID_STATE_TRANSITION"


def test_verification_rejects_free_text_and_unknown_methods(identity_database, runtime_settings) -> None:
    _clock, encounter, _code, allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        allergy = _create(client, headers, encounter, "allergies", {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"})
        path = _path(encounter, "allergies", allergy["public_id"], "verification")
        for body in ({"method_code": "PHONE_CALL", "outcome": "CONFIRMED"}, {"method_code": "DOCUMENT_REVIEW", "outcome": "MAYBE"},
                     {"method_code": "DOCUMENT_REVIEW", "outcome": "CONFIRMED", "note": "free text"}):
            response = client.post(path, headers={**headers, "If-Match": _if_match("allergies", allergy)}, json=body)
            assert response.status_code == 422, body
    assert _count(identity_database, AssertionAssessment) == 0


def test_correction_supersedes_and_returns_the_replacement(identity_database, runtime_settings) -> None:
    _clock, encounter, code, _allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        problem = _create(client, headers, encounter, "problems", {"clinical_code_public_id": str(code), "note": "sintetico"})
        response = client.post(_path(encounter, "problems", problem["public_id"], "correction"),
                               headers={**headers, "If-Match": _if_match("problems", problem)},
                               json={"reason_code": "TRANSCRIPTION_ERROR", "clinical_code_public_id": str(code), "note": "corretto"})
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["target"]["status"] == "SUPERSEDED" and data["target"]["is_current"] is False
        assert data["replacement"]["replaces_public_id"] == problem["public_id"] and data["replacement"]["status"] == "ACTIVE"
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(Problem)) == 2


def test_invalidation_accepts_only_the_closed_reason_list(identity_database, runtime_settings) -> None:
    _clock, encounter, _code, allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        allergy = _create(client, headers, encounter, "allergies", {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"})
        path = _path(encounter, "allergies", allergy["public_id"], "entered-in-error")
        tag = {**headers, "If-Match": _if_match("allergies", allergy)}
        assert client.post(path, headers=tag, json={"reason_code": "free text"}).status_code == 422
        done = client.post(path, headers=tag, json={"reason_code": "WRONG_PATIENT"})
        assert done.status_code == 200, done.text
        assert done.json()["data"]["target"]["status"] == "ENTERED_IN_ERROR"
    with identity_database() as db:
        assert db.scalar(select(Allergy.clinical_status)) == "ENTERED_IN_ERROR"


def test_resolution_records_the_effective_date(identity_database, runtime_settings) -> None:
    clock, encounter, code, _allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        problem = _create(client, headers, encounter, "problems", {"clinical_code_public_id": str(code)})
        path = _path(encounter, "problems", problem["public_id"], "resolution")
        tag = {**headers, "If-Match": _if_match("problems", problem)}
        future = (clock.now() + timedelta(days=1)).isoformat()
        assert client.post(path, headers=tag, json={"effective_at": future}).status_code == 422
        when = (clock.now() - timedelta(hours=1)).isoformat()
        done = client.post(path, headers=tag, json={"effective_at": when})
        assert done.status_code == 200, done.text
        assert done.json()["data"]["target"]["status"] == "RESOLVED"


@pytest.mark.parametrize("kind", ["unknown", "observations"])
def test_unknown_assertion_kinds_are_not_found(identity_database, runtime_settings, kind) -> None:
    _clock, encounter, _code, allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        allergy = _create(client, headers, encounter, "allergies", {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"})
        response = client.post(_path(encounter, kind, allergy["public_id"], "verification"),
                               headers={**headers, "If-Match": f'"allergy:{allergy["public_id"]}:1"'},
                               json={"method_code": "DOCUMENT_REVIEW", "outcome": "CONFIRMED"})
        assert response.status_code == 404
    assert _count(identity_database, AssertionAssessment) == 0


@pytest.mark.parametrize(("kind", "foreign"), [("medications", {"note": "x"}), ("problems", {"dosage_text": "1 cp"}),
                                               ("allergies", {"started_at": "2026-08-01T10:00:00+00:00"})])
def test_correction_rejects_fields_of_another_kind(identity_database, runtime_settings, kind, foreign) -> None:
    _clock, encounter, code, allergy_code, app = _setup(identity_database, runtime_settings)
    bodies = {"allergies": {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"},
              "problems": {"clinical_code_public_id": str(code)}, "medications": {"clinical_code_public_id": str(code)}}
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        row = _create(client, headers, encounter, kind, bodies[kind])
        body = {"reason_code": "TRANSCRIPTION_ERROR", **bodies[kind], **foreign}
        response = client.post(_path(encounter, kind, row["public_id"], "correction"),
                               headers={**headers, "If-Match": _if_match(kind, row)}, json=body)
        assert response.status_code == 422 and response.json()["code"] == "VALIDATION_ERROR"
    assert _count(identity_database, AssertionAssessment) == 0


def test_correction_history_links_original_and_replacement(identity_database, runtime_settings) -> None:
    _clock, encounter, code, _allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        problem = _create(client, headers, encounter, "problems", {"clinical_code_public_id": str(code)})
        response = client.post(_path(encounter, "problems", problem["public_id"], "correction"),
                               headers={**headers, "If-Match": _if_match("problems", problem)},
                               json={"reason_code": "TRANSCRIPTION_ERROR", "clinical_code_public_id": str(code)})
        data = response.json()["data"]
        assert data["target"]["superseded_by_public_id"] == data["replacement"]["public_id"]
        entry = data["target"]["history"][0]
        assert entry["operation"] == "CORRECT" and entry["reason_code"] == "TRANSCRIPTION_ERROR"
        assert entry["replacement_public_id"] == data["replacement"]["public_id"] and entry["method_code"] is None


def test_a_retry_after_a_lost_response_never_writes_twice(identity_database, runtime_settings) -> None:
    """The A-D commands are at-most-once through If-Match: a retry of a committed command gets 412, and the history
    shows the caller's own committed assessment (reconciliation, no duplicate)."""
    _clock, encounter, _code, allergy_code, app = _setup(identity_database, runtime_settings)
    with TestClient(app, base_url="https://testserver") as client:
        headers = _doctor(client)
        allergy = _create(client, headers, encounter, "allergies", {"clinical_code_public_id": str(allergy_code), "assertion": "PRESENT"})
        tag = {**headers, "If-Match": _if_match("allergies", allergy)}
        path = _path(encounter, "allergies", allergy["public_id"], "verification")
        body = {"method_code": "DOCUMENT_REVIEW", "outcome": "CONFIRMED"}
        assert client.post(path, headers=tag, json=body).status_code == 200  # response "lost" by the caller
        retry = client.post(path, headers=tag, json=body)
        assert retry.status_code == 412
        dossier = client.get(f"/api/v2/patients/{allergy_patient(identity_database)}/dossier", headers=headers)
        row = next(item for item in dossier.json()["data"]["allergies"] if item["public_id"] == allergy["public_id"])
        assert row["verification_status"] == "CONFIRMED" and len(row["history"]) == 1
    assert _count(identity_database, AssertionAssessment) == 1


def allergy_patient(factory):
    from app.v2.organization.models import Patient
    with factory() as db:
        return db.scalar(select(Patient.public_id).where(Patient.id == select(Allergy.patient_id).limit(1).scalar_subquery()))
