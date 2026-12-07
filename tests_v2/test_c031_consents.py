"""C03.1 F34: administrative consents for Reception, limited to what the policy determines.

Security review R02: C1 (Reception records only IN_PERSON/PHONE; PORTAL is the Patient's own channel), C3 (current state
per purpose; organization scope; no operator identity; one CONSENT_HISTORY_READ per read). The pre-existing correction
contract is kept (tests_v2/test_consent_corrections.py): any record can be corrected once (a replay is 409
RESOURCE_CONFLICT from uq_consent_single_correction); a correction takes the place of the record it corrects, so
correcting an older record never overrides a newer decision.
Synthetic data, guarded test database.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.v2.identity.errors import ForbiddenError, InvalidStateError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import Organization, Patient
from app.v2.privacy.models import ConsentRecord
from app.v2.privacy.service import PrivacyService
from app.v2.identity.audit import AuditWriter
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_privacy_core import published_notice, scoped_principal


class SteppingClock:
    """Each record gets a distinct, increasing recorded_at."""

    def __init__(self) -> None:
        self.instant = NOW

    def now(self):
        self.instant += timedelta(minutes=1)
        return self.instant


class Consents:
    def __init__(self, factory) -> None:
        self.factory = factory
        self.fixture = build_scheduling_fixture(factory)
        manager = scoped_principal(factory, self.fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
        self.reception = scoped_principal(factory, self.fixture, "RECEPTION", {"privacy.consent.collect"})
        self.notice = published_notice(factory, self.fixture, manager)
        clock = SteppingClock()
        self.privacy = PrivacyService(clock, AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))

    def record(self, purpose, decision, *, channel="IN_PERSON", correction_of=None, reason=None, principal=None):
        with self.factory() as db:
            return self.privacy.record_consent(
                db, principal or self.reception, patient_public_id=self.fixture.patient_public_id,
                notice_public_id=self.notice.public_id, purpose_code=purpose, decision=decision,
                collection_channel=channel, correction_of=correction_of, reason_code=reason)

    def read(self, principal=None, patient_public_id=None):
        with self.factory() as db:
            return self.privacy.patient_consents(db, principal or self.reception,
                                                 patient_public_id=patient_public_id or self.fixture.patient_public_id)


def test_current_state_per_purpose_follows_the_latest_record_and_history_is_complete(identity_database) -> None:
    c = Consents(identity_database)
    c.record("CARE_DELIVERY", "GRANTED")
    c.record("REMINDERS", "GRANTED", channel="PHONE")
    c.record("REMINDERS", "WITHDRAWN", reason="PATIENT_REQUEST")
    view = c.read()
    assert [(p["purpose_code"], p["decision"], p["collection_channel"], p["notice_version"]) for p in view["current"]] == [
        ("CARE_DELIVERY", "GRANTED", "IN_PERSON", "2026.1"), ("REMINDERS", "WITHDRAWN", "IN_PERSON", "2026.1")]
    assert [h["decision"] for h in view["history"]] == ["WITHDRAWN", "GRANTED", "GRANTED"]  # newest first
    assert view["history_total"] == 3
    fields = {"public_id", "notice_version", "status", "decision", "purpose_code", "collection_channel", "reason_code",
              "recorded_at", "superseded"}
    assert set(view["history"][0]) == fields and "actor_user_id" not in str(view)


def test_a_correction_replaces_the_current_state_and_the_corrected_record_is_marked(identity_database) -> None:
    c = Consents(identity_database)
    wrong = c.record("REMINDERS", "GRANTED")
    fixed = c.record("REMINDERS", "WITHDRAWN", correction_of=wrong.public_id, reason="DATA_ENTRY_ERROR")
    view = c.read()
    assert [(p["purpose_code"], p["decision"], p["status"]) for p in view["current"]] == [("REMINDERS", "WITHDRAWN", "CORRECTED")]
    by_id = {h["public_id"]: h for h in view["history"]}
    assert by_id[str(wrong.public_id)]["superseded"] is True and by_id[str(fixed.public_id)]["superseded"] is False


def test_a_second_correction_of_the_same_record_is_refused_by_the_single_correction_constraint(identity_database) -> None:
    # HTTP mapping (409 RESOURCE_CONFLICT) is pinned by test_consent_corrections.test_reception_corrects_once_with_runtime_role.
    c = Consents(identity_database)
    wrong = c.record("REMINDERS", "GRANTED")
    c.record("REMINDERS", "WITHDRAWN", correction_of=wrong.public_id, reason="DATA_ENTRY_ERROR")
    with pytest.raises(IntegrityError, match="uq_consent_single_correction"):
        c.record("REMINDERS", "GRANTED", correction_of=wrong.public_id, reason="DATA_ENTRY_ERROR")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ConsentRecord)) == 2


def test_correcting_an_older_record_never_overrides_a_newer_decision(identity_database) -> None:
    c = Consents(identity_database)
    old = c.record("REMINDERS", "GRANTED")
    newer = c.record("REMINDERS", "WITHDRAWN", reason="PATIENT_REQUEST")
    fix = c.record("REMINDERS", "WITHDRAWN", correction_of=old.public_id, reason="DATA_ENTRY_ERROR")
    view = c.read()
    assert [(p["public_id"], p["decision"]) for p in view["current"]] == [(str(newer.public_id), "WITHDRAWN")]
    by_id = {h["public_id"]: h["superseded"] for h in view["history"]}
    assert by_id == {str(old.public_id): True, str(newer.public_id): False, str(fix.public_id): False}


def test_correcting_the_latest_record_of_a_chain_replaces_the_current_state(identity_database) -> None:
    c = Consents(identity_database)
    c.record("REMINDERS", "GRANTED")
    latest = c.record("REMINDERS", "GRANTED", channel="PHONE")
    first_fix = c.record("REMINDERS", "WITHDRAWN", correction_of=latest.public_id, reason="DATA_ENTRY_ERROR")
    second_fix = c.record("REMINDERS", "GRANTED", correction_of=first_fix.public_id, reason="DATA_ENTRY_ERROR")
    assert [p["public_id"] for p in c.read()["current"]] == [str(second_fix.public_id)]


def test_reception_cannot_record_the_portal_channel(identity_database) -> None:
    c = Consents(identity_database)
    with pytest.raises(InvalidStateError):
        c.record("REMINDERS", "GRANTED", channel="PORTAL")
    with identity_database() as db:
        assert db.scalar(select(func.count()).select_from(ConsentRecord)) == 0


def test_read_is_reception_only_organization_scoped_and_audited_once(identity_database) -> None:
    c = Consents(identity_database)
    c.record("CARE_DELIVERY", "GRANTED")
    for role in ("DOCTOR", "NURSE", "HEALTH_MANAGER", "AUDITOR", "PATIENT"):
        with pytest.raises(ForbiddenError):
            c.read(principal=scoped_principal(identity_database, c.fixture, role, {"privacy.consent.collect"}))
    with identity_database.begin() as db:
        other = Organization(code="SALUS-OTHER-C", name="Altra", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other)
        db.flush()
        foreign_patient = Patient(organization_id=other.id, first_name="Luigia", last_name="Verdi",
                                  date_of_birth=date(1985, 5, 6), status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(foreign_patient)
        db.flush()
        foreign_public_id = foreign_patient.public_id
    with pytest.raises(ResourceNotFoundError):
        c.read(patient_public_id=foreign_public_id)
    before = _reads(identity_database)
    c.read()
    assert _reads(identity_database) == before + 1


def test_current_state_does_not_depend_on_the_order_of_the_records() -> None:
    from types import SimpleNamespace
    at = lambda minute: NOW + timedelta(minutes=minute)  # noqa: E731
    root = SimpleNamespace(id=1, purpose_code="R", supersedes_id=None, recorded_at=at(1))
    newer = SimpleNamespace(id=2, purpose_code="R", supersedes_id=None, recorded_at=at(2))
    fix_newer = SimpleNamespace(id=3, purpose_code="R", supersedes_id=2, recorded_at=at(3))
    fix_root = SimpleNamespace(id=4, purpose_code="R", supersedes_id=1, recorded_at=at(4))
    records = [root, newer, fix_newer, fix_root]
    for ordered in (records, list(reversed(records))):
        assert PrivacyService._current_ids(ordered) == {"R": 3}
    # Security review SEC-C031-03: a clock step back gives the correction an earlier recorded_at than the record it
    # corrects; the correction still wins inside its chain.
    skewed = SimpleNamespace(id=5, purpose_code="R", supersedes_id=3, recorded_at=at(0))
    for ordered in (records + [skewed], list(reversed(records + [skewed]))):
        assert PrivacyService._current_ids(ordered) == {"R": 5}


def _reads(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CONSENT_HISTORY_READ"))


def test_http_consent_contract(identity_database, runtime_settings) -> None:
    from tests_v2.test_f32_projections import ORIGIN, application, login
    c = Consents(identity_database)
    c.record("CARE_DELIVERY", "GRANTED")
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        context = login(client, "reception.scheduling@example.com")
        path = f"/api/v2/patients/{c.fixture.patient_public_id}/consents"
        read = client.get(path)
        assert read.status_code == 200 and [p["purpose_code"] for p in read.json()["data"]["current"]] == ["CARE_DELIVERY"]
        portal = client.post(path, json={"notice_public_id": str(c.notice.public_id), "purpose_code": "REMINDERS",
                                         "decision": "GRANTED", "collection_channel": "PORTAL"},
                             headers={**ORIGIN, "X-CSRF-Token": context["csrf_token"]})
        assert portal.status_code == 422


def test_patient_own_consents_route_is_not_shadowed_by_the_staff_route(identity_database, runtime_settings) -> None:
    from app.v2.identity.models import User, UserRole
    from app.v2.patients.models import PatientAccountLink
    from tests_v2.identity_support import create_user
    from tests_v2.test_f32_projections import application, login
    c = Consents(identity_database)
    c.record("CARE_DELIVERY", "GRANTED")
    patient_user = create_user(identity_database, email="consents.patient@example.com", roles=("PATIENT",))
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == patient_user)).organization_id = c.fixture.organization_id
        db.add(PatientAccountLink(patient_id=c.fixture.patient_id, user_id=patient_user, status="ACTIVE", created_at=NOW,
                                  created_by=c.reception.user_id, activated_at=NOW))
        assert db.get(User, patient_user) is not None
    with TestClient(application(runtime_settings, FrozenClock(NOW))) as client:
        login(client, "consents.patient@example.com", context="PATIENT")
        own = client.get("/api/v2/patients/me/consents")
        assert own.status_code == 200 and own.json()["total"] == 1
        assert client.get(f"/api/v2/patients/{c.fixture.patient_public_id}/consents").status_code == 403


def test_openapi_does_not_advertise_the_portal_channel_to_staff(runtime_settings) -> None:
    # Independent review C031-R3: the staff consent input admits only IN_PERSON and PHONE at the schema level, so the
    # published contract and the 422 agree (PORTAL is the Patient's own channel).
    from tests_v2.test_f32_projections import application
    schema = application(runtime_settings, FrozenClock(NOW)).openapi()["components"]["schemas"]["ConsentInput"]
    pattern = schema["properties"]["collection_channel"]["pattern"]
    assert "PORTAL" not in pattern and "IN_PERSON" in pattern and "PHONE" in pattern
