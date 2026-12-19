"""C09.1 decision C09-Q01, option B: the Auditor reads the administrative events whose ownership is provable from the
target row (never from the actor or from current links).

- Organization Auditor: every type whose organization follows from the row or from an immutable chain.
- Site Auditor: only the types that record the own site on the row (a NULL site is organization-level, never a site's).
- Always excluded: identity targets (User, Session, UserRole), global catalogue rows (Specialty, ClinicalCode without
  organization), and doubtful cases (a schedule block naming a practitioner acts beyond a site).
The same predicate serves search, detail, totals, paging and export (AuditQueryService._base), checked below on search,
count and export."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.v2.audit.service import AuditQueryService
from app.v2.clinical.models import EncounterParticipant
from app.v2.identity.audit import AuditWriter
from app.v2.organization.models import (
    ClinicalCode, Location, PractitionerRole, PractitionerService, ProfessionalCredential, Room, Specialty,
)
from app.v2.patients.models import PatientAccountLink
from app.v2.reports.models import ReportVersion
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW, create_user
from tests_v2.l2_support import other_organization
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_audit_outbox_notifications import principal as reader
from tests_v2.test_c09_refusal_audit import clinic  # noqa: F401  (pytest fixture)


def _readers(factory, organization_id, site_id, sister_id, foreign_org):
    base = reader(factory, organization_id=organization_id)
    return {
        "org": base,
        "site": replace(base, location_id=site_id),
        "sister": replace(base, location_id=sister_id),
        "foreign": reader(factory, organization_id=foreign_org),
    }


def _visible(factory, service, who):
    with factory() as db:
        rows, total = service.search(db, who, page_size=100)
    pairs = {(r["target_type"], str(r["target_public_id"])) for r in rows if r["target_public_id"]}
    return pairs, total


def _emit(factory, writer, actor, items):
    with factory.begin() as db:
        for kind, public_id in items:
            writer.append(db, event_code="RESOURCE_LIFECYCLE_CHANGED", outcome="SUCCESS", actor_user_id=actor, target_type=kind,
                          target_public_id=public_id, request_id="c091-q01", metadata={})


@pytest.fixture
def admin(identity_database):
    f = build_scheduling_fixture(identity_database)
    foreign_org, _foreign_site = other_organization(identity_database, "C91F")
    actor = create_user(identity_database, email=f"actor.{uuid4()}@example.com", roles=("HEALTH_MANAGER",))
    with identity_database.begin() as db:
        sister = Location(organization_id=f.organization_id, code="C91S", name="Sede sorella", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(sister); db.flush()
        sister_room = Room(location_id=sister.id, code="S1", name="Sala sorella", room_type="GENERAL", capacity=1, status="ACTIVE",
                           created_at=NOW, updated_at=NOW)
        specialty = db.scalar(select(Specialty))
        db.add(sister_room); db.flush()
        start = datetime(2026, 9, 1, 8, tzinfo=timezone.utc)
        rows = {
            "role_site": db.scalar(select(PractitionerRole).where(PractitionerRole.practitioner_id == f.practitioner_id)),
            "role_org": PractitionerRole(practitioner_id=f.practitioner_id, code="CONSULTANT", specialty_id=specialty.id, location_id=None,
                                         status="ACTIVE", created_at=NOW, updated_at=NOW),
            "role_sister": PractitionerRole(practitioner_id=f.practitioner_id, code="VISITING", specialty_id=specialty.id,
                                            location_id=sister.id, status="ACTIVE", created_at=NOW, updated_at=NOW),
            "service_site": db.scalar(select(PractitionerService).where(PractitionerService.practitioner_id == f.practitioner_id)),
            "credential": db.scalar(select(ProfessionalCredential).where(ProfessionalCredential.practitioner_id == f.practitioner_id)),
            "template_site": db.scalar(select(AvailabilityTemplate).where(AvailabilityTemplate.practitioner_id == f.practitioner_id)),
            "exception_site": AvailabilityException(practitioner_id=f.practitioner_id, location_id=f.location_id, local_date=date(2026, 9, 2),
                                                    local_start=time(8), local_end=time(9), kind="REMOVE", reason="ferie",
                                                    status="ACTIVE", created_at=NOW, updated_at=NOW),
            "closure_site": ClosureDay(organization_id=f.organization_id, location_id=f.location_id, closed_date=date(2026, 12, 8),
                                       reason="chiusura", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "closure_org": ClosureDay(organization_id=f.organization_id, location_id=None, closed_date=date(2026, 12, 25),
                                      reason="chiusura", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "closure_sister": ClosureDay(organization_id=f.organization_id, location_id=sister.id, closed_date=date(2026, 12, 26),
                                         reason="chiusura", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "block_room_site": ScheduleBlock(organization_id=f.organization_id, practitioner_id=None, room_id=f.room_id, starts_at=start,
                                             ends_at=start + timedelta(hours=1), reason="manutenzione", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "block_room_sister": ScheduleBlock(organization_id=f.organization_id, practitioner_id=None, room_id=sister_room.id, starts_at=start,
                                               ends_at=start + timedelta(hours=1), reason="manutenzione", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "block_practitioner": ScheduleBlock(organization_id=f.organization_id, practitioner_id=f.practitioner_id, room_id=f.room_id,
                                                starts_at=start + timedelta(hours=3), ends_at=start + timedelta(hours=4), reason="assenza", status="ACTIVE",
                                                created_at=NOW, updated_at=NOW),
            "link": PatientAccountLink(patient_id=f.patient_id, user_id=None, status="PENDING", created_at=NOW, created_by=actor),
            "code_org": ClinicalCode(organization_id=f.organization_id, category="OBSERVATION", system="urn:c091", code="ORG-1",
                                     version_label="1", display="Codice sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW),
            "code_global": ClinicalCode(organization_id=None, category="OBSERVATION", system="urn:c091", code="GLOBAL-1",
                                        version_label="1", display="Codice globale sintetico", status="ACTIVE", created_at=NOW, updated_at=NOW),
        }
        db.add_all([r for r in rows.values() if r.id is None]); db.flush()
        ids = {k: r.public_id for k, r in rows.items()}
        ids["practitioner"] = f.practitioner_public_id
        ids["specialty"] = specialty.public_id
    kinds = {
        "practitioner": "Practitioner", "credential": "ProfessionalCredential", "role_site": "PractitionerRole", "role_org": "PractitionerRole",
        "role_sister": "PractitionerRole", "service_site": "PractitionerService", "template_site": "AvailabilityTemplate",
        "exception_site": "AvailabilityException", "closure_site": "ClosureDay", "closure_org": "ClosureDay", "closure_sister": "ClosureDay",
        "block_room_site": "ScheduleBlock", "block_room_sister": "ScheduleBlock", "block_practitioner": "ScheduleBlock",
        "link": "PatientAccountLink", "code_org": "ClinicalCode", "code_global": "ClinicalCode", "specialty": "Specialty",
    }
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    _emit(identity_database, writer, actor, [(kinds[k], ids[k]) for k in kinds] + [("User", uuid4()), ("UserRole", uuid4()), ("Session", uuid4())])
    return {"fixture": f, "sister": sister.id, "foreign": foreign_org, "ids": ids, "kinds": kinds, "writer": writer}


ORG_ONLY = {"practitioner", "credential", "role_org", "role_sister", "closure_org", "closure_sister", "block_room_sister",
            "block_practitioner", "link", "code_org"}
SITE = {"role_site", "service_site", "template_site", "exception_site", "closure_site", "block_room_site"}
NEVER = {"code_global", "specialty"}
SISTER = {"role_sister", "closure_sister", "block_room_sister"}


def test_each_administrative_type_is_visible_exactly_where_its_ownership_is_proven(admin, identity_database):
    f, ids, kinds = admin["fixture"], admin["ids"], admin["kinds"]
    service = AuditQueryService(FrozenClock(NOW), admin["writer"])
    who = _readers(identity_database, f.organization_id, f.location_id, admin["sister"], admin["foreign"])
    seen = {name: _visible(identity_database, service, p)[0] for name, p in who.items()}
    expect = {
        "org": SITE | ORG_ONLY,
        "site": SITE,
        "sister": SISTER,
        "foreign": set(),
    }
    for name, keys in expect.items():
        got = {k for k in kinds if (kinds[k], str(ids[k])) in seen[name]}
        assert got == keys, (name, sorted(got ^ keys))
        assert not {k for k in NEVER if (kinds[k], str(ids[k])) in seen[name]}
        assert not {t for t, _ in seen[name]} & {"User", "UserRole", "Session"}


def test_total_paging_and_export_use_the_same_projection(admin, identity_database):
    f = admin["fixture"]
    service = AuditQueryService(FrozenClock(NOW), admin["writer"])
    who = replace(reader(identity_database, organization_id=f.organization_id), location_id=f.location_id)
    with identity_database() as db:
        everything, total = service.search(db, who, page_size=100)
    pages = []
    for page in range(1, total // 2 + 2):
        with identity_database() as db:
            rows, page_total = service.search(db, who, page=page, page_size=2)
        assert page_total == total
        pages += [r["public_id"] for r in rows]
    with identity_database() as db:
        document = service.export(db, who, reason_code="VERIFICA_ACCESSI")
    assert pages == [r["public_id"] for r in everything] and len(pages) == total
    assert [i["public_id"] for i in document["items"]] == pages
    assert document["manifest"]["total_matching"] == total
    site_admin = {(admin["kinds"][k], str(admin["ids"][k])) for k in SITE}
    assert site_admin <= {(r["target_type"], str(r["target_public_id"])) for r in everything}


def test_report_versions_and_encounter_participants_follow_their_encounter(clinic, identity_database):
    from app.v2.clinical.models import Encounter
    from app.v2.reports.models import Report
    foreign_org, _ = other_organization(identity_database, "C91G")
    with identity_database() as db:
        version = db.scalar(select(ReportVersion.public_id).join(Report, Report.id == ReportVersion.report_id)
                            .join(Encounter, Encounter.id == Report.encounter_id).where(Encounter.public_id == clinic["encounter"].public_id))
        participant = db.scalar(select(EncounterParticipant.public_id).join(Encounter, Encounter.id == EncounterParticipant.encounter_id)
                                .where(Encounter.public_id == clinic["encounter"].public_id))
    assert version and participant
    writer = AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY)
    _emit(identity_database, writer, clinic["doctor"].user_id, [("ReportVersion", version), ("EncounterParticipant", participant)])
    service = AuditQueryService(FrozenClock(NOW), writer)
    s = clinic["fixture"]
    with identity_database.begin() as db:
        sister = Location(organization_id=s.organization_id, code="C91T", name="Sede sorella", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(sister); db.flush(); sister_id = sister.id
    who = _readers(identity_database, s.organization_id, s.location_id, sister_id, foreign_org)
    expected = {("ReportVersion", str(version)), ("EncounterParticipant", str(participant))}
    for name, present in (("org", True), ("site", True), ("sister", False), ("foreign", False)):
        pairs = _visible(identity_database, service, who[name])[0]
        assert (expected & pairs) == (expected if present else set()), name
