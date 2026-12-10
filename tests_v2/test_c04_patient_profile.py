"""C04 D8 (C04-F36, PAT-SEC-06): the Patient's own contact update validates its input.

- the e-mail must look like an e-mail and cannot be removed by the patient (the portal invitation needs it,
  PatientService.invite);
- the phone accepts only phone characters; blank phone and address are stored as "not provided";
- a PATCH that changes nothing leaves version and ETag untouched and is audited as a read, never as an update
  (the form always sends every field; security review F1).
Synthetic data, guarded test database.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.models import AuditEvent
from tests_v2.test_patient_portal import ORIGIN, PATIENT_EMAIL, _invite_and_activate, _login, _prepare


@pytest.fixture
def patient_client(identity_database, runtime_settings):
    fixture = _prepare(identity_database)
    application = _invite_and_activate(identity_database, runtime_settings, fixture, InMemoryIdentityDelivery())
    with TestClient(application) as client:
        context = _login(client, PATIENT_EMAIL)
        yield client, context


def _patch(client, context, body):
    own = client.get("/api/v2/patients/me")
    return own, client.patch("/api/v2/patients/me", json=body,
                             headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": own.headers["etag"]})


@pytest.mark.parametrize("body, field", [
    ({"email": "not-an-email"}, "email"),
    ({"email": "two@@example.com"}, "email"),
    ({"email": ""}, "email"),
    ({"email": None}, "email"),
    ({"email": "   "}, "email"),
    ({"phone": "chiamami <b>dopo</b>"}, "phone"),
    ({"phone": "---"}, "phone"),
    # security RR SEC-03: control characters (NUL included, which PostgreSQL rejects in text) are a 422, never a 500
    ({"email": "a\u0000@example.com"}, "email"),
    ({"address": "Via Roma 1\u0000"}, "address"),
    ({"address": "Via\u001bRoma 1"}, "address"),
])
def test_invalid_own_contacts_are_rejected_field_by_field(patient_client, body, field) -> None:
    client, context = patient_client
    own, response = _patch(client, context, body)
    assert response.status_code == 422, response.text
    # the central handler (app/v2/main.py validation_error_handler) never echoes fields or input values
    assert response.json() == {"code": "VALIDATION_ERROR", "message": "Request validation failed", "details": {}}
    assert field in body
    assert client.get("/api/v2/patients/me").json()["data"]["version"] == own.json()["data"]["version"]


def test_valid_contacts_are_trimmed_and_blank_optional_fields_become_not_provided(patient_client) -> None:
    client, context = patient_client
    _, response = _patch(client, context, {"email": "  nuova.mail@example.com ", "phone": " +39 06 1234-567 ", "address": "   "})
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert (data["email"], data["phone"], data["address"]) == ("nuova.mail@example.com", "+39 06 1234-567", None)


def test_unchanged_submission_keeps_version_etag_and_audit(identity_database, patient_client) -> None:
    client, context = patient_client
    _, first = _patch(client, context, {"email": PATIENT_EMAIL, "phone": "+39 06 555", "address": "Roma"})
    assert first.status_code == 200
    with identity_database() as db:
        audits = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PATIENT_UPDATED"))
    own, same = _patch(client, context, {"email": PATIENT_EMAIL, "phone": " +39 06 555", "address": "Roma "})
    assert same.status_code == 200, same.text
    assert same.json()["data"]["version"] == own.json()["data"]["version"]
    assert same.headers["etag"] == own.headers["etag"]
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PATIENT_UPDATED")) == audits


def test_unchanged_submission_returns_the_record_as_an_audited_read(identity_database, patient_client) -> None:
    """Security review F1 (C04): the no-op PATCH still returns the whole record, so it is a sensitive read
    (docs/v2/audit-policy.md: PATIENT_RECORD_READ) and is audited as one; it is never an update."""
    client, context = patient_client
    assert _patch(client, context, {"email": PATIENT_EMAIL, "phone": "+39 06 555", "address": "Roma"})[1].status_code == 200
    own = client.get("/api/v2/patients/me")

    def counts():
        with identity_database() as db:
            return {code: db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))
                    for code in ("PATIENT_RECORD_READ", "PATIENT_UPDATED")}

    before = counts()
    same = client.patch("/api/v2/patients/me", json={"email": PATIENT_EMAIL, "phone": "+39 06 555", "address": "Roma"},
                        headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": own.headers["etag"]})
    assert same.status_code == 200, same.text
    after = counts()
    assert after["PATIENT_RECORD_READ"] == before["PATIENT_RECORD_READ"] + 1
    assert after["PATIENT_UPDATED"] == before["PATIENT_UPDATED"]


def test_unchanged_submission_with_a_stale_etag_is_still_a_precondition_failure(patient_client) -> None:
    client, context = patient_client
    own = client.get("/api/v2/patients/me")
    stale = own.headers["etag"]
    assert _patch(client, context, {"phone": "+39 06 777"})[1].status_code == 200
    response = client.patch("/api/v2/patients/me", json={"phone": "+39 06 777"},
                            headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"], "If-Match": stale})
    assert response.status_code == 412
