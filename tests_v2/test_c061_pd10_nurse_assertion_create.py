"""C06.1 EXT-C06-02 / PD-10 (user decision 2026-12-12): creating allergies, problems and medications is restricted to the
DOCTOR, pending an explicitly validated clinical policy. The API paths require `observation.create`, which the Nurse keeps
(vital signs); refusing the token issuance (ADR-049 Rev2) did not refuse the direct write. Real HTTP requests on the
sandbox PostgreSQL under the runtime role: the three kinds, a Nurse with VITAL_SIGNS and with CLINICAL_RECORD, without a
key, with a legacy key and with an observation token, and the Doctor as positive control.

Expected after the fix: 403 FORBIDDEN for the Nurse before any key or token is resolved (no existence oracle: the same
answer for an existing, a foreign and a nonexistent encounter), no row written, the observation token untouched and
still usable for an observation, exactly one ACCESS_DENIED audit event per refused request (C06.1 BQ-08), and the
Doctor unchanged (201). Nothing earlier is invalidated or deleted; observation.create stays with the Nurse.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.appointments.models import OperationToken
from app.v2.identity.models import AuditEvent
from app.v2.clinical.models import Allergy, MedicationStatement, Observation, Problem
from app.v2.identity.delivery import InMemoryIdentityDelivery
from app.v2.identity.errors import ForbiddenError
from app.v2.organization.models import StaffMember
from tests_v2.test_c052f_operation_tokens import _count, _headers, _issue, _obs
from tests_v2.test_c06_nurse_participation_races import _context, _state, _writes
from tests_v2.test_clinical_record import start_context
from tests_v2.test_encounters import staff_principal
from tests_v2.test_patient_portal import _app

KINDS = {
    "allergies": (Allergy, lambda allergy_id, code_id: {"clinical_code_public_id": str(allergy_id), "assertion": "PRESENT", "clinical_status": "ACTIVE"}),
    "problems": (Problem, lambda allergy_id, code_id: {"clinical_code_public_id": str(code_id), "note": "sintetico", "status": "ACTIVE"}),
    "medications": (MedicationStatement, lambda allergy_id, code_id: {"clinical_code_public_id": str(code_id), "dosage_text": "1 cp", "status": "ACTIVE"}),
}
OPERATION = {"allergies": "clinical.allergy.create", "problems": "clinical.problem.create", "medications": "clinical.medication.create"}


def _setup(factory, runtime_settings, scope):
    fixture, doctor, encounters, clinical, encounter, code_id, allergy_id = start_context(factory)
    nurse = staff_principal(factory, fixture, "NURSE", "nurse.pd10@example.com")
    with factory() as db:
        staff_public_id = db.scalar(select(StaffMember.public_id).where(StaffMember.user_id == nurse.user_id))
    with factory() as db:
        clinical.assign_nurse(db, doctor, encounter_public_id=encounter.public_id, staff_public_id=staff_public_id, task_scope=scope, request_id=None)
    app = _app(runtime_settings, InMemoryIdentityDelivery(), encounters.clock)
    return encounter, code_id, allergy_id, app


def _denials(factory, permission_code=None):
    with factory() as db:
        rows = db.execute(select(AuditEvent.metadata_json, AuditEvent.target_type, AuditEvent.target_public_id, AuditEvent.active_role_code)
                          .where(AuditEvent.event_code == "ACCESS_DENIED")).all()
    return [row for row in rows if permission_code is None or row.metadata_json.get("permission_code") == permission_code]


def _post(client, headers, encounter_id, kind, body, key=None):
    extra = {"Idempotency-Key": key} if key else {}
    return client.post(f"/api/v2/encounters/{encounter_id}/{kind}", headers={**headers, **extra}, json=body)


@pytest.mark.parametrize("scope", ["VITAL_SIGNS", "CLINICAL_RECORD"])
@pytest.mark.parametrize("kind", list(KINDS))
def test_nurse_cannot_create_assertions_over_http_with_any_key(identity_database, runtime_settings, scope, kind):
    encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings, scope)
    model, body = KINDS[kind]
    payload = body(allergy_id, code_id)
    before = _count(identity_database, model, encounter_id=encounter.id)
    with TestClient(app) as client:
        headers = _headers(client, "nurse.pd10@example.com")
        observation_token = _issue(client, headers, encounter)                  # the Nurse's own, legitimate token
        answers = {
            "no key": _post(client, headers, encounter.public_id, kind, payload),
            "legacy key": _post(client, headers, encounter.public_id, kind, payload, key=f"c061-pd10-legacy-{uuid.uuid4().hex}"),
            "observation token": _post(client, headers, encounter.public_id, kind, payload, key=observation_token["key"]),
        }
        # the misused observation token was never consumed: it still records the observation it was issued for
        still_usable = _obs(client, headers, encounter, observation_token["key"], code_id)
    assert {name: r.status_code for name, r in answers.items()} == {name: 403 for name in answers}, {n: r.text for n, r in answers.items()}
    assert all(r.json()["code"] == "FORBIDDEN" for r in answers.values())
    assert _count(identity_database, model, encounter_id=encounter.id) == before
    assert still_usable.status_code == 201, still_usable.text
    assert _count(identity_database, Observation, encounter_id=encounter.id) == 1
    denials = _denials(identity_database, "clinical.assertion.create")
    assert len(denials) == 3                                                       # one per refused request, no duplicate
    assert all(d.target_type == "Encounter" and d.target_public_id == encounter.public_id and d.active_role_code == "NURSE" for d in denials)


@pytest.mark.parametrize("kind", list(KINDS))
def test_nurse_refusal_is_the_same_for_a_nonexistent_encounter(identity_database, runtime_settings, kind):
    encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings, "CLINICAL_RECORD")
    _model, body = KINDS[kind]
    missing = uuid.uuid4()
    with TestClient(app) as client:
        headers = _headers(client, "nurse.pd10@example.com")
        real = _post(client, headers, encounter.public_id, kind, body(allergy_id, code_id))
        unknown = _post(client, headers, missing, kind, body(allergy_id, code_id))
    assert real.status_code == unknown.status_code == 403
    assert real.json() == unknown.json()                       # no existence oracle
    denied = {d.target_public_id for d in _denials(identity_database, "clinical.assertion.create")}
    assert denied == {encounter.public_id, missing}                               # the requested identifier only


@pytest.mark.parametrize("kind", list(KINDS))
def test_doctor_still_creates_every_assertion_kind(identity_database, runtime_settings, kind):
    encounter, code_id, allergy_id, app = _setup(identity_database, runtime_settings, "CLINICAL_RECORD")
    model, body = KINDS[kind]
    with TestClient(app) as client:
        headers = _headers(client, "doctor.encounter@example.com")
        token = _issue(client, headers, encounter, operation=OPERATION[kind])
        created = _post(client, headers, encounter.public_id, kind, body(allergy_id, code_id), key=token["key"])
    assert created.status_code == 201, created.text
    assert _count(identity_database, model, encounter_id=encounter.id) == 1
    assert _denials(identity_database) == []


def test_nurse_keeps_observation_create(identity_database, runtime_settings):
    encounter, code_id, _allergy_id, app = _setup(identity_database, runtime_settings, "VITAL_SIGNS")
    with TestClient(app) as client:
        headers = _headers(client, "nurse.pd10@example.com")
        token = _issue(client, headers, encounter)
        assert _obs(client, headers, encounter, token["key"], code_id).status_code == 201
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(OperationToken).where(OperationToken.status == "CONSUMED")) == 1
    assert _denials(identity_database) == []


def test_service_level_nurse_assertion_creation_is_forbidden_and_audited_once(identity_database):
    """The former Nurse WRITES case "allergy_create" (C06 races, AUTH-01, PD-02a): now refused by role in the service, in the
    same context in which it used to succeed, with nothing written and one ACCESS_DENIED event."""
    c = _context(identity_database)
    before = _state(identity_database, c)
    with identity_database() as db, pytest.raises(ForbiddenError):
        _writes(c)["allergy_create"](db)
    assert _state(identity_database, c) == before
    assert len(_denials(identity_database, "clinical.assertion.create")) == 1
