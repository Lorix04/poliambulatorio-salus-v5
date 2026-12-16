"""R01-E (F24): which practitioners belong to a site, for the Health Manager governance reads.

A practitioner belongs to a site through at least one LIVE link, in force or starting later: a PractitionerRole of the site or
of the whole organization, a PractitionerService of the site, an availability template not ended, an ADD exception not past, a
DOCTOR assignment of the site or of the whole organization. Ended, revoked and historical links do not count, and a care
relationship never does. The perimeter of the site applies to the Health Manager (F24); the other roles holding staff.read
(AUDITOR) keep the previous organization-wide read. The list, its total and every count use `practitioner_scope`, so they cannot follow two perimeters;
the links are tested with EXISTS, so a practitioner with several links is one row. No care-relationship or clinical data.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import DateTime, Date, and_, cast, exists, null, or_, select, union_all
from sqlalchemy.orm import Session as DbSession

from app.v2.authorization.service import Principal
from app.v2.identity.models import Role, UserRole
from app.v2.organization.models import Location, Practitioner, PractitionerRole, PractitionerService, StaffMember
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate


@dataclass(frozen=True, slots=True)
class Moment:
    """The instant of the request and its civil day (organization timezone)."""
    now: datetime
    today: date
    timezone: ZoneInfo

    @classmethod
    def at(cls, now: datetime, timezone_name: str) -> "Moment":
        zone = ZoneInfo(timezone_name)
        return cls(now, now.astimezone(zone).date(), zone)


def site_of(principal: Principal) -> int | None:
    """The site whose practitioners this principal reads, or None when the whole organization is readable."""
    return None if principal.active_role_code == "AUDITOR" else principal.location_id


def not_ended(model, now: datetime):
    return and_(model.status == "ACTIVE", or_(model.valid_until.is_(None), model.valid_until > now))


def _live_links(organization_id: int, moment: Moment):
    """One row per live link: practitioner, site (NULL = whole organization), start as an instant or as a civil day."""
    no_instant, no_day = cast(null(), DateTime(timezone=True)), cast(null(), Date)
    links = union_all(
        select(PractitionerRole.practitioner_id.label("practitioner_id"), PractitionerRole.location_id.label("location_id"),
               PractitionerRole.valid_from.label("starts_at"), no_day.label("starts_on")).where(not_ended(PractitionerRole, moment.now)),
        # A service without a site gives no membership by itself (decision R01-D06).
        select(PractitionerService.practitioner_id, PractitionerService.location_id, PractitionerService.valid_from, no_day)
        .where(not_ended(PractitionerService, moment.now), PractitionerService.location_id.is_not(None)),
        select(AvailabilityTemplate.practitioner_id, AvailabilityTemplate.location_id, no_instant, AvailabilityTemplate.valid_from)
        .where(AvailabilityTemplate.status == "ACTIVE", AvailabilityTemplate.valid_until >= moment.today),
        select(AvailabilityException.practitioner_id, AvailabilityException.location_id, no_instant, AvailabilityException.local_date)
        .where(AvailabilityException.status == "ACTIVE", AvailabilityException.kind == "ADD", AvailabilityException.local_date >= moment.today),
        select(Practitioner.id, UserRole.location_id, UserRole.valid_from, no_day)
        .join(StaffMember, StaffMember.id == Practitioner.staff_member_id).join(UserRole, UserRole.user_id == StaffMember.user_id)
        .join(Role, Role.id == UserRole.role_id)
        .where(Role.code == "DOCTOR", Role.active.is_(True), UserRole.organization_id == organization_id, UserRole.is_current.is_(True),
               UserRole.active.is_(True), or_(UserRole.valid_until.is_(None), UserRole.valid_until > moment.now)),
    ).subquery("links")
    # No constraint ties a link to the organization of its location: a malformed row gives nothing.
    own_site = exists().where(Location.id == links.c.location_id, Location.organization_id == organization_id)
    return select(links).where(or_(links.c.location_id.is_(None), own_site)).subquery("live_links")


def practitioner_scope(principal: Principal, moment: Moment, *, archived: bool = False) -> list:
    """Conditions on Practitioner joined to StaffMember: organization, ordinary or archived, and the site of the principal."""
    gone = or_(Practitioner.status == "ARCHIVED", StaffMember.status == "ARCHIVED")
    conditions = [StaffMember.organization_id == principal.organization_id, gone if archived else ~gone]
    if (site := site_of(principal)) is not None:
        links = _live_links(principal.organization_id, moment)
        conditions.append(exists().where(links.c.practitioner_id == Practitioner.id,
                                         or_(links.c.location_id == site, links.c.location_id.is_(None))))
    return conditions


def site_membership(db: DbSession, principal: Principal, practitioner_id: int, moment: Moment) -> dict[str, object]:
    """CURRENT when a link with the site is in force, otherwise FUTURE with its earliest first day; and whether the
    practitioner also has a link in force with another site, without saying which."""
    links = _live_links(principal.organization_id, moment)
    starts, elsewhere = [], False
    for row in db.execute(select(links).where(links.c.practitioner_id == practitioner_id)):
        start = None
        if row.starts_at is not None and row.starts_at > moment.now:
            start = row.starts_at.astimezone(moment.timezone).date()
        elif row.starts_on is not None and row.starts_on > moment.today:
            start = row.starts_on
        if row.location_id in (None, principal.location_id):
            starts.append(start)
        else:
            elsewhere = elsewhere or start is None
    current = not starts or None in starts
    return {"membership": "CURRENT" if current else "FUTURE", "membership_from": None if current else min(starts).isoformat(),
            "also_at_other_sites": elsewhere}
