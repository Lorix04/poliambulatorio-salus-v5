"""Real PostgreSQL regressions for explicit manual care-location snapshots."""
from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy.exc import IntegrityError

from app.v2.clinical.models import CareRelationship
from app.v2.identity.errors import CareLocationRequiredError, ResourceNotFoundError
from app.v2.organization.models import Location, Organization, Practitioner, StaffMember
from app.v2.identity.models import UserRole
from tests_v2.identity_support import NOW
from tests_v2.scheduling_support import build_scheduling_fixture
from tests_v2.test_encounters import phase9_services


def grant(factory, fixture, service, manager, **extra):
    with factory() as db:
        return service.create_longitudinal(db, manager, patient_public_id=fixture.patient_public_id,
            practitioner_public_id=fixture.practitioner_public_id, activation='NOW', valid_from=None,
            valid_until=NOW+timedelta(days=30),reason_code='CONTINUITY_OF_CARE',**extra)


def link_doctor(factory, fixture, location):
    """C07 DEC-C07-03 (setup only): a new manual grant requires the recipient practitioner to hold a current DOCTOR
    assignment; link the fixture practitioner to the fixture DOCTOR user with the given site (None = organization-wide)."""
    with factory.begin() as db:
        practitioner=db.get(Practitioner,fixture.practitioner_id)
        db.get(StaffMember,practitioner.staff_member_id).user_id=fixture.principal.user_id
        assignment=db.get(UserRole,fixture.principal.active_user_role_id)
        assignment.organization_id=fixture.organization_id;assignment.location_id=location


def manager_for(fixture, location=None):
    return replace(fixture.principal, active_role_code='HEALTH_MANAGER',
        permissions=frozenset({'care_relationship.manage'}), location_id=location)


def test_manual_continuity_snapshots_creator_site_and_denies_another_site(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR');_,service,_=phase9_services()
    link_doctor(identity_database,f,f.location_id)
    row=grant(identity_database,f,service,manager_for(f,f.location_id))
    assert (row.scope_level,row.location_id)==('LOCATION',f.location_id)
    with identity_database() as db:
        assert 'continuity.read' in service.effective_capabilities(db,patient_id=f.patient_id,practitioner_id=f.practitioner_id,organization_id=f.organization_id,location_id=f.location_id)
        assert 'continuity.read' not in service.effective_capabilities(db,patient_id=f.patient_id,practitioner_id=f.practitioner_id,organization_id=f.organization_id,location_id=f.location_id+1000)


def test_orgwide_creator_snapshots_current_doctor_site_and_rejects_mismatch(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR');_,service,_=phase9_services()
    with identity_database.begin() as db:
        practitioner=db.get(Practitioner,f.practitioner_id)
        db.get(StaffMember,practitioner.staff_member_id).user_id=f.principal.user_id
        assignment=db.get(UserRole,f.principal.active_user_role_id)
        assignment.organization_id=f.organization_id;assignment.location_id=f.location_id
    row=grant(identity_database,f,service,manager_for(f))
    assert (row.scope_level,row.location_id)==('LOCATION',f.location_id)
    with identity_database.begin() as db:
        other=Location(organization_id=f.organization_id,code='OTHER',name='Other synthetic site',status='ACTIVE',created_at=NOW,updated_at=NOW)
        db.add(other);db.flush();public_id=other.public_id
    with pytest.raises(ResourceNotFoundError):
        grant(identity_database,f,service,manager_for(f),location_public_id=public_id)


def test_legacy_manual_unresolved_scope_does_not_grant_clinical_access(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR');_,service,_=phase9_services()
    with identity_database.begin() as db:
        row=CareRelationship(organization_id=f.organization_id,patient_id=f.patient_id,practitioner_id=f.practitioner_id,
            source='MANUAL',scope='LONGITUDINAL',status='ACTIVE',valid_from=NOW,valid_until=NOW+timedelta(days=30),
            created_by=f.principal.user_id,created_at=NOW,updated_at=NOW)
        db.add(row);db.flush();assert row.scope_level=='UNRESOLVED'
    with identity_database() as db:
        assert 'continuity.read' not in service.effective_capabilities(db,patient_id=f.patient_id,practitioner_id=f.practitioner_id,organization_id=f.organization_id)


def test_database_rejects_a_scope_snapshot_pointing_to_another_organization(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR')
    with identity_database.begin() as db:
        org=Organization(code='QA-FOREIGN',name='Foreign synthetic',status='ACTIVE',created_at=NOW,updated_at=NOW)
        db.add(org);db.flush();location=Location(organization_id=org.id,code='QA-FOREIGN',name='Foreign synthetic',status='ACTIVE',created_at=NOW,updated_at=NOW)
        db.add(location);db.flush();site_id=location.id
    with pytest.raises(IntegrityError),identity_database.begin() as db:
        db.add(CareRelationship(organization_id=f.organization_id,location_id=site_id,scope_level='LOCATION',patient_id=f.patient_id,
            practitioner_id=f.practitioner_id,source='MANUAL',scope='LONGITUDINAL',status='ACTIVE',valid_from=NOW,
            valid_until=NOW+timedelta(days=30),created_by=f.principal.user_id,created_at=NOW,updated_at=NOW));db.flush()


def test_implicit_scope_cannot_create_a_grant_at_an_inactive_site(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR');_,service,_=phase9_services()
    with identity_database.begin() as db:
        db.get(Location,f.location_id).status='INACTIVE'
    with pytest.raises(ResourceNotFoundError):
        grant(identity_database,f,service,manager_for(f,f.location_id))


def test_unbounded_creator_and_target_must_select_a_site_instead_of_implicit_global_grant(identity_database):
    f=build_scheduling_fixture(identity_database,role='DOCTOR');_,service,_=phase9_services()
    link_doctor(identity_database,f,None)
    with pytest.raises(CareLocationRequiredError):
        grant(identity_database,f,service,manager_for(f))
    row=grant(identity_database,f,service,manager_for(f),location_public_id=f.location_public_id)
    assert (row.scope_level,row.location_id)==('LOCATION',f.location_id)
