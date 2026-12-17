"""C07 DEC-C07-16 / DEC-C07-01: publishing a privacy notice never overwrites a newer published version silently.

The publish request names the notice the operator saw in force when confirming (``expected_current_public_id``, null =
"no notice was published"). Under an organization-wide transaction lock the server compares it with the notice really in
force: a mismatch is refused with 409 PRIVACY_NOTICE_CURRENT_CHANGED, nothing changes and nothing is audited; the operator
must re-read and confirm again. Exactly one notice stays PUBLISHED, previous versions are RETIRED with their content
intact. The partial unique index stays the last backstop and its violation is mapped by the privacy service itself to the
same specific conflict (the global IntegrityError handler is untouched). DEC-C07-01: a site-bound Health Manager cannot
publish an organization notice (403, audited ACCESS_DENIED).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Event

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import func, select, text

from app.v2.identity.models import AuditEvent, UserRole
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.shared.http import strong_etag
from tests_v2.identity_support import create_user
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_identity_api import ORIGIN, identity_app, login
from tests_v2.test_privacy_core import scoped_principal, service as privacy_service

ORG_MANAGER = "c07-privacy-org-manager@example.com"
SITE_MANAGER = "c07-privacy-site-manager@example.com"


@pytest.fixture
def org(identity_database):
    scenario = build_scheduling_fixture(identity_database)
    for email, location_id in ((ORG_MANAGER, None), (SITE_MANAGER, scenario.location_id)):
        user_id = create_user(identity_database, email=email, roles=("HEALTH_MANAGER",))
        with identity_database.begin() as db:
            assignment = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
            assignment.organization_id = scenario.organization_id
            assignment.location_id = location_id
    return scenario


def _headers(client, email):
    response = login(client, email)
    assert response.status_code == 200, response.text
    return {**ORIGIN, "X-CSRF-Token": response.json()["data"]["csrf_token"]}


def _draft(client, headers, code):
    response = client.post("/api/v2/privacy/notices", json={"version_code": code, "title": f"Informativa {code}", "body": "Testo"}, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()["data"]


def _publish(client, headers, draft, body):
    return client.post(f"/api/v2/privacy/notices/{draft['public_id']}/publish", json=body,
                       headers={**headers, "If-Match": strong_etag("privacy-notice", draft["public_id"], draft["version"])})


def _state(factory, organization_id):
    with factory() as db:
        rows = db.execute(select(PrivacyNoticeVersion.version_code, PrivacyNoticeVersion.status).where(
            PrivacyNoticeVersion.organization_id == organization_id).order_by(PrivacyNoticeVersion.version_code)).all()
        audited = db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "PRIVACY_NOTICE_PUBLISHED"))
    return [tuple(row) for row in rows], audited


def test_publish_requires_the_confirmed_current_notice_in_the_body(org, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, ORG_MANAGER)
        draft = _draft(client, headers, "2026.A")
        missing = client.post(f"/api/v2/privacy/notices/{draft['public_id']}/publish",
                              headers={**headers, "If-Match": strong_etag("privacy-notice", draft["public_id"], draft["version"])})
    assert missing.status_code == 422, missing.text
    assert missing.json()["code"] == "VALIDATION_ERROR"
    assert _state(identity_database, org.organization_id) == ([("2026.A", "DRAFT")], 0)


def test_first_publication_confirmed_as_none_succeeds_then_a_stale_confirmation_is_refused(org, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, ORG_MANAGER)
        first, second = _draft(client, headers, "2026.A"), _draft(client, headers, "2026.B")
        published = _publish(client, headers, first, {"expected_current_public_id": None})
        assert published.status_code == 200, published.text
        stale = _publish(client, headers, second, {"expected_current_public_id": None})       # confirmed before 2026.A went live
        assert stale.status_code == 409, stale.text
        assert stale.json()["code"] == "PRIVACY_NOTICE_CURRENT_CHANGED"
        assert _state(identity_database, org.organization_id) == ([("2026.A", "PUBLISHED"), ("2026.B", "DRAFT")], 1)
        current = client.get("/api/v2/privacy/notices/current", headers=headers).json()["data"]
        assert current["public_id"] == first["public_id"]
        reconfirmed = _publish(client, headers, second, {"expected_current_public_id": current["public_id"]})
        assert reconfirmed.status_code == 200, reconfirmed.text
    assert _state(identity_database, org.organization_id) == ([("2026.A", "RETIRED"), ("2026.B", "PUBLISHED")], 2)


def test_an_older_draft_can_replace_a_newer_notice_in_force(org, identity_database, runtime_settings):
    """RV-C07-07 F1: drafts are not published in creation order. The draft created first (lower primary key) replaces
    the notice in force; the retirement must reach the database before the new PUBLISHED row, otherwise the partial
    unique index refuses the swap and the operator gets a permanent, misleading PRIVACY_NOTICE_CURRENT_CHANGED."""
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, ORG_MANAGER)
        older, newer = _draft(client, headers, "2026.A"), _draft(client, headers, "2026.B")
        assert _publish(client, headers, newer, {"expected_current_public_id": None}).status_code == 200
        response = _publish(client, headers, older, {"expected_current_public_id": newer["public_id"]})
        assert response.status_code == 200, response.text
    assert _state(identity_database, org.organization_id) == ([("2026.A", "PUBLISHED"), ("2026.B", "RETIRED")], 2)


def test_confirmation_naming_a_retired_or_unknown_notice_is_refused(org, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        headers = _headers(client, ORG_MANAGER)
        a, b, c = (_draft(client, headers, code) for code in ("2026.A", "2026.B", "2026.C"))
        assert _publish(client, headers, a, {"expected_current_public_id": None}).status_code == 200
        assert _publish(client, headers, b, {"expected_current_public_id": a["public_id"]}).status_code == 200
        retired = _publish(client, headers, c, {"expected_current_public_id": a["public_id"]})
        unknown = _publish(client, headers, c, {"expected_current_public_id": "00000000-0000-4000-8000-0000000000ff"})
    for response in (retired, unknown):
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "PRIVACY_NOTICE_CURRENT_CHANGED"
    assert _state(identity_database, org.organization_id)[1] == 2


def test_site_bound_manager_cannot_publish_an_organization_notice(org, identity_database, runtime_settings):
    with TestClient(identity_app(runtime_settings)) as client:
        draft = _draft(client, _headers(client, ORG_MANAGER), "2026.A")
        response = _publish(client, _headers(client, SITE_MANAGER), draft, {"expected_current_public_id": None})
    assert response.status_code == 403, response.text
    assert _state(identity_database, org.organization_id) == ([("2026.A", "DRAFT")], 0)
    with identity_database() as db:
        denial = db.scalars(select(AuditEvent).where(AuditEvent.event_code == "ACCESS_DENIED")).all()[-1]
    assert (denial.target_type, denial.metadata_json) == ("PrivacyNoticeVersion",
                                                        {"permission_code": "privacy.notice.manage", "reason_code": "OUT_OF_SCOPE"})


def _org_manager(factory, fixture):
    return replace(scoped_principal(factory, fixture, "HEALTH_MANAGER", {"privacy.notice.manage"}), location_id=None)


def _race_first_publication(factory, privacy, manager, one, two, monkeypatch):
    reached, go, pid = Event(), Event(), {}
    original = privacy._audit

    def audit_then_pause(db, *args, **kwargs):
        result = original(db, *args, **kwargs)
        if not reached.is_set():
            pid["holder"] = db.scalar(text("SELECT pg_backend_pid()"))
            reached.set()
            assert go.wait(15)
        return result

    monkeypatch.setattr(privacy, "_audit", audit_then_pause)

    def publish(draft):
        def run():
            with factory() as db:
                return privacy.publish_notice(db, manager, public_id=draft.public_id, expected_current_public_id=None,
                                              if_match=strong_etag("privacy-notice", draft.public_id, draft.version))
        return run

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(publish(one))
        assert reached.wait(10)
        waiting = pool.submit(publish(two))
        waited = _wait_for_lock_wait(factory, pid["holder"], timeout=3)
        go.set()
        return holder.result(timeout=15), waiting.exception(timeout=15), waited


def test_two_first_publications_at_once_are_serialized_and_the_second_is_a_specific_conflict(identity_database, monkeypatch):
    fixture = build_scheduling_fixture(identity_database)
    manager, privacy = _org_manager(identity_database, fixture), privacy_service()
    with identity_database() as db:
        one = privacy.create_notice(db, manager, version_code="2026.R1", title="Uno", body="Testo")
    with identity_database() as db:
        two = privacy.create_notice(db, manager, version_code="2026.R2", title="Due", body="Testo")
    first, second_error, waited = _race_first_publication(identity_database, privacy, manager, one, two, monkeypatch)
    assert waited, "the second publication did not wait for the first (no organization lock)"
    assert first.status == "PUBLISHED"
    assert getattr(second_error, "code", None) == "PRIVACY_NOTICE_CURRENT_CHANGED"
    assert _state(identity_database, fixture.organization_id) == ([("2026.R1", "PUBLISHED"), ("2026.R2", "DRAFT")], 1)


def test_unique_index_violation_is_mapped_by_the_service_not_the_global_handler(identity_database, monkeypatch):
    """Backstop: with the organization lock disabled, the partial unique index refuses the second publication and the
    privacy service answers the same specific conflict (no IntegrityError escapes to app/v2/main.py)."""
    fixture = build_scheduling_fixture(identity_database)
    manager, privacy = _org_manager(identity_database, fixture), privacy_service()
    with identity_database() as db:
        one = privacy.create_notice(db, manager, version_code="2026.U1", title="Uno", body="Testo")
    with identity_database() as db:
        two = privacy.create_notice(db, manager, version_code="2026.U2", title="Due", body="Testo")
    monkeypatch.setattr("app.v2.privacy.service.lock_publication", lambda db, organization_id: None)
    first, second_error, waited = _race_first_publication(identity_database, privacy, manager, one, two, monkeypatch)
    assert first.status == "PUBLISHED"
    assert getattr(second_error, "code", None) == "PRIVACY_NOTICE_CURRENT_CHANGED"
    assert _state(identity_database, fixture.organization_id) == ([("2026.U1", "PUBLISHED"), ("2026.U2", "DRAFT")], 1)
