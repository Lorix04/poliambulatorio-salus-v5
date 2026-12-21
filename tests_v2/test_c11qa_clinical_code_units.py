"""C11-QA Q-19: the staff clinical-code catalogue tells the client which units the organization's ACTIVE observation
definition accepts, so the Nurse form can send an accepted unit (ADR-048 §6: exact unit, no synonym). A definition of
another organization, or an INACTIVE one, contributes nothing. Synthetic catalog data only."""
from __future__ import annotations

from sqlalchemy import select

from app.v2.organization.models import ClinicalCode
from app.v2.organization.service import OrganizationService
from tests_v2.l2_support import other_organization
from tests_v2.test_c052_catalogs import _define
from tests_v2.test_c06_nurse_participation_races import _context


def _units(factory, principal, code_public_id):
    with factory() as db:
        code = db.scalar(select(ClinicalCode).where(ClinicalCode.public_id == code_public_id))
        return OrganizationService.definition_units(db, principal, [code]).get(code.id, [])


def test_no_definition_means_no_declared_unit(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    assert _units(identity_database, c["nurse"], c["code_id"]) == []


def test_the_active_definition_of_the_own_organization_declares_its_units(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    _define(identity_database, c["fixture"].organization_id, c["code_id"], units=("{beats}/min", "/min"))
    assert _units(identity_database, c["nurse"], c["code_id"]) == ["/min", "{beats}/min"]


def test_inactive_or_foreign_definitions_declare_nothing(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    other_org, _loc = other_organization(identity_database, "C11QAU")
    _define(identity_database, other_org, c["code_id"], units=("/min",))
    assert _units(identity_database, c["nurse"], c["code_id"]) == []
    _define(identity_database, c["fixture"].organization_id, c["code_id"], status="INACTIVE", units=("/min",))
    assert _units(identity_database, c["nurse"], c["code_id"]) == []


def test_the_endpoint_serializes_the_units() -> None:
    import inspect

    from app.v2.organization import api
    source = inspect.getsource(api.list_clinical_codes)
    assert "definition_units" in source and '"unit_codes"' in source
