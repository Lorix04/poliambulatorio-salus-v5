"""C05.2 ADR-048 §6 / D-15: QA/demo-only seed of the controlled catalogs (never a migration, never production).

Content is synthetic and labelled as demo: one synthetic observation code per organization with an exact UCUM unit, and
the report type the Doctor UI already uses (VISIT_REPORT) plus an INACTIVE demo type to exercise the refusal path.
No ranges, thresholds or conversions. This seed does NOT resolve D-15 (clinical content pending, matrix M12).
Guards: APP_ENV=test, the full test-database guard, a database named salus_test_*, and SALUS_QA_CATALOG_SEED=1.
Idempotent: existing rows are left untouched.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import select

from app.v2.clinical.models import ObservationDefinition, ObservationDefinitionUnit, ReportType
from app.v2.organization.models import ClinicalCode, Organization

DEMO_CODE = "QA-CAT-HR"
DEMO_REPORT_TYPES = (("VISIT_REPORT", "Referto di visita (demo)", "ACTIVE"), ("QA_RETIRED_TYPE", "Tipo dismesso (demo)", "INACTIVE"))


def seed_catalogs(db, organization_id: int, now: datetime) -> dict[str, int]:
    created = {"codes": 0, "definitions": 0, "units": 0, "report_types": 0}
    code = db.scalar(select(ClinicalCode).where(ClinicalCode.organization_id == organization_id, ClinicalCode.code == DEMO_CODE))
    if code is None:
        code = ClinicalCode(organization_id=organization_id, category="VITAL", system="urn:salus:qa-catalog", code=DEMO_CODE, version_label="1",
                            display="Frequenza cardiaca (demo catalogo)", status="ACTIVE", created_at=now, updated_at=now)
        db.add(code); db.flush(); created["codes"] += 1
    definition = db.scalar(select(ObservationDefinition).where(ObservationDefinition.organization_id == organization_id,
                                                               ObservationDefinition.clinical_code_id == code.id))
    if definition is None:
        definition = ObservationDefinition(organization_id=organization_id, clinical_code_id=code.id, value_type="QUANTITY", status="ACTIVE")
        db.add(definition); db.flush(); created["definitions"] += 1
        db.add(ObservationDefinitionUnit(definition_id=definition.id, unit_code="/min")); created["units"] += 1
    for type_code, label, status in DEMO_REPORT_TYPES:
        if db.scalar(select(ReportType.id).where(ReportType.organization_id == organization_id, ReportType.code == type_code)) is None:
            db.add(ReportType(organization_id=organization_id, code=type_code, label=label, status=status)); created["report_types"] += 1
    return created


def main() -> int:
    from app.v2.platform.config import AppEnvironment, load_settings
    from app.v2.platform.database import create_session_factory, create_v2_engine
    from app.v2.platform.safety import require_safe_test_database

    if os.environ.get("SALUS_QA_CATALOG_SEED") != "1":
        raise RuntimeError("QA catalog seed marker absent; refusing to seed")
    settings = load_settings(env_file=None)
    require_safe_test_database(settings)
    database = settings.sqlalchemy_url().database or ""
    if settings.app_env is not AppEnvironment.TEST or not database.startswith("salus_test"):
        raise RuntimeError("Only APP_ENV=test and a salus_test_* database are allowed")
    factory = create_session_factory(create_v2_engine(settings))
    now = datetime.now(timezone.utc).replace(microsecond=0)
    with factory.begin() as db:
        for organization_id in db.scalars(select(Organization.id).order_by(Organization.id)):
            print(organization_id, seed_catalogs(db, organization_id, now))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
