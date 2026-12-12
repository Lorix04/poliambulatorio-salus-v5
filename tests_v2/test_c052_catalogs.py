"""C05.2 ADR-048 §6 / D-15: controlled catalogs (observation_definitions + units, report_types), per organization.

Additive contract: a write is validated only when the caller's organization has a definition for that code; ACTIVE
means value_type must match and, when units are listed, the unit must be one of them (exact UCUM code, no conversion,
no ranges or thresholds); INACTIVE refuses new writes (422 VALIDATION_ERROR). Without a definition the legacy behaviour
is unchanged and legacy rows are never touched. Catalog content here is synthetic test data, not clinical content.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.v2.clinical.models import ObservationDefinition, ObservationDefinitionUnit, ReportType
from app.v2.clinical.report_context import ClinicalReportContext
from app.v2.identity.errors import CatalogValidationError
from app.v2.organization.models import ClinicalCode
from app.v2.reports.service import ReportService
from tests_v2.l2_support import other_organization
from tests_v2.test_clinical_record import start_context


def _define(factory, organization_id, code_public_id, *, value_type="QUANTITY", status="ACTIVE", units=("mm[Hg]",)):
    with factory.begin() as db:
        code_id = db.scalar(select(ClinicalCode.id).where(ClinicalCode.public_id == code_public_id))
        definition = ObservationDefinition(organization_id=organization_id, clinical_code_id=code_id, value_type=value_type, status=status)
        db.add(definition); db.flush()
        for unit in units:
            db.add(ObservationDefinitionUnit(definition_id=definition.id, unit_code=unit))


def _observe(factory, clinical, doctor, encounter, code_id, *, unit="mm[Hg]", value_type="QUANTITY"):
    values = {"QUANTITY": {"value_numeric": Decimal("120")}, "TEXT": {"value_text": "testo"}}[value_type]
    with factory() as db:
        return clinical.create_observation(db, doctor, encounter_public_id=encounter.public_id, clinical_code_public_id=code_id,
                                           value_type=value_type, unit_code=unit, status="FINAL", request_id=None, **values)


def test_without_a_definition_the_legacy_behaviour_is_unchanged(identity_database) -> None:
    fixture, doctor, _e, clinical, encounter, code_id, _a = start_context(identity_database)
    assert _observe(identity_database, clinical, doctor, encounter, code_id, unit="anything").unit_code == "anything"


def test_an_active_definition_validates_type_and_unit(identity_database) -> None:
    fixture, doctor, _e, clinical, encounter, code_id, _a = start_context(identity_database)
    _define(identity_database, fixture.organization_id, code_id)
    assert _observe(identity_database, clinical, doctor, encounter, code_id).unit_code == "mm[Hg]"
    with pytest.raises(CatalogValidationError):
        _observe(identity_database, clinical, doctor, encounter, code_id, unit="mmHg")  # exact UCUM code, no conversion
    with pytest.raises(CatalogValidationError):
        _observe(identity_database, clinical, doctor, encounter, code_id, unit=None)
    with pytest.raises(CatalogValidationError):
        _observe(identity_database, clinical, doctor, encounter, code_id, value_type="TEXT", unit=None)


def test_a_correction_is_a_new_write_and_is_validated_too(identity_database) -> None:
    fixture, doctor, _e, clinical, encounter, code_id, _a = start_context(identity_database)
    first = _observe(identity_database, clinical, doctor, encounter, code_id, unit="legacy")  # recorded before the definition
    _define(identity_database, fixture.organization_id, code_id)
    with identity_database() as db, pytest.raises(CatalogValidationError):
        clinical.correct_observation(db, doctor, public_id=first.public_id, expected_version=1, reason_code="UNIT_ERROR",
                                     value_type="QUANTITY", value_numeric=Decimal("121"), unit_code="legacy", request_id=None)
    with identity_database() as db:
        fixed = clinical.correct_observation(db, doctor, public_id=first.public_id, expected_version=1, reason_code="UNIT_ERROR",
                                             value_type="QUANTITY", value_numeric=Decimal("121"), unit_code="mm[Hg]", request_id=None)
    assert fixed.unit_code == "mm[Hg]"
    with identity_database() as db:  # the legacy row is untouched
        from app.v2.clinical.models import Observation
        assert db.scalar(select(Observation.unit_code).where(Observation.public_id == first.public_id)) == "legacy"


def test_an_inactive_definition_refuses_new_writes(identity_database) -> None:
    fixture, doctor, _e, clinical, encounter, code_id, _a = start_context(identity_database)
    _define(identity_database, fixture.organization_id, code_id, status="INACTIVE")
    with pytest.raises(CatalogValidationError):
        _observe(identity_database, clinical, doctor, encounter, code_id)


def test_another_organizations_definition_is_ignored(identity_database) -> None:
    fixture, doctor, _e, clinical, encounter, code_id, _a = start_context(identity_database)
    other_org, _loc = other_organization(identity_database, "C052CAT")
    _define(identity_database, other_org, code_id, status="INACTIVE")
    assert _observe(identity_database, clinical, doctor, encounter, code_id, unit="anything").unit_code == "anything"


def _reports(encounters, clinical):
    return ReportService(encounters.clock, encounters.audit, ClinicalReportContext(encounters, clinical.relationships))


@pytest.mark.parametrize(("status", "allowed"), [(None, True), ("ACTIVE", True), ("INACTIVE", False)])
def test_report_types_follow_the_same_rule(identity_database, status, allowed) -> None:
    fixture, doctor, encounters, clinical, encounter, _code, _a = start_context(identity_database)
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read"})
    if status:
        with identity_database.begin() as db:
            db.add(ReportType(organization_id=fixture.organization_id, code="VISIT_REPORT", label="Referto di visita (demo)", status=status))
    reports = _reports(encounters, clinical)
    with identity_database() as db:
        if allowed:
            assert reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="VISIT_REPORT", body="Sintetico", request_id=None).report_type == "VISIT_REPORT"
        else:
            with pytest.raises(CatalogValidationError):
                reports.create(db, doctor, encounter_public_id=encounter.public_id, report_type="VISIT_REPORT", body="Sintetico", request_id=None)


def test_the_qa_seed_is_idempotent_and_exercises_both_paths(identity_database) -> None:
    from scripts.seed_c052_catalogs_qa import DEMO_CODE, seed_catalogs
    from tests_v2.identity_support import NOW
    fixture, doctor, encounters, clinical, encounter, _code, _a = start_context(identity_database)
    with identity_database.begin() as db:
        first = seed_catalogs(db, fixture.organization_id, NOW)
    with identity_database.begin() as db:
        again = seed_catalogs(db, fixture.organization_id, NOW)
    assert first == {"codes": 1, "definitions": 1, "units": 1, "report_types": 2} and set(again.values()) == {0}
    with identity_database() as db:
        demo = db.scalar(select(ClinicalCode.public_id).where(ClinicalCode.code == DEMO_CODE))
    assert _observe(identity_database, clinical, doctor, encounter, demo, unit="/min").unit_code == "/min"
    with pytest.raises(CatalogValidationError):
        _observe(identity_database, clinical, doctor, encounter, demo, unit="bpm")
    doctor = replace(doctor, permissions=doctor.permissions | {"report.manage", "report.read"})
    with identity_database() as db, pytest.raises(CatalogValidationError):
        _reports(encounters, clinical).create(db, doctor, encounter_public_id=encounter.public_id, report_type="QA_RETIRED_TYPE", body="Sintetico", request_id=None)
