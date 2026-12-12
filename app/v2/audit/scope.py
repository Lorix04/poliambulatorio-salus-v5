"""Fail-closed ownership predicates for historical audit metadata.

AuditEvent predates scope snapshots. Resolve immutable target ownership, never
the actor's current assignment. Events whose scope cannot be proven are omitted
from scoped Auditor query/export; security-only SysAdmin policy is separate.
"""
from sqlalchemy import and_, false, or_, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import Encounter
from app.v2.clinical.models import Allergy, CareRelationship, MedicationStatement, Observation, Problem
from app.v2.clinical.care_relationships import relationship_scope
from app.v2.documents.models import Document
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import (
    HealthcareService, Location, Organization, Patient, Room, StaffMember,
)
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.reports.models import Report


def auditor_scope(principal):
    if principal.organization_id is None:
        return false()

    organization = principal.organization_id
    location = principal.location_id
    predicates = []

    def target(kind, ids):
        predicates.append(and_(AuditEvent.target_type == kind, AuditEvent.target_public_id.in_(ids)))

    # These resources carry an authoritative physical location.
    for model in (Appointment, Encounter):
        ids = select(model.public_id).where(model.organization_id == organization)
        if location is not None:
            ids = ids.where(model.location_id == location)
        target(model.__name__, ids)
    reports = select(Report.public_id).join(Encounter, Encounter.id == Report.encounter_id).where(
        Report.organization_id == organization, Encounter.organization_id == organization,
    )
    if location is not None:
        reports = reports.where(Encounter.location_id == location)
    target('Report', reports)
    observations = select(Observation.public_id).join(Encounter, Encounter.id == Observation.encounter_id).where(Encounter.organization_id == organization)
    if location is not None:
        observations = observations.where(Encounter.location_id == location)
    target('Observation', observations)
    # C05.2 C052-AUD-01: allergies, problems and medications are owned like Observation, through their immutable origin
    # encounter; an assertion without an origin encounter (patient level) cannot prove a site and is organization-wide only.
    for model in (Allergy, Problem, MedicationStatement):
        owned = select(model.public_id).join(Encounter, Encounter.id == model.encounter_id).where(Encounter.organization_id == organization)
        if location is not None:
            owned = owned.where(Encounter.location_id == location)
        target(model.__name__, owned)
    target('CareRelationship', select(CareRelationship.public_id).where(relationship_scope(organization, location)))
    locations = select(Location.public_id).where(Location.organization_id == organization)
    rooms = select(Room.public_id).join(Location, Location.id == Room.location_id).where(Location.organization_id == organization)
    if location is not None:
        locations = locations.where(Location.id == location)
        rooms = rooms.where(Location.id == location)
    target('Location', locations)
    target('Room', rooms)

    # Org-wide targets do not prove a particular site's historical access.
    if location is None:
        target('Organization', select(Organization.public_id).where(Organization.id == organization))
        for model in (Patient, StaffMember, HealthcareService, PrivacyNoticeVersion, Document):
            target(model.__name__, select(model.public_id).where(model.organization_id == organization))
        for model in (Allergy, Problem, MedicationStatement):
            target(model.__name__, select(model.public_id).join(Patient, Patient.id == model.patient_id).where(
                model.encounter_id.is_(None), Patient.organization_id == organization))

    return or_(*predicates)
