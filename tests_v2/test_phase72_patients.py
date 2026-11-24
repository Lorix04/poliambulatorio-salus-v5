from datetime import date

from app.v2.identity.audit import AuditWriter
from app.v2.organization.models import Patient
from app.v2.organization.service import OrganizationService
from app.v2.shared.clock import FrozenClock
from tests_v2.identity_support import AUDIT_HMAC_KEY, NOW
from tests_v2.scheduling_support import build_scheduling_fixture


def test_reception_patient_search_with_combined_name(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    service = OrganizationService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with identity_database() as db:
        for query in ("  lUiGia   VERDI  ", "verdi luigia"):
            rows, total = service.list_patients(db, fixture.principal, 1, 25, query)
            assert total == 1
            assert rows[0].public_id == fixture.patient_public_id


def test_reception_applies_filters_and_order_before_pagination(identity_database):
    fixture = build_scheduling_fixture(identity_database)
    service = OrganizationService(FrozenClock(NOW), AuditWriter(FrozenClock(NOW), audit_ip_hmac_key=AUDIT_HMAC_KEY))
    with identity_database.begin() as db:
        for index in range(86):
            db.add(Patient(
                organization_id=fixture.organization_id, first_name="Alba", last_name=f"Collaudo {index:03}",
                date_of_birth=date(2000 - index, 1, 1), email=f"a{index}@example.test",
                status="DECEASED" if index in (65, 70, 80) else "ARCHIVED" if index == 85 else "ACTIVE",
                created_at=NOW, updated_at=NOW,
            ))
    with identity_database() as db:
        for page_number, last_name in [(1, "Collaudo 080"), (2, "Collaudo 070"), (3, "Collaudo 065")]:
            rows, total = service.list_patients(
                db, fixture.principal, page_number, 1, "alba", status="DECEASED", sort="dob",
            )
            assert total == 3 and [row.last_name for row in rows] == [last_name]
        for query, expected in [("a85@example.test", 0), ("a84@example.test", 1), ("%", 0)]:
            _, total = service.list_patients(db, fixture.principal, 1, 25, query)
            assert total == expected
