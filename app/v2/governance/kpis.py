"""C07 final closure, EXT-C07-05: server-side aggregates of the Health Manager overview (counts only).

The credential categories are exactly those of the overview (frontend/v2/js/manager-logic.mjs credentialSummary,
INT-03 / RV01-4 / RV-C07-07 F5); "in force" is the booking rule (scheduling/service.py credential_is_bookable), never
a second copy of it. The two implementations are checked against one case table (tests_v2/c07f_credential_cases.json).
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.organization.models import HealthcareService, Location, Practitioner, ProfessionalCredential, Room, StaffMember
from app.v2.scheduling.service import credential_is_bookable

CREDENTIAL_HORIZON_DAYS = 30
CREDENTIAL_CATEGORIES = ("expired", "expiring", "not_in_force", "unverified", "without")


def credential_category(credentials, today: date, horizon: int = CREDENTIAL_HORIZON_DAYS) -> str:
    """One practitioner's category on a civil day (Europe/Rome):
    - without: no credential registered;
    - in force (not reported): bookable today and the cover reachable through contiguous VALID verified credentials ends
      after today + horizon;
    - expiring: bookable today and that cover ends within today + horizon (a renewal starting the day after the current
      end extends it; a gap, a revoked or an unverified renewal does not);
    - unverified: none bookable, but a VALID unverified credential covers today;
    - expired: none bookable and one has lapsed (status EXPIRED, or a VALID one ended before today);
    - not_in_force: none bookable and none lapsed (only revoked, pending or future credentials)."""
    if not credentials:
        return "without"
    covers_today = [row for row in credentials if row.valid_from <= today <= row.valid_until]
    in_force = [row for row in credentials if credential_is_bookable(row, today)]
    if not in_force:
        if any(row.status == "VALID" and row.verified_at is None for row in covers_today):
            return "unverified"
        lapsed = any(row.status == "EXPIRED" or (row.status == "VALID" and row.valid_until < today) for row in credentials)
        return "expired" if lapsed else "not_in_force"
    valid = [row for row in credentials if row.status == "VALID" and row.verified_at is not None]
    cover = max(row.valid_until for row in in_force)
    extended = True
    while extended:
        extended = False
        for row in valid:
            if row.valid_until > cover and row.valid_from <= cover + timedelta(days=1):
                cover, extended = row.valid_until, True
    return "expiring" if cover <= today + timedelta(days=horizon) else "in_force"


def credential_counts(db: DbSession, principal: Principal, *, now, timezone_name: str) -> dict[str, object]:
    """Counts per category over the practitioners of GET /governance/practitioners (same organization scope)."""
    today = now.astimezone(ZoneInfo(timezone_name)).date()
    practitioner_ids = list(db.scalars(select(Practitioner.id).join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
                                       .where(StaffMember.organization_id == principal.organization_id)))
    by_practitioner = defaultdict(list)
    if practitioner_ids:
        for row in db.scalars(select(ProfessionalCredential).where(ProfessionalCredential.practitioner_id.in_(practitioner_ids))):
            by_practitioner[row.practitioner_id].append(row)
    counts = dict.fromkeys(CREDENTIAL_CATEGORIES, 0)
    for practitioner_id in practitioner_ids:
        category = credential_category(by_practitioner[practitioner_id], today)
        if category in counts:
            counts[category] += 1
    return {"local_date": today.isoformat(), "horizon_days": CREDENTIAL_HORIZON_DAYS, "counts": counts,
            "total": len(practitioner_ids)}


def structure_counts(db: DbSession, principal: Principal) -> dict[str, int]:
    """Totals of the structure indicator, one key per list the principal may already read, same scope as the lists."""
    def total(statement) -> int:
        return int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)

    result: dict[str, int] = {}
    if "organization.read" in principal.permissions:
        locations = select(Location.id).where(Location.organization_id == principal.organization_id)
        rooms = select(Room.id).join(Location, Location.id == Room.location_id).where(Location.organization_id == principal.organization_id)
        if principal.location_id is not None:
            locations = locations.where(Location.id == principal.location_id)
            rooms = rooms.where(Location.id == principal.location_id)
        result["locations"], result["rooms"] = total(locations), total(rooms)
    if "catalog.manage" in principal.permissions:
        result["services"] = total(select(HealthcareService.id).where(HealthcareService.organization_id == principal.organization_id))
    if "staff.read" in principal.permissions:
        result["practitioners"] = total(select(Practitioner.id).join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
                                        .where(StaffMember.organization_id == principal.organization_id))
    return result
