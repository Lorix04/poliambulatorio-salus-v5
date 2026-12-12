"""C05.2-final C052-AUD-01 re-verification (no code change expected; evidence for the checkpoint).

Checks, on real PostgreSQL:
- every ASSERTION_* / CLINICAL_ASSERTION_CREATED event carries at most ``reason_code`` from the closed lists (ADR-047
  invalidation reasons, TRANSCRIPTION_ERROR), never free text, method, code or note;
- the replacement created by a CORRECT is attributed to the doctor who corrected (not to the original recorder), with
  the active role DOCTOR, when a second doctor corrects a statement recorded by the first;
- the original events are preserved byte-for-byte (same rows, actor, time, metadata) and nothing is duplicated;
- over HTTP, roles without ``audit.read`` (Nurse, Doctor, Reception, Health Manager) get 403 on the audit search, and
  the SysAdmin security scope never lists clinical-assertion events.
Kept for C09: export, the «Evento» filter list in the UI, full Auditor acceptance, acting-site attribution.
"""

from __future__ import annotations

import json
from dataclasses import replace

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.v2.audit.service import AuditQueryService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent, User
from tests_v2.identity_support import AUDIT_HMAC_KEY, create_user
from tests_v2.test_c052_races import _second_doctor_on, _world
from tests_v2.test_identity_api import ORIGIN, identity_app, login

ASSERTION_EVENTS = ("CLINICAL_ASSERTION_CREATED", "ASSERTION_VERIFIED", "ASSERTION_REFUTED", "ASSERTION_CORRECTED",
                    "ASSERTION_ENTERED_IN_ERROR", "ASSERTION_RESOLVED")
CLOSED_REASONS = {"WRONG_PATIENT", "WRONG_ENCOUNTER", "DATA_ENTRY_ERROR", "DUPLICATE_RECORD", "TRANSCRIPTION_ERROR"}


def _events(factory, public_ids):
    with factory() as db:
        rows = db.execute(select(AuditEvent.id, AuditEvent.event_code, AuditEvent.target_public_id, AuditEvent.actor_user_id,
                                 AuditEvent.active_role_code, AuditEvent.occurred_at, AuditEvent.metadata_json)
                          .where(AuditEvent.target_public_id.in_(public_ids)).order_by(AuditEvent.id)).all()
    return [tuple(row) for row in rows]


def _assess(factory, clinical, principal, acting, allergy, version, **values):
    with factory() as db:
        return clinical.assess_assertion(db, principal, acting_encounter_public_id=acting.public_id, kind="allergies",
                                         public_id=allergy.public_id, expected_version=version, request_id=None, **values)


def test_a_second_doctor_correction_is_attributed_to_that_doctor_and_preserves_the_original_events(identity_database) -> None:
    fixture, doctor, appointments, _r, encounters, clinical, encounter, allergy = _world(identity_database)
    doctor_b, acting_b = _second_doctor_on(identity_database, fixture, doctor, appointments, encounters)
    before = _events(identity_database, [allergy.public_id])
    assert [(row[1], row[3]) for row in before] == [("CLINICAL_ASSERTION_CREATED", doctor.user_id)]
    with identity_database() as db:
        from app.v2.clinical.models import Allergy
        from app.v2.organization.models import ClinicalCode
        code = db.scalar(select(ClinicalCode.public_id).join(Allergy, Allergy.clinical_code_id == ClinicalCode.id).where(Allergy.id == allergy.id))
    _target, replacement = _assess(identity_database, clinical, doctor_b, acting_b, allergy, 1, operation="CORRECT",
                                   reason_code="TRANSCRIPTION_ERROR", clinical_code_public_id=code,
                                   content={"assertion": "PRESENT", "note": "nota libera sintetica AUD01"})
    after = _events(identity_database, [allergy.public_id, replacement.public_id])
    assert after[: len(before)] == before  # original rows unchanged (id, actor, time, metadata), still first
    added = after[len(before):]
    assert sorted((row[1], "original" if row[2] == allergy.public_id else "replacement") for row in added) == \
        [("ASSERTION_CORRECTED", "original"), ("CLINICAL_ASSERTION_CREATED", "replacement")]
    for row in added:  # attributed to the correcting doctor B, acting as DOCTOR
        assert (row[3], row[4]) == (doctor_b.user_id, "DOCTOR")
        # Independent review (AUD-01 gap): the CORRECT sent free text; neither added event may carry it or any other field.
        meta = row[6] or {}
        assert set(meta) <= {"reason_code"} and meta.get("reason_code") in CLOSED_REASONS | {None}, meta
        assert "nota libera" not in json.dumps(meta), meta
    assert len({row[0] for row in after}) == len(after) == 3  # no duplicates


