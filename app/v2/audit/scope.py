"""Fail-closed ownership predicates for historical audit metadata.

AuditEvent predates scope snapshots. Resolve immutable target ownership, never
the actor's current assignment. Events whose scope cannot be proven are omitted
from scoped Auditor query/export; security-only SysAdmin policy is separate.

C09.1 (decision C09-Q01, option B): administrative targets are added where ownership follows from the target row or from
an immutable chain (columns set at creation and never reassigned by the services). The organization Auditor reads every
such type; the site Auditor only the types recording its own site on the row (a NULL site is organization-level). Still
excluded: identity targets (User, Session, UserRole: a person's perimeter at a date), global catalogue rows (Specialty,
ClinicalCode without organization); for the site Auditor also blocks naming a practitioner (they act beyond a site).
"""
from sqlalchemy import and_, false, or_, select

from app.v2.appointments.models import Appointment
from app.v2.clinical.models import Encounter, EncounterParticipant
from app.v2.clinical.models import Allergy, CareRelationship, MedicationStatement, Observation, Problem
from app.v2.clinical.care_relationships import relationship_scope
from app.v2.documents.models import Document
from app.v2.identity.models import AuditEvent
from app.v2.organization.models import (
    ClinicalCode, HealthcareService, Location, Organization, Patient, Practitioner, PractitionerRole, PractitionerService,
    ProfessionalCredential, Room, StaffMember,
)
from app.v2.patients.models import PatientAccountLink
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.reports.models import Report, ReportVersion
from app.v2.scheduling.models import AvailabilityException, AvailabilityTemplate, ClosureDay, ScheduleBlock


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

    # C09.1 Q01-B, site-aware types. Report versions and participants are owned through their immutable encounter.
    participants = select(EncounterParticipant.public_id).join(Encounter, Encounter.id == EncounterParticipant.encounter_id).where(
        Encounter.organization_id == organization)
    versions = select(ReportVersion.public_id).join(Report, Report.id == ReportVersion.report_id).join(
        Encounter, Encounter.id == Report.encounter_id).where(Report.organization_id == organization, Encounter.organization_id == organization)
    if location is not None:
        participants = participants.where(Encounter.location_id == location)
        versions = versions.where(Encounter.location_id == location)
    target('EncounterParticipant', participants)
    target('ReportVersion', versions)
    # Availability rules: the site is a NOT NULL column and the organization is that of the site.
    for model in (AvailabilityTemplate, AvailabilityException):
        rules = select(model.public_id).join(Location, Location.id == model.location_id).where(Location.organization_id == organization)
        if location is not None:
            rules = rules.where(model.location_id == location)
        target(model.__name__, rules)
    # A practitioner's role or enabled service names its site at creation; a NULL site is organization-wide.
    for model in (PractitionerRole, PractitionerService):
        assigned = select(model.public_id).join(Practitioner, Practitioner.id == model.practitioner_id).join(
            StaffMember, StaffMember.id == Practitioner.staff_member_id).where(StaffMember.organization_id == organization)
        if location is not None:
            assigned = assigned.where(model.location_id == location)
        target(model.__name__, assigned)
    closures = select(ClosureDay.public_id).where(ClosureDay.organization_id == organization)
    blocks = select(ScheduleBlock.public_id).where(ScheduleBlock.organization_id == organization)
    if location is not None:
        closures = closures.where(ClosureDay.location_id == location)
        blocks = blocks.join(Room, Room.id == ScheduleBlock.room_id).where(Room.location_id == location, ScheduleBlock.practitioner_id.is_(None))
    target('ClosureDay', closures)
    target('ScheduleBlock', blocks)

    # Org-wide targets do not prove a particular site's historical access.
    if location is None:
        target('Organization', select(Organization.public_id).where(Organization.id == organization))
        for model in (Patient, StaffMember, HealthcareService, PrivacyNoticeVersion, Document):
            target(model.__name__, select(model.public_id).where(model.organization_id == organization))
        for model in (Allergy, Problem, MedicationStatement):
            target(model.__name__, select(model.public_id).join(Patient, Patient.id == model.patient_id).where(
                model.encounter_id.is_(None), Patient.organization_id == organization))
        # C09.1 Q01-B, organization-only types: no site on the row.
        target('Practitioner', select(Practitioner.public_id).join(StaffMember, StaffMember.id == Practitioner.staff_member_id).where(
            StaffMember.organization_id == organization))
        target('ProfessionalCredential', select(ProfessionalCredential.public_id).join(
            Practitioner, Practitioner.id == ProfessionalCredential.practitioner_id).join(
            StaffMember, StaffMember.id == Practitioner.staff_member_id).where(StaffMember.organization_id == organization))
        target('PatientAccountLink', select(PatientAccountLink.public_id).join(Patient, Patient.id == PatientAccountLink.patient_id).where(
            Patient.organization_id == organization))
        target('ClinicalCode', select(ClinicalCode.public_id).where(ClinicalCode.organization_id == organization))

    return or_(*predicates)
