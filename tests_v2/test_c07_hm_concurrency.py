"""C07 HM-09: two Health Managers act on the same governance resource at the same time; nothing is overwritten silently.

Deterministic ordering, no sleeps decide the outcome: the first transaction pauses right after writing its audit row while
it holds its row locks; the second is proven to be waiting on it (pg_blocking_pids) before the first is released.

- care relationship revocation: the waiting revocation with the same version is refused (412), one revocation is audited;
- privacy notice publication of the same draft: the waiting request with the old ETag is refused (412);
- privacy notice publication of two different drafts: the second operator confirmed against a notice that is no longer in
  force and gets 409 PRIVACY_NOTICE_CURRENT_CHANGED (DEC-C07-16); exactly one notice stays PUBLISHED.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

from sqlalchemy import func, select, text

from app.v2.clinical.care_relationships import CareRelationshipService
from app.v2.clinical.models import CareRelationship
from app.v2.identity.audit import AuditWriter
from app.v2.identity.errors import PreconditionFailedError
from app.v2.identity.models import AuditEvent
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.shared.clock import FrozenClock
from app.v2.shared.http import strong_etag
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.l2_support import longitudinal
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_encounters import staff_principal
from tests_v2.test_privacy_core import published_notice, scoped_principal, service as privacy_service


def _pause_after(target, name, monkeypatch, *, when=lambda *a, **k: True):
    """Pause the first call of target.<name> that matches ``when`` right after it ran (locks held, nothing committed)."""
    reached, go, pid = Event(), Event(), {}
    original = getattr(target, name)

    def run_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if when(*args, **kwargs) and not reached.is_set():
            pid["holder"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15)
        return result

    monkeypatch.setattr(target, name, run_then_pause)
    return reached, go, pid


def _race(factory, first, second, reached, go, pid):
    """Run ``first`` until it pauses, start ``second``, prove it waits on the first, release, return both outcomes."""
    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(first)
        assert reached.wait(10), "the first transaction did not reach its pause point"
        waiting = pool.submit(second)
        try:
            assert _wait_for_lock_wait(factory, pid["holder"]), "the second transaction did not wait for the first"
        finally:
            go.set()
        return holder.result(timeout=15), waiting.exception(timeout=15)


def test_two_revocations_of_the_same_relationship_one_wins_the_other_gets_412(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    clock = FrozenClock(NOW)
    relationships = CareRelationshipService(clock, AuditWriter(clock, audit_ip_hmac_key=AUDIT_HMAC_KEY))
    manager = replace(staff_principal(identity_database, fixture, "HEALTH_MANAGER", "manager.c07.race.a@example.com"), location_id=None)
    relationship_id = longitudinal(identity_database, fixture, fixture.practitioner_id)
    with identity_database() as db:
        row = db.get(CareRelationship, relationship_id)
        public_id, version = row.public_id, row.version
    reached, go, pid = _pause_after(relationships, "_audit", monkeypatch)

    def revoke(reason):
        def run():
            with identity_database() as db:
                return relationships.revoke_longitudinal(db, manager, public_id=public_id, expected_version=version, reason_code=reason)
        return run

    first, second_error = _race(identity_database, revoke("END_OF_CARE"), revoke("CREATED_IN_ERROR"), reached, go, pid)
    assert first.status == "REVOKED"
    assert isinstance(second_error, PreconditionFailedError)
    with identity_database() as db:
        row = db.get(CareRelationship, relationship_id)
        audited = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "CARE_RELATIONSHIP_REVOKED",
                                                                               AuditEvent.target_public_id == public_id))
    assert (row.status, row.reason_code, row.version) == ("REVOKED", "END_OF_CARE", version + 1)
    assert audited == 1


def _drafts(factory, fixture, *codes):
    manager = replace(scoped_principal(factory, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"}), location_id=None)
    current = published_notice(factory, fixture, manager)            # a notice is already published (the row both lock)
    privacy = privacy_service()
    drafts = []
    for code in codes:
        with factory() as db:
            drafts.append(privacy.create_notice(db, manager, version_code=code, title=f"Informativa {code}", body="Testo"))
    return manager, privacy, drafts, current.public_id


def _publish(factory, privacy, manager, draft, confirmed):
    # DEC-C07-16: both operators confirmed against the same notice in force.
    def run():
        with factory() as db:
            return privacy.publish_notice(db, manager, public_id=draft.public_id, expected_current_public_id=confirmed,
                                          if_match=strong_etag("privacy-notice", draft.public_id, draft.version))
    return run


def _published(factory, organization_id):
    with factory() as db:
        return list(db.scalars(select(PrivacyNoticeVersion.version_code).where(PrivacyNoticeVersion.organization_id == organization_id,
                                                                                 PrivacyNoticeVersion.status == "PUBLISHED")))


def test_publishing_the_same_draft_twice_at_once_the_waiting_request_gets_412(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    manager, privacy, (draft,), confirmed = _drafts(identity_database, fixture, "2026.C07")
    reached, go, pid = _pause_after(privacy, "_audit", monkeypatch, when=lambda *a, **k: "PRIVACY_NOTICE_PUBLISHED" in a)
    first, second_error = _race(identity_database, _publish(identity_database, privacy, manager, draft, confirmed),
                                _publish(identity_database, privacy, manager, draft, confirmed), reached, go, pid)
    assert first.status == "PUBLISHED"
    assert isinstance(second_error, PreconditionFailedError)
    assert _published(identity_database, fixture.organization_id) == ["2026.C07"]


def test_publishing_two_drafts_at_once_never_leaves_two_published_notices(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    manager, privacy, (one, two), confirmed = _drafts(identity_database, fixture, "2026.C07A", "2026.C07B")
    reached, go, pid = _pause_after(privacy, "_audit", monkeypatch, when=lambda *a, **k: "PRIVACY_NOTICE_PUBLISHED" in a)
    first, second_error = _race(identity_database, _publish(identity_database, privacy, manager, one, confirmed),
                                _publish(identity_database, privacy, manager, two, confirmed), reached, go, pid)
    assert first.status == "PUBLISHED"
    # C07 DEC-C07-16 (changed by design, was the IntegrityError characterization of the pause checkpoint): the waiting
    # operator confirmed against the notice that is now RETIRED, so it gets the specific conflict and must re-confirm.
    assert getattr(second_error, "code", None) == "PRIVACY_NOTICE_CURRENT_CHANGED"
    assert _published(identity_database, fixture.organization_id) == ["2026.C07A"]
    with identity_database() as db:
        audited = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PRIVACY_NOTICE_PUBLISHED",
                                                                               AuditEvent.target_public_id == two.public_id))
    assert audited == 0                                              # the refused publication left no success audit row
