"""C09.1 (EXT-C09-03): the export reason offered by the Auditor's page (VERIFICA_ACCESSI) is recognised for the export event
only. Until C09 the export stored it and every reader received UNCODED_REASON, because the projection knew one global list.

- the authorised reader of AUDIT_EXPORT_CREATED (the SysAdmin's security catalogue) reads the recognised code;
- the same code on any other event type, and any other value on the export event, stays UNCODED_REASON;
- the readers are not widened: the event has no target, so no Auditor reads it;
- the file never carries the reason among its filters; the stored history is not changed."""
from __future__ import annotations

from uuid import uuid4

from sqlalchemy import select

from app.v2.audit.projection import KNOWN_REASONS, UNCODED_REASON
from app.v2.identity.models import AuditEvent
from tests_v2.test_c09_audit_projection import register  # noqa: F401  (pytest fixture)


def test_the_export_reason_of_the_page_is_recognised_for_the_export_event(register):
    register.add("AUDIT_EXPORT_CREATED", target=(None, None), metadata={"reason_code": "VERIFICA_ACCESSI"})
    rows, total = register.search(register.admin, event_code="AUDIT_EXPORT_CREATED")
    assert total == 1 and rows[0]["metadata"] == {"reason_code": "VERIFICA_ACCESSI"}


def test_the_export_code_is_not_recognised_on_another_event(register):
    for code in ("USER_SUSPENDED", "INVITATION_CREATED", "SESSION_REVOKED"):
        register.add(code, target=("User", uuid4()), metadata={"reason_code": "VERIFICA_ACCESSI"})
    rows, total = register.search(register.admin)
    assert total == 3 and {r["metadata"]["reason_code"] for r in rows} == {UNCODED_REASON}
    assert "VERIFICA_ACCESSI" not in KNOWN_REASONS


def test_a_free_value_on_the_export_event_stays_masked(register):
    for value in ("ROSSI", "RSSMRA80A01H501U", "VERIFICA", "verifica_accessi", "QA"):
        register.add("AUDIT_EXPORT_CREATED", target=(None, None), metadata={"reason_code": value})
    rows, total = register.search(register.admin, event_code="AUDIT_EXPORT_CREATED")
    assert total == 5 and {r["metadata"]["reason_code"] for r in rows} == {UNCODED_REASON}


def test_from_the_export_to_its_authorised_reading(register):
    document = None
    with register.factory() as db:
        document = register.service.export(db, register.auditor, reason_code="VERIFICA_ACCESSI")
    assert "reason_code" not in document["manifest"]["filters"]
    with register.factory() as db:
        stored = db.execute(select(AuditEvent.target_type, AuditEvent.metadata_json).where(AuditEvent.event_code == "AUDIT_EXPORT_CREATED")).all()
    assert [tuple(r) for r in stored] == [(None, {"reason_code": "VERIFICA_ACCESSI"})]      # the history keeps what was stored
    admin_rows = register.search(register.admin, event_code="AUDIT_EXPORT_CREATED")[0]
    assert [r["metadata"] for r in admin_rows] == [{"reason_code": "VERIFICA_ACCESSI"}]
    assert register.search(register.auditor, event_code="AUDIT_EXPORT_CREATED") == ([], 0)    # no reader is added


def test_the_event_reasons_are_a_closed_mapping():
    from app.v2.audit.projection import EVENT_REASONS
    assert EVENT_REASONS == {"AUDIT_EXPORT_CREATED": frozenset({"VERIFICA_ACCESSI"})}


def test_aud25_an_admitted_reason_and_a_masked_one_in_consultation_and_export(register):
    """Mandate C09.1 §4 AUD-25: two controlled synthetic cases on a target the Auditor reads. The admitted value is shown as
    stored; the free value (shaped like a surname) is UNCODED_REASON; the export carries exactly what the consultation shows."""
    admitted = register.add("APPOINTMENT_CANCELLED", metadata={"reason_code": "PATIENT_REQUEST"})
    masked = register.add("APPOINTMENT_CANCELLED", metadata={"reason_code": "ROSSI"}, seconds=1)
    assert "PATIENT_REQUEST" in KNOWN_REASONS and "ROSSI" not in KNOWN_REASONS
    rows, total = register.search(register.auditor, event_code="APPOINTMENT_CANCELLED")
    shown = {r["public_id"]: r["metadata"]["reason_code"] for r in rows}
    assert total == 2 and shown == {admitted: "PATIENT_REQUEST", masked: UNCODED_REASON}
    document = register.export(event_code="APPOINTMENT_CANCELLED")
    exported = {r["public_id"]: r["metadata"]["reason_code"] for r in document["items"]}
    assert exported == shown and document["manifest"]["total_matching"] == 2
    assert "ROSSI" not in str(document)
