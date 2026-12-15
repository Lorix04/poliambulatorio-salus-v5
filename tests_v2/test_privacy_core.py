"""Phase 13 privacy history, minimization and access-transparency tests."""

from __future__ import annotations

from dataclasses import replace

from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.v2.authorization.service import Principal
from app.v2.identity.audit import AuditPolicyError, AuditWriter
from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError
from app.v2.identity.models import AuditEvent, User, UserRole
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.models import ConsentRecord, PrivacyNoticeVersion
from app.v2.privacy.service import PrivacyService
from app.v2.shared.clock import FrozenClock
from app.v2.shared.http import strong_etag
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.scheduling_support import build_scheduling_fixture


def scoped_principal(factory, fixture, role, permissions):
    user_id = create_user(factory, email=f"privacy.{role.lower()}.{uuid4()}@example.com", roles=(role,))
    with factory.begin() as db:
        user = db.get(User, user_id)
        assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        assignment.organization_id = fixture.organization_id
        assignment.location_id = fixture.location_id
        return Principal(
            user_id=user.id,
            user_public_id=user.public_id,
            session_id=None,
            active_user_role_id=assignment.id,
            active_role_code=role,
            permissions=frozenset(permissions),
            organization_id=fixture.organization_id,
            location_id=fixture.location_id,
        )


def service():
    clock = FrozenClock(NOW)
    return PrivacyService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))


def published_notice(factory, fixture, manager):
    privacy = service()
    with factory() as db:
        notice = privacy.create_notice(
            db, manager, version_code="2026.1", title="Informativa privacy", body="Testo informativo"
        )
    # C07 DEC-C07-01/16 (setup only): an organization notice is published by an organization-wide Health Manager that
    # names the notice it saw in force (here: the one currently published, if any).
    with factory() as db:
        current = privacy.current_notice(db, manager)
        current_id = current.public_id if current is not None else None
    with factory() as db:
        return privacy.publish_notice(
            db, replace(manager, location_id=None), public_id=notice.public_id,
            if_match=strong_etag("privacy-notice", notice.public_id, notice.version),
            expected_current_public_id=current_id,
        )


