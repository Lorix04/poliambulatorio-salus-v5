"""Lotto 2 / B5 (F-A): clinical isolation matrix on the report, attachment, list and dossier projections.

One FINAL report with an attachment on encounter E1 (organization O1, site A, patient P) and a second encounter E2 of the same
patient. Every row states who asks and what the server must answer; each row id is reported in LOTTO_2_MULTISITE_MATRIX.csv.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.v2.clinical.service import ClinicalRecordService
from app.v2.identity.errors import ForbiddenError, ResourceNotFoundError
from tests_v2.l2_support import (documents_for, encounter_of, end_assignments, longitudinal, nurse, other_location,
                                 other_organization, revoke_relationship, role_permissions, second_doctor, upload_to_current_version)
from tests_v2.test_c012_final import _second_encounter
from tests_v2.test_reports_documents import PDF, change, setup_report

ALLOW, DENY = "ALLOW", "DENY"
DENIED = (ResourceNotFoundError, ForbiddenError)


def _world(factory, tmp_path):
    fixture, author, reports, row = setup_report(factory)
    documents = documents_for(reports, tmp_path)
    row = change(factory, reports, author, row, "finalize")
    document = upload_to_current_version(factory, documents, author, row)
    e1 = encounter_of(factory, row)
    site_b, _ = other_location(factory, fixture.organization_id, "MX-B")
    org2, org2_site = other_organization(factory, "MX-ORG2")
    clinical = ClinicalRecordService(reports.clock, reports.audit, reports.clinical.encounters, reports.clinical.relationships)
    return dict(fixture=fixture, author=author, reports=reports, documents=documents, row=row, document=document, e1=e1,
                site_b=site_b, org2=org2, org2_site=org2_site, clinical=clinical)


def _actor(factory, w, case):
    f, author = w["fixture"], w["author"]
    if case == "author_single_site":
        return author
    if case == "author_multi_site_operator":
        return replace(author, location_id=None)
    if case == "author_assigned_to_site_b":
        return replace(author, location_id=w["site_b"])
    if case == "author_with_principal_of_org2":
        return replace(author, organization_id=w["org2"], location_id=w["org2_site"])
    if case.startswith("doctor2_"):
        doc2, practitioner = second_doctor(factory, f, email=f"{case}@example.com", code=case[:16].upper(), location_id=f.location_id)
        if case == "doctor2_no_relationship":
            return doc2
        site = w["site_b"] if "site_b" in case else None
        rel = longitudinal(factory, f, practitioner, location_id=site)
        if case == "doctor2_longitudinal_revoked":
            revoke_relationship(factory, rel)
        if case == "doctor2_longitudinal_site_b_multi_site_operator":
            return replace(doc2, location_id=None)
        return doc2
    if case == "doctor_of_org2":
        doc3, _ = second_doctor(factory, f, email="org2.doctor@example.com", code="ORG2-DOC", location_id=w["org2_site"], organization_id=w["org2"])
        return doc3
    if case.startswith("nurse_"):
        scope = {"nurse_clinical_record": "CLINICAL_RECORD", "nurse_vital_signs": "VITAL_SIGNS", "nurse_clinical_record_site_b": "CLINICAL_RECORD",
                 "nurse_clinical_record_ended": "CLINICAL_RECORD", "nurse_unassigned": None}.get(case)
        if case == "nurse_clinical_record_other_encounter":
            e2 = _second_encounter(factory, f, author, w["reports"].clinical.encounters.appointments, w["reports"].clinical.encounters)
            return nurse(factory, f, e2, "CLINICAL_RECORD", email=f"{case}@example.com", code="N-OTHER-E")
        n = nurse(factory, f, w["e1"], scope, email=f"{case}@example.com", code=case[-12:].upper())
        if case == "nurse_clinical_record_ended":
            end_assignments(factory, w["e1"])
        if case == "nurse_clinical_record_site_b":
            n = replace(n, location_id=w["site_b"])
        return n
    role = {"reception": "RECEPTION", "health_manager": "HEALTH_MANAGER", "auditor": "AUDITOR", "sysadmin": "SYSADMIN"}[case]
    return replace(f.principal, active_role_code=role, permissions=role_permissions(factory, role))


MATRIX = [
    # case id,                                              report, document
    ("author_single_site",                                  ALLOW, ALLOW),
    ("author_multi_site_operator",                          ALLOW, ALLOW),
    ("author_assigned_to_site_b",                           DENY,  DENY),
    ("author_with_principal_of_org2",                       DENY,  DENY),
    ("doctor2_longitudinal_site_a",                         ALLOW, ALLOW),
    ("doctor2_longitudinal_revoked",                        DENY,  DENY),
    ("doctor2_longitudinal_site_b",                         DENY,  DENY),   # F-A fix (relationship site scope)
    ("doctor2_longitudinal_site_b_multi_site_operator",     ALLOW, ALLOW),  # same rule as the dossier for org-wide operators
    ("doctor2_no_relationship",                             DENY,  DENY),
    ("doctor_of_org2",                                      DENY,  DENY),
    ("nurse_clinical_record",                               ALLOW, ALLOW),
    ("nurse_vital_signs",                                   DENY,  DENY),
    ("nurse_clinical_record_site_b",                        DENY,  DENY),
    ("nurse_clinical_record_ended",                         DENY,  DENY),
    ("nurse_clinical_record_other_encounter",               DENY,  DENY),
    ("nurse_unassigned",                                    DENY,  DENY),
    ("reception",                                           DENY,  DENY),
    ("health_manager",                                      DENY,  DENY),
    ("auditor",                                             DENY,  DENY),
    ("sysadmin",                                            DENY,  DENY),
]


@pytest.mark.parametrize("case,report_expected,document_expected", MATRIX, ids=[m[0] for m in MATRIX])
def test_isolation_matrix(identity_database, tmp_path, case, report_expected, document_expected) -> None:
    w = _world(identity_database, tmp_path)
    actor = _actor(identity_database, w, case)
    reports, documents, row, document = w["reports"], w["documents"], w["row"], w["document"]
    if report_expected == ALLOW:
        with identity_database() as db:
            assert reports.read(db, actor, row.public_id)["status"] == "FINAL"
    else:
        with identity_database() as db, pytest.raises(DENIED):
            reports.read(db, actor, row.public_id)
    if document_expected == ALLOW:
        with identity_database() as db:
            assert documents.download(db, actor, document)[0] == PDF
    else:
        with identity_database() as db, pytest.raises(DENIED):
            documents.download(db, actor, document)
    # the list never shows what the detail refuses, and never counts it
    if actor.active_role_code in {"DOCTOR", "NURSE"}:
        try:
            with identity_database() as db:
                items, total = reports.list(db, actor, page=1, page_size=100)
        except DENIED:
            items, total = [], 0
        listed = {item["public_id"] for item in items}
        assert total == len(items)
        if report_expected == DENY:
            assert str(row.public_id) not in listed
