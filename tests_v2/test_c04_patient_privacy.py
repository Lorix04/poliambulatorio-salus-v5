"""C04 D9: consent history for the Patient (current / superseded, C031-BL-P2) and server-side pagination of the
Reception consent history (PD-11, differential review DR-01). Synthetic data, guarded test database."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests_v2.test_c031_consents import Consents
from tests_v2.identity_support import NOW
from tests_v2.test_privacy_core import scoped_principal
from app.v2.patients.models import PatientAccountLink


def _patient(c: Consents):
    patient = scoped_principal(c.factory, c.fixture, "PATIENT", {"privacy.read.own"})
    with c.factory.begin() as db:
        db.add(PatientAccountLink(patient_id=c.fixture.patient_id, user_id=patient.user_id, status="ACTIVE",
                                  created_at=NOW, created_by=c.reception.user_id, activated_at=NOW))
    return patient


def _own(c: Consents, patient, page=1, page_size=25):
    with c.factory() as db:
        return c.privacy.consent_history(db, patient, page=page, page_size=page_size)


def test_patient_history_marks_the_current_record_and_the_corrected_one(identity_database) -> None:
    c = Consents(identity_database)
    patient = _patient(c)
    care = c.record("CARE_DELIVERY", "GRANTED")
    granted = c.record("REMINDERS", "GRANTED")
    withdrawn = c.record("REMINDERS", "WITHDRAWN", reason="PATIENT_REQUEST")
    wrong = c.record("MARKETING_TEST", "GRANTED")
    fixed = c.record("MARKETING_TEST", "WITHDRAWN", correction_of=wrong.public_id, reason="DATA_ENTRY_ERROR")
    items, total = _own(c, patient)
    assert total == 5
    state = {item["public_id"]: (item["current"], item["superseded"]) for item in items}
    assert state == {
        str(care.public_id): (True, False),
        str(granted.public_id): (False, False),        # replaced by a later decision, not corrected
        str(withdrawn.public_id): (True, False),
        str(wrong.public_id): (False, True),           # corrected
        str(fixed.public_id): (True, False),
    }


def test_patient_current_state_is_computed_over_all_records_not_the_page(identity_database) -> None:
    c = Consents(identity_database)
    patient = _patient(c)
    older = c.record("REMINDERS", "GRANTED")
    c.record("REMINDERS", "WITHDRAWN", reason="PATIENT_REQUEST")
    items, total = _own(c, patient, page=2, page_size=1)      # only the older record on this page
    assert total == 2 and [(i["public_id"], i["current"]) for i in items] == [(str(older.public_id), False)]


def test_reception_history_is_paginated_server_side_and_current_covers_every_record(identity_database) -> None:
    c = Consents(identity_database)
    first = c.record("CARE_DELIVERY", "GRANTED")
    for index in range(29):
        c.record("REMINDERS", "GRANTED" if index % 2 else "WITHDRAWN", reason=None if index % 2 else "PATIENT_REQUEST")
    with c.factory() as db:
        view = c.privacy.patient_consents(db, c.reception, patient_public_id=c.fixture.patient_public_id,
                                          history_page=3, history_page_size=10)
    assert view["history_total"] == 30 and (view["history_page"], view["history_page_size"]) == (3, 10)
    assert len(view["history"]) == 10 and view["history"][-1]["public_id"] == str(first.public_id)   # oldest last
    # the current state still sees the oldest record, which is not on the first pages
    assert {p["purpose_code"] for p in view["current"]} == {"CARE_DELIVERY", "REMINDERS"}
    with c.factory() as db:
        default = c.privacy.patient_consents(db, c.reception, patient_public_id=c.fixture.patient_public_id)
    assert len(default["history"]) == 25 and default["history_page"] == 1


def test_http_consent_pagination_contract(identity_database, runtime_settings) -> None:
    from tests_v2.test_f32_projections import application, login
    from app.v2.identity.models import User
    c = Consents(identity_database)
    patient = _patient(c)
    for decision in ("GRANTED", "WITHDRAWN"):
        c.record("REMINDERS", decision, reason="PATIENT_REQUEST" if decision == "WITHDRAWN" else None)
    with identity_database() as db:
        reception_email = db.get(User, c.reception.user_id).email
        patient_email = db.get(User, patient.user_id).email
    url = f"/api/v2/patients/{c.fixture.patient_public_id}/consents"
    with TestClient(application(runtime_settings)) as client:
        login(client, reception_email)
        page = client.get(url, params={"history_page": 2, "history_page_size": 1})
        assert page.status_code == 200, page.text
        data = page.json()["data"]
        assert (len(data["history"]), data["history_total"], data["history_page"]) == (1, 2, 2)
        assert client.get(url, params={"history_page_size": 101}).status_code == 422
        assert client.get(url, params={"history_page": 0}).status_code == 422
        # security RR SEC-04: an absurd page is a 422, not an OFFSET overflow in the database (500)
        assert client.get(url, params={"history_page": 100_001}).status_code == 422
        assert client.get(url, params={"history_page": 10**19}).status_code == 422
    with TestClient(application(runtime_settings)) as client:
        login(client, patient_email, context="PATIENT")
        own = client.get("/api/v2/patients/me/consents")
        assert own.status_code == 200
        assert {(i["decision"], i["current"], i["superseded"]) for i in own.json()["items"]} == {
            ("WITHDRAWN", True, False), ("GRANTED", False, False)}


def test_reads_before_a_rectification_stay_in_the_patient_access_log(identity_database) -> None:
    """C04-REQ-ADR044-READS (characterization): dossier reads made while a check-in was mistaken are never hidden."""
    from app.v2.privacy.service import PrivacyService
    from app.v2.identity.audit import AuditWriter
    from app.v2.shared.clock import FrozenClock
    from tests_v2.identity_support import AUDIT_HMAC_KEY
    from tests_v2.test_c031_check_in_rectification import World
    world = World(identity_database)
    appointment, encounter = world.check_in()
    with identity_database() as db:
        world.encounters.read(db, world.doctor, encounter.public_id, request_id=None)
    world.rectify(appointment)
    patient = scoped_principal(identity_database, world.fixture, "PATIENT", {"privacy.read.own"})
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=world.fixture.patient_id, user_id=patient.user_id, status="ACTIVE",
                                  created_at=NOW, created_by=world.fixture.principal.user_id, activated_at=NOW))
    privacy = PrivacyService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with identity_database() as db:
        items, total = privacy.access_log(db, patient, page=1, page_size=25)
    assert ("DOSSIER_READ", "DOCTOR") in {(item["event_code"], item["actor_role"]) for item in items}
    assert total == len(items)
