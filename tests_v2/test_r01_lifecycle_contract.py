"""R01-B (REV-F2) and R01-C (EXT-C07-06): governed deactivation and archive of Practitioner and StaffMember.

- ACTIVE -> INACTIVE -> ARCHIVED; archive from ACTIVE is 409 INVALID_STATE_TRANSITION; restore -> INACTIVE; activate is explicit.
- Closed reasons: four for the deactivation of a practitioner and of a StaffMember linked to a practitioner, three for archive.
- expected_counts is mandatory for those deactivations, exact in shape, and ANY difference (up or down) from the counts
  recomputed in the transaction is 409 LIFECYCLE_IMPACT_CHANGED with no effect. If-Match stays required.
- Other lifecycles and a StaffMember without a practitioner keep their contract.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.v2.appointments.models import Appointment
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import HealthcareService, Practitioner, StaffMember
from tests_v2.identity_support import NOW
from tests_v2.test_appointments import book
from tests_v2.test_c07f_i7_practitioner_reasons import ORG_HM, SITE_HM, _signed, i7  # noqa: F401
from tests_v2.test_identity_api import ORIGIN, identity_app

KEYS = {"future_appointments", "open_encounters", "active_care_relationships", "nurse_assignments", "own_participations"}
LEAVE = "LEFT_ORGANIZATION"
KINDS = ["practitioners", "staff"]


def _ref(factory, fixture, kind):
    with factory() as db:
        row = db.get(Practitioner, fixture.practitioner_id)
        if kind == "staff":
            row = db.get(StaffMember, row.staff_member_id)
        return row.public_id, row.version, row.status


def _events(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(AuditEvent).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED"))


def _unlinked(factory, fixture):
    with factory.begin() as db:
        row = StaffMember(organization_id=fixture.organization_id, employee_code="R01-UNLINKED", first_name="Uno", last_name="Scollegato",
                          email="r01-unlinked@example.com", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        return row.public_id


class Admin:
    def __init__(self, client, email=ORG_HM):
        self.client, self.headers = client, _signed(client, email)

    def preview(self, kind, public_id):
        response = self.client.get(f"/api/v2/admin/lifecycle/{kind}/{public_id}/impact", headers=ORIGIN)
        assert response.status_code == 200, response.text
        return response.json()["data"]["counts"], response.headers["ETag"]

    def send(self, kind, public_id, action, etag, reason=LEAVE, **body):
        headers = {**self.headers, **({"If-Match": etag} if etag else {})}
        return self.client.post(f"/api/v2/admin/lifecycle/{kind}/{public_id}/{action}", json={"reason_code": reason, **body}, headers=headers)


def _etag(kind, public_id, version):
    return f'"{"staff" if kind == "staff" else "practitioner"}:{public_id}:{version}"'


@pytest.fixture
def admin(i7, runtime_settings):  # noqa: F811
    with TestClient(identity_app(runtime_settings)) as client:
        yield Admin(client)


# ---- R01-B -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", KINDS)
def test_archive_from_active_is_refused_without_effects(i7, admin, identity_database, kind):  # noqa: F811
    public_id, version, status = _ref(identity_database, i7, kind)
    response = admin.send(kind, public_id, "archive", _etag(kind, public_id, version))
    assert (response.status_code, response.json().get("code")) == (409, "INVALID_STATE_TRANSITION"), response.text
    assert _ref(identity_database, i7, kind) == (public_id, version, status) and _events(identity_database) == 0


@pytest.mark.parametrize("kind", KINDS)
def test_full_path_inactivate_archive_restore_activate(i7, admin, identity_database, kind):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    counts, etag = admin.preview(kind, public_id)
    off = admin.send(kind, public_id, "inactivate", etag, expected_counts=counts)
    archived = admin.send(kind, public_id, "archive", off.headers.get("ETag"), "ADMINISTRATIVE_CORRECTION")
    direct = admin.send(kind, public_id, "activate", archived.headers.get("ETag"), "RETURN_TO_SERVICE")     # C08 Q02: closed lists
    restored = admin.send(kind, public_id, "restore", archived.headers.get("ETag"), "ARCHIVED_IN_ERROR")
    active = admin.send(kind, public_id, "activate", restored.headers.get("ETag"), "RETURN_TO_SERVICE")
    assert [r.status_code for r in (off, archived, direct, restored, active)] == [200, 200, 409, 200, 200]
    assert [r.json()["data"]["status"] for r in (off, archived, restored, active)] == ["INACTIVE", "ARCHIVED", "INACTIVE", "ACTIVE"]
    with identity_database() as db:
        metadata = db.scalars(select(AuditEvent.metadata_json).where(AuditEvent.event_code == "RESOURCE_LIFECYCLE_CHANGED").order_by(AuditEvent.id)).all()
    assert metadata == [{"reason_code": r} for r in (LEAVE, "ADMINISTRATIVE_CORRECTION", "ARCHIVED_IN_ERROR", "RETURN_TO_SERVICE")]   # no client counts in the audit


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action, reason", [("inactivate", "QA"), ("archive", "QA"), ("archive", "TEMPORARY_SUSPENSION")])
def test_a_reason_outside_the_list_is_refused(i7, admin, identity_database, kind, action, reason):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    counts, etag = admin.preview(kind, public_id)
    if action == "archive":
        etag = admin.send(kind, public_id, "inactivate", etag, expected_counts=counts).headers["ETag"]
    before = _ref(identity_database, i7, kind), _events(identity_database)
    response = admin.send(kind, public_id, action, etag, reason, **({"expected_counts": counts} if action == "inactivate" else {}))
    assert (response.status_code, response.json().get("code")) == (422, "REASON_NOT_ALLOWED"), response.text
    assert (_ref(identity_database, i7, kind), _events(identity_database)) == before


def test_the_other_lifecycles_keep_their_contract(i7, admin, identity_database):  # noqa: F811
    """A StaffMember without a practitioner keeps its own reasons and no mandatory counts; a service still archives from ACTIVE."""
    staff = _unlinked(identity_database, i7)
    with identity_database() as db:
        service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == i7.service_public_id))
        service_etag = f'"service:{service.public_id}:{service.version}"'
    off = admin.send("staff", staff, "inactivate", _etag("staff", staff, 1), "QA_STAFF")
    archived = admin.send("services", i7.service_public_id, "archive", service_etag, "QA_SERVICE")
    assert (off.status_code, archived.status_code) == (200, 200), (off.text, archived.text)


def test_archive_reasons_also_hold_for_a_staff_member_without_a_practitioner(i7, admin, identity_database):  # noqa: F811
    """R01-D03 (RV-R01-02 F3): the archive has one contract for every StaffMember; only the deactivation keeps a free reason."""
    staff = _unlinked(identity_database, i7)
    off = admin.send("staff", staff, "inactivate", _etag("staff", staff, 1), "QA_STAFF")
    refused = admin.send("staff", staff, "archive", off.headers["ETag"], "QA_STAFF")
    assert (refused.status_code, refused.json().get("code")) == (422, "REASON_NOT_ALLOWED"), refused.text
    assert admin.send("staff", staff, "archive", off.headers["ETag"], LEAVE).status_code == 200
    unknown = "00000000-0000-4000-8000-00000000dead"          # the same answer for any identifier: it says nothing about existence
    assert admin.send("staff", unknown, "archive", _etag("staff", unknown, 1), "QA_STAFF").status_code == 422
    assert admin.send("staff", unknown, "archive", _etag("staff", unknown, 1), LEAVE).status_code == 404


def test_a_practitioner_created_after_the_preview_applies_the_linked_rules(i7, admin, identity_database):  # noqa: F811
    """RV-R01-02 F1: sequentially (no lock wait) the link is already there: the rules of a linked StaffMember apply at once."""
    staff = _unlinked(identity_database, i7)
    counts, etag = admin.preview("staff", staff)
    created = admin.client.post("/api/v2/admin/practitioners", headers=admin.headers,
                                json={"staff_public_id": str(staff), "registration_scheme": "OPI", "registration_number": "R01-SEQ"})
    assert created.status_code == 201, created.text
    free = admin.send("staff", staff, "inactivate", etag, "QA_STAFF", expected_counts=counts)
    bare = admin.send("staff", staff, "inactivate", etag, LEAVE)
    assert (free.json().get("code"), bare.json().get("code")) == ("REASON_NOT_ALLOWED", "VALIDATION_ERROR")
    assert admin.send("staff", staff, "inactivate", etag, LEAVE, expected_counts=counts).status_code == 200


# ---- R01-C -----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("kind", KINDS)
def test_missing_counts_are_refused(i7, admin, identity_database, kind):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    before = _ref(identity_database, i7, kind)
    _counts, etag = admin.preview(kind, public_id)
    response = admin.send(kind, public_id, "inactivate", etag)
    assert response.status_code == 422, response.text
    assert _ref(identity_database, i7, kind) == before and _events(identity_database) == 0


@pytest.mark.parametrize("change", [{"open_encounters": -1}, {"open_encounters": "0"}, {"open_encounters": 0.0}, {"open_encounters": False},
                                    {"open_encounters": None}, {"unknown": 1}, "drop", "list"], ids=str)
def test_malformed_counts_are_refused(i7, admin, identity_database, change):  # noqa: F811
    public_id = _ref(identity_database, i7, "practitioners")[0]
    counts, etag = admin.preview("practitioners", public_id)
    sent = [0] if change == "list" else {k: v for k, v in counts.items() if k != "open_encounters"} if change == "drop" else {**counts, **change}
    response = admin.send("practitioners", public_id, "inactivate", etag, expected_counts=sent)
    assert response.status_code == 422, response.text
    assert _ref(identity_database, i7, "practitioners")[2] == "ACTIVE"


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("drift", ["increase", "decrease"])
def test_any_difference_is_a_conflict_then_the_updated_counts_are_accepted(i7, admin, identity_database, kind, drift):  # noqa: F811
    public_id = _ref(identity_database, i7, kind)[0]
    booked = book(identity_database, i7).appointment if drift == "decrease" else None
    counts, etag = admin.preview(kind, public_id)
    if drift == "increase":
        booked = book(identity_database, i7).appointment
    else:
        with identity_database.begin() as db:
            row = db.get(Appointment, booked.id); row.status = "CANCELLED"; row.cancelled_at = NOW
    before = _ref(identity_database, i7, kind)
    refused = admin.send(kind, public_id, "inactivate", etag, expected_counts=counts)
    assert (refused.status_code, refused.json().get("code")) == (409, "LIFECYCLE_IMPACT_CHANGED"), refused.text
    assert _ref(identity_database, i7, kind) == before and _events(identity_database) == 0
    updated, etag = admin.preview(kind, public_id)
    assert updated["future_appointments"] == counts["future_appointments"] + (1 if drift == "increase" else -1)
    done = admin.send(kind, public_id, "inactivate", etag, expected_counts=updated)
    assert done.status_code == 200, done.text       # pending activity never blocks the deactivation
    with identity_database() as db:                 # and nothing is cancelled automatically
        assert db.get(Appointment, booked.id).status == ("BOOKED" if drift == "increase" else "CANCELLED")


@pytest.mark.parametrize("key", sorted(KEYS))
def test_every_count_is_compared(i7, admin, identity_database, key):  # noqa: F811
    public_id = _ref(identity_database, i7, "staff")[0]
    counts, etag = admin.preview("staff", public_id)
    assert set(counts) == KEYS
    response = admin.send("staff", public_id, "inactivate", etag, expected_counts={**counts, key: counts[key] + 1})
    assert (response.status_code, response.json().get("code")) == (409, "LIFECYCLE_IMPACT_CHANGED"), response.text


def test_if_match_is_still_required_and_checked_first(i7, admin, identity_database):  # noqa: F811
    public_id, version, _ = _ref(identity_database, i7, "practitioners")
    counts, _etag_now = admin.preview("practitioners", public_id)
    missing = admin.send("practitioners", public_id, "inactivate", None, expected_counts=counts)
    stale = admin.send("practitioners", public_id, "inactivate", _etag("practitioners", public_id, version + 7),
                       expected_counts={**counts, "open_encounters": 9})
    assert (missing.status_code, stale.status_code) == (428, 412)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("action", ["inactivate", "archive"])
def test_the_perimeter_refusal_precedes_reason_and_counts(i7, identity_database, runtime_settings, kind, action):  # noqa: F811
    public_id, version, _ = _ref(identity_database, i7, kind)
    with TestClient(identity_app(runtime_settings)) as client:
        response = Admin(client, SITE_HM).send(kind, public_id, action, _etag(kind, public_id, version), "QA")
    assert (response.status_code, response.json()["code"]) == (403, "FORBIDDEN"), response.text


def test_counts_on_an_operation_that_does_not_check_them_are_refused(i7, admin, identity_database):  # noqa: F811
    with identity_database() as db:
        service = db.scalar(select(HealthcareService).where(HealthcareService.public_id == i7.service_public_id))
        etag = f'"service:{service.public_id}:{service.version}"'
    response = admin.send("services", i7.service_public_id, "inactivate", etag, "QA", expected_counts=dict.fromkeys(KEYS, 0))
    assert response.status_code == 422, response.text