def test_assertion_event_metadata_holds_only_closed_list_reasons(identity_database) -> None:
    fixture, doctor, _a, _r, _e, clinical, encounter, allergy = _world(identity_database)
    _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="VERIFY", method_code="PATIENT_CONFIRMATION", outcome="CONFIRMED")
    _assess(identity_database, clinical, doctor, encounter, allergy, 2, operation="ENTER_IN_ERROR", reason_code="WRONG_PATIENT")
    rows = _events(identity_database, [allergy.public_id])
    assert [row[1] for row in rows] == ["CLINICAL_ASSERTION_CREATED", "ASSERTION_VERIFIED", "ASSERTION_ENTERED_IN_ERROR"]
    for row in rows:
        meta = row[6] or {}
        assert set(meta) <= {"reason_code"}, meta
        assert meta.get("reason_code") in CLOSED_REASONS | {None}
        assert "PATIENT_CONFIRMATION" not in json.dumps(meta) and "Penicillina" not in json.dumps(meta)


def test_roles_without_audit_read_get_403_and_the_sysadmin_security_scope_has_no_assertion_event(identity_database, runtime_settings) -> None:
    fixture, doctor, _a, _r, _e, clinical, encounter, allergy = _world(identity_database)
    _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="ENTER_IN_ERROR", reason_code="DATA_ENTRY_ERROR")
    with identity_database() as db:
        doctor_email = db.scalar(select(User.email).where(User.id == doctor.user_id))
    for role in ("NURSE", "RECEPTION", "HEALTH_MANAGER"):
        create_user(identity_database, email=f"aud01f.{role.lower()}@example.com", roles=(role,))
    with TestClient(identity_app(runtime_settings)) as client:
        for email in [doctor_email] + [f"aud01f.{role.lower()}@example.com" for role in ("NURSE", "RECEPTION", "HEALTH_MANAGER")]:
            signed = login(client, email=email)
            assert signed.status_code == 200, (email, signed.text)
            for code in ASSERTION_EVENTS:
                assert client.get(f"/api/v2/audit-events?event_code={code}").status_code == 403, (email, code)
            assert client.get(f"/api/v2/audit-events?target_public_id={allergy.public_id}").status_code == 403
            client.post("/api/v2/auth/logout", headers={**ORIGIN, "X-CSRF-Token": signed.json()["data"]["csrf_token"]})
            client.cookies.clear()
    # SysAdmin security scope, same organization as the events (service level: HTTP accounts made by create_user carry no
    # organization, which would make an empty list trivial). Positive control: an organization-wide Auditor sees the event.
    service = AuditQueryService(clinical.clock, AuditWriter(clinical.clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))
    sysadmin = replace(doctor, active_role_code="SYSADMIN", permissions=frozenset({"audit.read.security"}), location_id=None)
    auditor = replace(doctor, active_role_code="AUDITOR", permissions=frozenset({"audit.read"}), location_id=None)
    with identity_database() as db:
        seen_by_auditor, _ = service.search(db, auditor, page=1, page_size=100, target_public_id=allergy.public_id)
    assert sorted(row["event_code"] for row in seen_by_auditor) == ["ASSERTION_ENTERED_IN_ERROR", "CLINICAL_ASSERTION_CREATED"]
    for code in ASSERTION_EVENTS:
        with identity_database() as db:
            rows, total = service.search(db, sysadmin, page=1, page_size=100, event_code=code)
        assert (rows, total) == ([], 0), code



def _only_closed_reason(rows, forbidden):
    for row in rows:
        meta = row[6] or {}
        assert set(meta) <= {"reason_code"} and meta.get("reason_code") in CLOSED_REASONS | {None}, meta
        assert forbidden not in json.dumps(meta), meta


def test_refute_event_holds_no_method_or_outcome(identity_database) -> None:
    """Independent review (AUD-01 gap): REFUTE was not covered by the closed-list metadata check."""
    _f, doctor, _a, _r, _e, clinical, encounter, allergy = _world(identity_database)
    _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="VERIFY", method_code="DOCUMENT_REVIEW", outcome="REFUTED")
    rows = _events(identity_database, [allergy.public_id])
    assert [row[1] for row in rows] == ["CLINICAL_ASSERTION_CREATED", "ASSERTION_REFUTED"]
    _only_closed_reason(rows, "DOCUMENT_REVIEW")


def test_resolve_event_holds_no_date(identity_database) -> None:
    """Independent review (AUD-01 gap): RESOLVE was not covered by the closed-list metadata check."""
    _f, doctor, _a, _r, _e, clinical, encounter, allergy = _world(identity_database)
    when = clinical.clock.now()
    _assess(identity_database, clinical, doctor, encounter, allergy, 1, operation="RESOLVE", effective_at=when)
    rows = _events(identity_database, [allergy.public_id])
    assert [row[1] for row in rows] == ["CLINICAL_ASSERTION_CREATED", "ASSERTION_RESOLVED"]
    _only_closed_reason(rows, when.date().isoformat())
