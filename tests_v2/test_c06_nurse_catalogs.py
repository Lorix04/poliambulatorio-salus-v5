"""C06 D-15 on the Nurse path (characterization): the controlled-catalog rule of ADR-048 §6 applies to Nurse writes exactly
as to Doctor writes (same service): ACTIVE definition -> value_type and exact unit; INACTIVE -> refused; another
organization's definition ignored; a Nurse correction (CLINICAL_RECORD) is a new write and is validated too. Catalog content
is synthetic test data, not clinical content. D-15 stays OPEN (content awaits clinical validation)."""
from __future__ import annotations

from decimal import Decimal

import pytest

from app.v2.identity.errors import CatalogValidationError
from tests_v2.l2_support import other_organization
from tests_v2.test_c052_catalogs import _define
from tests_v2.test_c06_nurse_participation_races import _context


def _nurse_observe(factory, c, *, unit, value_type="QUANTITY"):
    values = {"QUANTITY": {"value_numeric": Decimal("72")}, "TEXT": {"value_text": "testo"}}[value_type]
    with factory() as db:
        return c["clinical"].create_observation(db, c["nurse"], encounter_public_id=c["encounter"].public_id,
                                                clinical_code_public_id=c["code_id"], value_type=value_type, unit_code=unit,
                                                status="FINAL", request_id=None, **values)


def test_nurse_write_without_definition_is_unchanged(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    assert _nurse_observe(identity_database, c, unit="anything").unit_code == "anything"


def test_nurse_write_follows_an_active_definition(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    _define(identity_database, c["fixture"].organization_id, c["code_id"], units=("/min",))
    assert _nurse_observe(identity_database, c, unit="/min").unit_code == "/min"
    for unit in ("bpm", None):                                   # exact code only: no conversion, no synonym
        with pytest.raises(CatalogValidationError):
            _nurse_observe(identity_database, c, unit=unit)
    with pytest.raises(CatalogValidationError):
        _nurse_observe(identity_database, c, unit=None, value_type="TEXT")


def test_nurse_write_is_refused_by_an_inactive_definition(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    _define(identity_database, c["fixture"].organization_id, c["code_id"], status="INACTIVE", units=("/min",))
    with pytest.raises(CatalogValidationError):
        _nurse_observe(identity_database, c, unit="/min")


def test_another_organizations_definition_never_applies_to_the_nurse(identity_database) -> None:
    c = _context(identity_database, scope="VITAL_SIGNS")
    other_org, _loc = other_organization(identity_database, "C06CAT")
    _define(identity_database, other_org, c["code_id"], status="INACTIVE", units=("/min",))
    assert _nurse_observe(identity_database, c, unit="bpm").unit_code == "bpm"


def test_a_nurse_correction_is_validated_too(identity_database) -> None:
    c = _context(identity_database, scope="CLINICAL_RECORD")      # c["own"] was recorded with "/min" before the definition
    _define(identity_database, c["fixture"].organization_id, c["code_id"], units=("{beats}/min",))
    with identity_database() as db, pytest.raises(CatalogValidationError):
        c["clinical"].correct_observation(db, c["nurse"], public_id=c["own"].public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
                                          value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="/min", request_id=None)
    with identity_database() as db:
        fixed = c["clinical"].correct_observation(db, c["nurse"], public_id=c["own"].public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
                                                  value_type="QUANTITY", value_numeric=Decimal("70"), unit_code="{beats}/min", request_id=None)
    assert fixed.unit_code == "{beats}/min"