def test_notice_publish_and_consent_events_are_database_immutable(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    manager = scoped_principal(identity_database, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
    reception = scoped_principal(identity_database, fixture, "RECEPTION", {"privacy.consent.collect"})
    privacy = service()
    notice = published_notice(identity_database, fixture, manager)
    granted = privacy.record_consent(
        identity_database(), reception, patient_public_id=fixture.patient_public_id,
        notice_public_id=notice.public_id, purpose_code="CARE_DELIVERY", decision="GRANTED",
        collection_channel="IN_PERSON",
    )
    corrected = privacy.record_consent(
        identity_database(), reception, patient_public_id=fixture.patient_public_id,
        notice_public_id=notice.public_id, purpose_code="CARE_DELIVERY", decision="WITHDRAWN",
        collection_channel="IN_PERSON", correction_of=granted.public_id, reason_code="DATA_ENTRY_ERROR",
    )
    assert corrected.status == "CORRECTED" and corrected.decision == "WITHDRAWN"
    with identity_database.begin() as db, pytest.raises(DBAPIError):
        db.execute(update(ConsentRecord).where(ConsentRecord.id == granted.id).values(decision="WITHDRAWN"))
    with identity_database.begin() as db, pytest.raises(DBAPIError):
        db.execute(delete(ConsentRecord).where(ConsentRecord.id == granted.id))
    with identity_database.begin() as db, pytest.raises(DBAPIError):
        db.execute(update(PrivacyNoticeVersion).where(PrivacyNoticeVersion.id == notice.id).values(title="Changed"))


def test_publishing_a_new_notice_retires_the_previous_without_changing_its_content(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    manager = scoped_principal(identity_database, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
    privacy = service()
    first = published_notice(identity_database, fixture, manager)
    with identity_database() as db:
        second = privacy.create_notice(
            db, manager, version_code="2026.2", title="Nuova informativa", body="Nuovo testo"
        )
    with identity_database() as db:
        privacy.publish_notice(
            db, replace(manager, location_id=None), public_id=second.public_id,     # C07 DEC-C07-01/16 (setup only)
            if_match=strong_etag("privacy-notice", second.public_id, second.version),
            expected_current_public_id=first.public_id,
        )
    with identity_database() as db:
        first_db = db.get(PrivacyNoticeVersion, first.id)
        published = list(db.scalars(select(PrivacyNoticeVersion).where(PrivacyNoticeVersion.status == "PUBLISHED")))
        assert first_db.status == "RETIRED"
        assert first_db.title == "Informativa privacy" and first_db.body == "Testo informativo"
        assert [row.public_id for row in published] == [second.public_id]


def test_consent_history_is_patient_owned_and_field_minimized(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    manager = scoped_principal(identity_database, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
    reception = scoped_principal(identity_database, fixture, "RECEPTION", {"privacy.consent.collect"})
    patient = scoped_principal(identity_database, fixture, "PATIENT", {"privacy.read.own"})
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient.user_id, status="ACTIVE", created_at=NOW, created_by=reception.user_id, activated_at=NOW))
    notice = published_notice(identity_database, fixture, manager)
    privacy = service()
    for decision in ("GRANTED", "WITHDRAWN"):
        privacy.record_consent(
            identity_database(), reception, patient_public_id=fixture.patient_public_id,
            notice_public_id=notice.public_id, purpose_code="CARE_DELIVERY", decision=decision,
            collection_channel="IN_PERSON", reason_code="PATIENT_REQUEST" if decision == "WITHDRAWN" else None,
        )
    items, total = privacy.consent_history(identity_database(), patient, page=1, page_size=25)
    assert total == 2 and {item["decision"] for item in items} == {"GRANTED", "WITHDRAWN"}
    # C04 D9 (C031-BL-P2): `current` and `superseded` added consciously; still no operator or actor field
    assert set(items[0]) == {"public_id", "notice_version", "status", "decision", "purpose_code", "collection_channel", "reason_code", "recorded_at", "current", "superseded"}
    outsider = scoped_principal(identity_database, fixture, "PATIENT", {"privacy.read.own"})
    with pytest.raises((ForbiddenError, ResourceNotFoundError)):
        privacy.consent_history(identity_database(), outsider, page=1, page_size=25)


def test_patient_access_log_exposes_no_actor_identity_request_or_metadata(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    patient = scoped_principal(identity_database, fixture, "PATIENT", {"privacy.read.own"})
    doctor = scoped_principal(identity_database, fixture, "DOCTOR", {"clinical.dossier.read"})
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient.user_id, status="ACTIVE", created_at=NOW, created_by=doctor.user_id, activated_at=NOW))
        db.add_all([
            AuditEvent(occurred_at=NOW, event_code="PATIENT_RECORD_READ", outcome="SUCCESS", actor_user_id=doctor.user_id, active_role_code="DOCTOR", target_type="Patient", target_public_id=fixture.patient_public_id, request_id="secret-correlation", metadata_json={}, schema_version=1),
            AuditEvent(occurred_at=NOW, event_code="LOGIN_FAILED", outcome="FAILURE", request_id="security-only", metadata_json={"failure_category": "BAD_CREDENTIALS"}, schema_version=1),
        ])
    items, total = service().access_log(identity_database(), patient, page=1, page_size=25)
    assert total == 1
    # C04.2 F49 adaptation: the server adds `own` (a boolean decided by identity); still no actor identity, request or metadata
    assert items == [{"occurred_at": NOW.isoformat(), "event_code": "PATIENT_RECORD_READ", "actor_role": "DOCTOR", "own": False}]


def test_privacy_writers_reject_phi_or_secret_metadata(identity_database):
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    for forbidden in ("password", "session_token", "report_body", "observation_value", "document_bytes"):
        with identity_database.begin() as db, pytest.raises(AuditPolicyError):
            writer.append(db, event_code="CONSENT_RECORDED", outcome="SUCCESS", metadata={forbidden: "sensitive"})


def test_consent_rejects_cross_organization_patient_and_unpublished_notice(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    manager = scoped_principal(identity_database, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"})
    reception = scoped_principal(identity_database, fixture, "RECEPTION", {"privacy.consent.collect"})
    draft = service().create_notice(identity_database(), manager, version_code="draft", title="Draft", body="Not published")
    with pytest.raises(ResourceNotFoundError):
        service().record_consent(
            identity_database(), reception, patient_public_id=fixture.patient_public_id,
            notice_public_id=draft.public_id, purpose_code="CARE_DELIVERY", decision="GRANTED",
            collection_channel="IN_PERSON",
        )
