"""C05.2 ADR-048 §6 / D-15: server validation against the per-organization controlled catalogs.

Additive: a write is checked only when the caller's organization has a definition for that code. ACTIVE: the value type
must match and, when units are listed, the unit must be exactly one of them (no conversion, no ranges, no thresholds).
INACTIVE: new writes are refused. No definition: legacy behaviour. Catalog content is a QA/demo seed (M12 pending).
"""
from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from app.v2.clinical.models import ObservationDefinition, ObservationDefinitionUnit, ReportType
from app.v2.identity.errors import CatalogValidationError


def check_observation(db: DbSession, *, organization_id: int | None, clinical_code_id: int, value_type: str, unit_code: str | None) -> None:
    if organization_id is None:
        return
    definition = db.scalar(select(ObservationDefinition).where(
        ObservationDefinition.organization_id == organization_id, ObservationDefinition.clinical_code_id == clinical_code_id))
    if definition is None:
        return
    if definition.status != "ACTIVE" or definition.value_type != value_type:
        raise CatalogValidationError()
    units = set(db.scalars(select(ObservationDefinitionUnit.unit_code).where(ObservationDefinitionUnit.definition_id == definition.id)))
    if units and unit_code not in units:
        raise CatalogValidationError()


def check_report_type(db: DbSession, *, organization_id: int | None, code: str) -> None:
    if organization_id is None:
        return
    status = db.scalar(select(ReportType.status).where(ReportType.organization_id == organization_id, ReportType.code == code))
    if status is not None and status != "ACTIVE":
        raise CatalogValidationError()
