"""C04.2 review L06 (independent review of the C04/C04.1 test adaptations): coverage restored where an adaptation moved the
assertion to another layer.

- item 2: `test_reports_documents.py` now gets 401 from the session guard after a revocation, so the object-level ACTIVE-link
  checks of the report and document services were no longer exercised. They are tested here with a Patient principal built
  by hand (no session guard in the way).
- item 11: `_patient_display` (session header name) returns nothing without an ACTIVE link; over HTTP that branch is no
  longer reachable (a PATIENT without an ACTIVE link gets no session), so it is tested directly.
Real PostgreSQL (guarded test database). Synthetic data only.
"""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest
from sqlalchemy import select

from app.v2.identity.api import _patient_display
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.identity.models import User
from app.v2.patients.models import PatientAccountLink
from tests_v2.identity_support import NOW
from tests_v2.l2_support import PDF, documents_for, role_permissions, upload_to_current_version
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_privacy_core import scoped_principal
from tests_v2.test_reports_documents import change, setup_report


def _linked_patient(factory, fixture, author_id):
    patient = scoped_principal(factory, fixture, "PATIENT", role_permissions(factory, "PATIENT"))
    with factory.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient.user_id, status="ACTIVE", created_at=NOW,
                                  created_by=author_id, activated_at=NOW))
    return replace(patient, location_id=None)


def _revoke(factory, user_id):
    with factory.begin() as db:
        link = db.scalar(select(PatientAccountLink).where(PatientAccountLink.user_id == user_id))
        link.status, link.revoked_at = "REVOKED", NOW


def test_a_revoked_link_hides_the_released_report_and_its_document_at_service_level(identity_database, tmp_path):
    fixture, author, reports, row = setup_report(identity_database)
    documents = documents_for(reports, tmp_path)
    row = change(identity_database, reports, author, row, "finalize")
    document = upload_to_current_version(identity_database, documents, author, row)
    reception = replace(fixture.principal, permissions=fixture.principal.permissions | {"document.upload", "document.read"})
    with identity_database() as db:  # a document linked to the Patient itself (documents/service.py Patient target)
        administrative = UUID(documents.upload(db, reception, target_type="Patient", target_public_id=fixture.patient_public_id,
                                               kind="ADMINISTRATIVE", category="CONSENT", data=PDF, filename="consent.pdf",
                                               declared_mime="application/pdf")["public_id"])
    patient = _linked_patient(identity_database, fixture, author.user_id)
    with identity_database() as db:  # control: with the ACTIVE link everything is reachable
        assert reports.read(db, patient, row.public_id) is not None
    for public_id in (document, administrative):
        with identity_database() as db:
            assert documents.download(db, patient, public_id, acknowledge_invalidated=False) is not None
    _revoke(identity_database, patient.user_id)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        reports.read(db, patient, row.public_id)
    for public_id in (document, administrative):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            documents.download(db, patient, public_id, acknowledge_invalidated=False)


@pytest.mark.parametrize("status", ["REVOKED", "PENDING"])
def test_the_session_display_name_needs_an_active_link(identity_database, status):
    fixture = build_scheduling_fixture(identity_database)
    patient = scoped_principal(identity_database, fixture, "PATIENT", set())
    with identity_database.begin() as db:
        db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient.user_id, status="ACTIVE", created_at=NOW,
                                  created_by=fixture.principal.user_id, activated_at=NOW))
    with identity_database() as db:
        public_id = db.get(User, patient.user_id).public_id
        assert _patient_display(db, public_id) == {"display_name": "Luigia Verdi", "first_name": "Luigia"}
    with identity_database.begin() as db:
        link = db.scalar(select(PatientAccountLink).where(PatientAccountLink.user_id == patient.user_id))
        if status == "REVOKED":
            link.status, link.revoked_at = "REVOKED", NOW
        else:  # the partial unique index allows one live link: revoke, then a new PENDING row for the same account
            link.status, link.revoked_at = "REVOKED", NOW
            db.flush()
            db.add(PatientAccountLink(patient_id=fixture.patient_id, user_id=patient.user_id, status="PENDING",
                                      created_at=NOW, created_by=fixture.principal.user_id))
    with identity_database() as db:
        assert _patient_display(db, public_id) == {"display_name": None, "first_name": None}
