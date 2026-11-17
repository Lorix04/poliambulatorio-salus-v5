"""Minimized, site-scoped projections of persisted scheduling rules."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Annotated, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.v2.authorization.service import Principal
from app.v2.organization.models import HealthcareService, Location, Practitioner, Room, StaffMember
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock
from app.v2.shared.pagination import PageParams, page_response


class AvailabilityRuleQuery(PageParams):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["template", "exception", "closure", "block"]
    location_public_id: UUID | None = None
    practitioner_public_id: UUID | None = None
    room_public_id: UUID | None = None
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def check_filters(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not follow date_to")
        if self.practitioner_public_id and self.kind not in {"template", "exception"}:
            raise ValueError("practitioner_public_id is only valid for template and exception")
        if self.room_public_id and self.kind != "block":
            raise ValueError("room_public_id is only valid for block")
        return self


class AvailabilityRuleResource(BaseModel):
    public_id: UUID
    name: str


class AvailabilityRuleBase(BaseModel):
    public_id: UUID
    location: AvailabilityRuleResource
    status: str


class PractitionerRule(AvailabilityRuleBase):
    practitioner: AvailabilityRuleResource
    service_name: str | None
    local_start: time
    local_end: time


class AvailabilityTemplateRead(PractitionerRule):
    kind: Literal["template"]
    weekday: int
    valid_from: date
    valid_until: date


class AvailabilityExceptionRead(PractitionerRule):
    kind: Literal["exception"]
    effect: Literal["ADD", "REMOVE"]
    local_date: date


class ClosureDayRead(AvailabilityRuleBase):
    kind: Literal["closure"]
    closed_date: date


class ScheduleBlockRead(AvailabilityRuleBase):
    kind: Literal["block"]
    room: AvailabilityRuleResource
    starts_at: AwareDatetime
    ends_at: AwareDatetime


AvailabilityRuleRead = Annotated[
    AvailabilityTemplateRead | AvailabilityExceptionRead | ClosureDayRead | ScheduleBlockRead,
    Field(discriminator="kind"),
]


class AvailabilityRuleLinks(BaseModel):
    previous: str | None
    next: str | None


class AvailabilityRulePage(BaseModel):
    items: list[AvailabilityRuleRead]
    page: int
    page_size: int
    total: int
    links: AvailabilityRuleLinks
    timezone: str


def _practitioner_rules(filters: AvailabilityRuleQuery, organization_id: int):
    if filters.kind == "template":
        model = AvailabilityTemplate
        date_columns = (model.weekday, model.valid_from, model.valid_until)
        first, last = model.valid_from, model.valid_until
    else:
        model = AvailabilityException
        date_columns = (model.local_date, model.kind.label("effect"))
        first = last = model.local_date
    statement = (
        select(Practitioner.public_id.label("resource_public_id"),
               (StaffMember.first_name + " " + StaffMember.last_name).label("resource_name"),
               HealthcareService.name.label("service_name"), model.local_start, model.local_end, *date_columns)
        .select_from(model)
        .join(Location, Location.id == model.location_id)
        .join(Practitioner, Practitioner.id == model.practitioner_id)
        .join(StaffMember, StaffMember.id == Practitioner.staff_member_id)
        .outerjoin(HealthcareService, and_(HealthcareService.id == model.healthcare_service_id,
                                          HealthcareService.organization_id == organization_id))
        .where(StaffMember.organization_id == organization_id,
               or_(model.healthcare_service_id.is_(None), HealthcareService.id.is_not(None)))
    )
    if filters.practitioner_public_id:
        statement = statement.where(Practitioner.public_id == filters.practitioner_public_id)
    if filters.date_from:
        statement = statement.where(last >= filters.date_from)
    if filters.date_to:
        statement = statement.where(first <= filters.date_to)
    return model, statement


def _site_closures(filters: AvailabilityRuleQuery, organization_id: int):
    model = ClosureDay
    statement = (
        select(model.closed_date).select_from(model).join(Location, Location.id == model.location_id)
        .where(model.organization_id == organization_id, model.room_id.is_(None))
    )
    if filters.date_from:
        statement = statement.where(model.closed_date >= filters.date_from)
    if filters.date_to:
        statement = statement.where(model.closed_date <= filters.date_to)
    return model, statement


def _room_blocks(filters: AvailabilityRuleQuery, organization_id: int, timezone_name: str):
    model = ScheduleBlock
    statement = (
        select(Room.public_id.label("resource_public_id"), Room.name.label("resource_name"),
               model.starts_at, model.ends_at)
        .select_from(model).join(Room, Room.id == model.room_id).join(Location, Location.id == Room.location_id)
        .where(model.organization_id == organization_id, model.practitioner_id.is_(None))
    )
    if filters.room_public_id:
        statement = statement.where(Room.public_id == filters.room_public_id)
    zone = ZoneInfo(timezone_name)
    if filters.date_from:
        statement = statement.where(model.ends_at > datetime.combine(filters.date_from, time.min, zone))
    if filters.date_to and filters.date_to < date.max:
        next_day = filters.date_to + timedelta(days=1)
        statement = statement.where(model.starts_at < datetime.combine(next_day, time.min, zone))
    return model, statement


def _project(kind, row):
    data = dict(row)
    data["kind"] = kind
    data["location"] = {"public_id": data.pop("location_public_id"), "name": data.pop("location_name")}
    if kind != "closure":
        key = "room" if kind == "block" else "practitioner"
        data[key] = {"public_id": data.pop("resource_public_id"), "name": data.pop("resource_name")}
    return data


def read_availability_rules(
    db: Session, principal: Principal, request: Request, filters: AvailabilityRuleQuery, timezone_name: str,
) -> dict[str, object]:
    def envelope(items, total):
        return {**page_response(request, items, page=filters.page, page_size=filters.page_size, total=total),
                "timezone": timezone_name}

    organization_id = principal.organization_id
    if organization_id is None:
        return envelope([], 0)
    if filters.kind == "closure":
        model, statement = _site_closures(filters, organization_id)
    elif filters.kind == "block":
        model, statement = _room_blocks(filters, organization_id, timezone_name)
    else:
        model, statement = _practitioner_rules(filters, organization_id)
    statement = statement.add_columns(
        model.public_id, model.status, Location.public_id.label("location_public_id"),
        Location.name.label("location_name"),
    ).where(Location.organization_id == organization_id)
    if principal.location_id is not None:
        statement = statement.where(Location.id == principal.location_id)
    if filters.location_public_id:
        statement = statement.where(Location.public_id == filters.location_public_id)
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    offset = (filters.page - 1) * filters.page_size
    if offset >= total:
        return envelope([], total)
    rows = db.execute(
        statement.order_by(model.created_at.desc(), model.id.desc())
        .offset(offset).limit(filters.page_size)
    ).mappings()
    return envelope([_project(filters.kind, row) for row in rows], total)
