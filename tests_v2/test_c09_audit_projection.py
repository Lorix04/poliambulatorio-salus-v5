"""C09-C/C09-E (EXT-C08-03, audit-policy.md «Accesso»): what the Auditor and the SysAdmin receive from the audit register is decided by the
server, the same for consultation and export. History is never rewritten: the projection acts on the answer."""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import event, func, select

from app.v2.audit.service import AuditQueryService
from app.v2.identity.audit import AuditWriter
from app.v2.identity.models import AuditEvent
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_audit_outbox_notifications import principal
from tests_v2.test_identity_api import ORIGIN, identity_app, login

KEYS = {"public_id", "occurred_at", "event_code", "outcome", "actor_public_id", "active_role_code", "target_type", "target_public_id",
        "request_id", "metadata", "schema_version"}


@pytest.fixture
def register(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    service = AuditQueryService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    auditor = principal(identity_database, organization_id=fixture.organization_id)
    admin = principal(identity_database, role="SYSADMIN", permissions=frozenset({"audit.read.security"}))

    def add(code="ACCESS_DENIED", *, target=None, request_id=None, metadata=None, seconds=0, outcome="SUCCESS"):
        kind, public_id = target or ("Patient", fixture.patient_public_id)
        with identity_database.begin() as db:
            row = AuditEvent(occurred_at=NOW - timedelta(seconds=seconds), event_code=code, outcome=outcome, target_type=kind, target_public_id=public_id,
                             request_id=request_id, metadata_json=metadata or {}, schema_version=1)
            db.add(row); db.flush()
            return str(row.public_id)

    def search(who, **filters):
        with identity_database() as db:
            return service.search(db, who, page_size=100, **filters)

    def export(**filters):
        with identity_database() as db:
            return service.export(db, auditor, reason_code="QA", **filters)

    return type("Register", (), {"fixture": fixture, "service": service, "auditor": auditor, "admin": admin, "factory": identity_database,
                                 "add": staticmethod(add), "search": staticmethod(search), "export": staticmethod(export)})


@pytest.mark.parametrize("kind", ["Patient", "Encounter", "Report", "Document", "Observation", "Allergy", "Problem", "MedicationStatement",
                                  "CareRelationship", "EncounterParticipant", "Appointment", "PatientAccountLink", "StaffMember", "QaFutureType"])
def test_the_sysadmin_never_receives_the_identifier_of_a_clinical_or_organizational_resource(register, kind):
    target = uuid4()
    register.add(target=(kind, target), outcome="DENIED", metadata={"permission_code": "clinical.dossier.read", "reason_code": "OUT_OF_SCOPE"})
    rows, total = register.search(register.admin)
    assert total == 1 and set(rows[0]) == KEYS
    assert (rows[0]["target_type"], rows[0]["target_public_id"]) == (kind, None) and str(target) not in json.dumps(rows)
    # The filter cannot be used to guess what the answer hides.
    assert register.search(register.admin, target_public_id=target) == ([], 0)


@pytest.mark.parametrize("kind", ["User", "Session", "UserRole"])
def test_the_sysadmin_keeps_the_technical_targets_of_the_security_catalogue(register, kind):
    target = uuid4()
    register.add("SESSION_REVOKED", target=(kind, target))
    rows, total = register.search(register.admin, target_public_id=target)
    assert total == 1 and rows[0]["target_public_id"] == str(target)


def test_a_request_id_chosen_by_the_client_is_hidden_from_the_sysadmin_only(register):
    generated = str(uuid4())
    register.add(request_id="rossi-mario-visita", seconds=1); register.add(request_id=generated)
    assert [row["request_id"] for row in register.search(register.admin)[0]] == [generated, None]
    assert register.search(register.admin, request_id="rossi-mario-visita") == ([], 0)
    assert register.search(register.admin, request_id=generated)[1] == 1
    assert [row["request_id"] for row in register.search(register.auditor)[0]] == [generated, "rossi-mario-visita"]


@pytest.mark.parametrize("code", ["APPOINTMENT_CANCELLED", "APPOINTMENT_RESCHEDULED", "NO_SHOW_MARKED", "APPOINTMENT_ADMINISTRATIVELY_CLOSED",
                                  "INVITATION_CREATED", "CONSENT_RECORDED", "RESOURCE_LIFECYCLE_CHANGED", "DOCUMENT_ARCHIVED", "ENCOUNTER_ENTERED_IN_ERROR"])
@pytest.mark.parametrize("reason", ["Richiesta telefonica del paziente", "ROSSI", "RSSMRA80A01H501U"])
def test_a_reason_typed_as_free_text_is_masked_in_consultation_and_export(register, code, reason):
    event_id = register.add(code, target=("Location", register.fixture.location_public_id), metadata={"reason_code": reason})
    rows, _total = register.search(register.auditor)
    assert [row["metadata"] for row in rows] == [{"reason_code": "UNCODED_REASON"}]
    assert register.export()["items"] == rows
    with register.factory() as db:                        # the stored event is untouched
        assert db.scalar(select(AuditEvent.metadata_json).where(AuditEvent.public_id == event_id)) == {"reason_code": reason}


@pytest.mark.parametrize("code, reason", [("APPOINTMENT_CANCELLED", "PATIENT_REQUEST"), ("APPOINTMENT_CANCELLED", "ENCOUNTER_ENTERED_IN_ERROR"),
                                          ("APPOINTMENT_RESCHEDULED", "LATE_ARRIVAL"), ("NO_SHOW_MARKED", "NO_SHOW"),
                                          ("APPOINTMENT_CHECK_IN_RECTIFIED", "PATIENT_NOT_PRESENT"), ("REPORT_AMENDED", "ADDENDUM"),
                                          ("RESOURCE_LIFECYCLE_CHANGED", "LEFT_ORGANIZATION"), ("CONSENT_RECORDED", "PATIENT_REQUEST"), ("DOCUMENT_DOWNLOAD", "SOURCE_INVALIDATED")])
def test_a_coded_reason_is_shown(register, code, reason):
    register.add(code, metadata={"reason_code": reason})
    assert register.search(register.auditor)[0][0]["metadata"] == {"reason_code": reason}


def test_a_metadata_value_of_the_wrong_shape_is_never_shown_as_text(register):
    register.add("AUTH_THROTTLE_SUMMARY", metadata={"blocked_count": "tre", "failure_category": "testo libero", "permission_code": "Mario Rossi",
                                                    "window_end": "ieri", "role_code": {"a": 1}, "session_count": True})
    assert set(register.search(register.auditor)[0][0]["metadata"].values()) == {"UNRECOGNIZED_VALUE"}
    register.add("AUTH_THROTTLE_SUMMARY", seconds=-1, metadata={"blocked_count": 3, "blocking_layer": "backend", "bucket_ref": "0be5060b90e8855cd91eb93fb3b52625",
                                                               "window_end": NOW.isoformat(), "permission_code": "appointment.create|appointment.manage"})
    assert register.search(register.auditor)[0][0]["metadata"] == {
        "blocked_count": 3, "blocking_layer": "backend", "bucket_ref": "0be5060b90e8855cd91eb93fb3b52625", "window_end": NOW.isoformat(),
        "permission_code": "appointment.create|appointment.manage"}


def test_the_total_and_the_page_belong_to_the_same_instant(register):
    """An event committed while the register is being read never makes the total disagree with the rows."""
    for index in range(3):
        register.add(seconds=index + 1)
    reads = []

    with register.factory() as db:
        connection = db.connection(); db.rollback()

        def concurrent(_conn, _cursor, statement, *_rest):
            if statement.lstrip().startswith("SELECT") and "audit_events" in statement:
                reads.append(1)
                if len(reads) == 1:
                    with ThreadPoolExecutor(1) as pool:
                        pool.submit(register.add).result()

        event.listen(connection.engine, "after_cursor_execute", concurrent)
        try:
            rows, total = register.service.search(db, register.auditor, page_size=100)
        finally:
            event.remove(connection.engine, "after_cursor_execute", concurrent)
    assert reads and total == len(rows) == 3


def test_a_page_after_the_last_one_is_empty_and_keeps_the_total(register):
    register.add()
    with register.factory() as db:
        assert register.service.search(db, register.auditor, page=9, page_size=10) == ([], 1)


def _fill(register, count):
    with register.factory.begin() as db:
        db.add_all(AuditEvent(occurred_at=NOW - timedelta(microseconds=index), event_code="LOGIN_FAILED", outcome="FAILURE", target_type="Patient",
                              target_public_id=register.fixture.patient_public_id, metadata_json={}, schema_version=1) for index in sorted(range(count), key=lambda index: index * 7919 % count))      # never inserted in the order of the answer


@pytest.mark.parametrize("count, truncated", [(1000, False), (1001, True)])
def test_the_manifest_says_whether_the_export_is_complete(register, count, truncated):
    _fill(register, count)
    result = register.export(event_code="LOGIN_FAILED")
    manifest, items = result["manifest"], result["items"]
    assert (manifest["row_count"], manifest["limit"], manifest["total_matching"], manifest["truncated"]) == (1000, 1000, count, truncated)
    assert manifest["filters"] == {"event_code": "LOGIN_FAILED"} and len(items) == 1000
    assert [row["occurred_at"] for row in items] == sorted((row["occurred_at"] for row in items), reverse=True)
    assert manifest["sha256"] == hashlib.sha256(json.dumps(items, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def test_consultation_and_export_are_traced_once_and_declare_the_moment_of_the_reading(identity_database, runtime_settings):
    build_scheduling_fixture(identity_database)
    from tests_v2.identity_support import create_user
    from app.v2.identity.models import UserRole
    from app.v2.organization.models import Organization
    user = create_user(identity_database, email="auditor.c09@example.com", roles=("AUDITOR",))
    with identity_database.begin() as db:
        db.scalar(select(UserRole).where(UserRole.user_id == user)).organization_id = db.scalar(select(Organization.id).limit(1))

    def count(code):
        with identity_database() as db:
            return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == code))

    with TestClient(identity_app(runtime_settings)) as client:
        csrf = login(client, "auditor.c09@example.com").json()["data"]["csrf_token"]
        listed = client.get("/api/v2/audit-events")
        assert listed.status_code == 200 and listed.json()["as_of"].endswith("+00:00")
        assert (count("AUDIT_QUERY"), count("AUDIT_EXPORT_CREATED")) == (1, 0)
        assert client.post("/api/v2/audit-exports", json={"reason_code": "QA"}, headers={**ORIGIN, "X-CSRF-Token": csrf}).status_code == 200
        assert (count("AUDIT_QUERY"), count("AUDIT_EXPORT_CREATED")) == (1, 1)
        assert client.post("/api/v2/audit-exports", json={}, headers={**ORIGIN, "X-CSRF-Token": csrf}).status_code == 422
        for method in ("put", "patch", "delete", "post"):
            assert client.request(method, "/api/v2/audit-events", headers={**ORIGIN, "X-CSRF-Token": csrf}).status_code == 405
        assert (count("AUDIT_QUERY"), count("AUDIT_EXPORT_CREATED")) == (1, 1)


def test_the_first_page_stops_at_the_instant_it_declares(identity_database, runtime_settings):
    """RV-C09-04-1: an event recorded between `as_of` and the reading belongs to the next reading, for every page alike."""
    from app.v2.identity.audit import AuditWriter
    from app.v2.shared.clock import FrozenClock
    from datetime import timedelta
    from tests_v2.identity_support import create_user
    create_user(identity_database, email="admin.c09@example.com", roles=("SYSADMIN",))
    with TestClient(identity_app(runtime_settings)) as client:
        login(client, "admin.c09@example.com")
        app_clock = client.app.state.audit_query_service.clock
        with identity_database.begin() as db:
            for ahead in (timedelta(seconds=-5), timedelta(hours=1)):
                AuditWriter(FrozenClock(app_clock.now() + ahead), audit_ip_hmac_key=b"k" * 32).append(db, event_code="LOGIN_FAILED", outcome="FAILURE")
        first = client.get("/api/v2/audit-events", params={"event_code": "LOGIN_FAILED"}).json()
        assert first["total"] == 1 and all(row["occurred_at"] < first["as_of"] for row in first["items"])
        later = client.get("/api/v2/audit-events", params={"event_code": "LOGIN_FAILED", "occurred_to": "2100-01-01T00:00:00Z"}).json()
        assert later["total"] == 1, "a later end never reads past the declared instant"


def test_the_sysadmin_never_reads_a_reason_typed_at_the_desk(register):
    """RV-C09-02-1: the target of the invitation was withheld, the reason typed next to it was not."""
    for code in ("INVITATION_CREATED", "USER_SUSPENDED", "USER_ROLE_REASSIGNED", "AUDIT_EXPORT_CREATED"):
        register.add(code, target=("User", uuid4()), metadata={"reason_code": "RSSMRA80A01H501U"})
    rows, total = register.search(register.admin)
    assert total == 4 and {row["metadata"]["reason_code"] for row in rows} == {"UNCODED_REASON"}
    register.add("SESSION_REVOKED", target=("User", uuid4()), metadata={"reason_code": "OWNER_REVOKED_OTHERS", "session_count": 2})
    assert register.search(register.admin, event_code="SESSION_REVOKED")[0][0]["metadata"] == {"reason_code": "OWNER_REVOKED_OTHERS", "session_count": 2}


def test_a_reason_offered_by_the_sysadmin_page_is_shown_to_the_sysadmin(register):
    """RV-C09-09-1: the status change of an account offers SECURITY_CHECK; C08 showed it, the masking must not hide it."""
    for code in ("USER_SUSPENDED", "USER_DISABLED", "USER_REENABLED"):
        register.add(code, target=("User", uuid4()), metadata={"reason_code": "SECURITY_CHECK"})
    rows, total = register.search(register.admin)
    assert total == 3 and {row["metadata"]["reason_code"] for row in rows} == {"SECURITY_CHECK"}


def test_every_reason_the_application_writes_by_itself_is_known():
    """A constant added to a writer and forgotten here would be shown as a reason typed by hand."""
    import re
    from pathlib import Path
    from app.v2.audit.projection import KNOWN_REASONS
    root, written = Path(__file__).resolve().parent.parent, set()
    for path in (root / "app/v2").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        written |= set(re.findall(r'"reason_code":\s*"([A-Z0-9_]+)"', text))
        for literal in re.findall(r"reason_code:\s*Literal\[([^\]]+)\]", text):
            written |= set(re.findall(r'"([A-Z0-9_]+)"', literal))
        # RV-C09-09-2: the closed lists declared as type aliases, e.g. ClinicalInvalidationReason = Literal[...]
        for literal in re.findall(r"Reason\w*\s*=\s*Literal\[([^\]]+)\]", text):
            written |= set(re.findall(r'"([A-Z0-9_]+)"', literal))
    # Every closed list of reasons that a page offers (RV-C09-09-1: the SysAdmin's SECURITY_CHECK was missing); the display
    # map of the register itself is not an offer.
    for path in (root / "frontend/v2/js").glob("*.mjs"):
        if path.name == "audit-registry.mjs":
            continue
        text = path.read_text(encoding="utf-8")
        for block in re.findall(r"(?:const|export const)\s+\w*REASONS\w*\s*=\s*(.*?)(?:\]\s*\)?;|\}\s*\)?;)", text, flags=re.S):
            written |= set(re.findall(r"""['"]([A-Z][A-Z0-9_]{3,})['"]""", block))
    assert len(written) > 30 and sorted(written - KNOWN_REASONS) == []


def test_the_shapes_of_the_other_metadata_are_exact():
    from app.v2.audit.projection import metadata
    good = {"role_code": "A" * 64, "window_end": "2026-12-17T10:00:00Z", "first_blocked_at": "2026-12-17T10:00:00.123456+01:00", "bucket_ref": "0" * 64}
    bad = {"role_code": "A" * 65, "window_end": "2026-12-17T10:00:00", "first_blocked_at": "2026-12-17T10:00:00Z di Rossi", "bucket_ref": "0" * 65}
    assert metadata("AUTH_THROTTLE_SUMMARY", good) == good and set(metadata("AUTH_THROTTLE_SUMMARY", bad).values()) == {"UNRECOGNIZED_VALUE"}


def test_events_of_the_same_instant_keep_one_order_across_pages(register):
    with register.factory.begin() as db:
        db.add_all(AuditEvent(occurred_at=NOW, event_code="LOGIN_FAILED", outcome="FAILURE", target_type="Patient",
                              target_public_id=register.fixture.patient_public_id, metadata_json={}, schema_version=1) for _ in range(40))
    seen = []
    for page in range(1, 5):
        with register.factory() as db:
            seen += [row["public_id"] for row in register.service.search(db, register.auditor, page=page, page_size=10)[0]]
    assert seen == sorted(seen, reverse=True) and len(set(seen)) == 40
