"""Deterministic Phase 5/6 PostgreSQL test data without touching V1."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal
from uuid import UUID

from sqlalchemy import select

from app.v2.authorization.service import Principal
from app.v2.identity.models import User, UserRole
from app.v2.organization.models import (
    HealthcareService,
    Location,
    Organization,
    Patient,
    Practitioner,
    PractitionerRole,
    PractitionerService,
    ProfessionalCredential,
    Room,
    Specialty,
    StaffMember,
)
from app.v2.scheduling.models import AvailabilityTemplate
from tests_v2.identity_support import NOW, create_user


@dataclass(frozen=True)
class SchedulingFixture:
    organization_id: int
    organization_public_id: UUID
    location_id: int
    location_public_id: UUID
    room_id: int
    room_public_id: UUID
    second_room_id: int
    second_room_public_id: UUID
    service_id: int
    service_public_id: UUID
    patient_id: int
    patient_public_id: UUID
    practitioner_id: int
    practitioner_public_id: UUID
    principal: Principal
    local_day: date


def build_scheduling_fixture(factory, *, role: str = "RECEPTION") -> SchedulingFixture:
    user_id = create_user(factory, email=f"{role.lower()}.scheduling@example.com", roles=(role,))
    local_day = date(2026, 8, 31)
    with factory.begin() as db:
        user = db.get(User, user_id)
        user_role = db.scalar(select(UserRole).where(UserRole.user_id == user_id))
        organization = Organization(
            code="SALUS-SCHED",
            name="Salus Scheduling",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(organization)
        db.flush()
        location = Location(
            organization_id=organization.id,
            code="RM",
            name="Roma",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(location)
        db.flush()
        room = Room(
            public_id=UUID("00000000-0000-4000-8000-000000000011"),
            location_id=location.id,
            code="R1",
            name="Room 1",
            room_type="GENERAL",
            capacity=1,
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        second_room = Room(
            public_id=UUID("00000000-0000-4000-8000-000000000012"),
            location_id=location.id,
            code="R2",
            name="Room 2",
            room_type="GENERAL",
            capacity=1,
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        specialty = Specialty(
            code="CARD",
            normalized_name="cardiology",
            name="Cardiology",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add_all([room, second_room, specialty])
        db.flush()
        service = HealthcareService(
            organization_id=organization.id,
            specialty_id=specialty.id,
            code="VISIT",
            name="Specialist visit",
            duration_minutes=30,
            buffer_before_minutes=5,
            buffer_after_minutes=10,
            required_room_type="GENERAL",
            price_amount=Decimal("75.00"),
            price_currency="EUR",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        patient = Patient(
            organization_id=organization.id,
            first_name="Luigia",
            last_name="Verdi",
            date_of_birth=date(1985, 5, 6),
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add_all([service, patient])
        db.flush()
        staff = StaffMember(
            organization_id=organization.id,
            employee_code="DOC-1",
            first_name="Ada",
            last_name="Lovelace",
            email="doctor.scheduling@example.com",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(staff)
        db.flush()
        practitioner = Practitioner(
            public_id=UUID("00000000-0000-4000-8000-000000000021"),
            staff_member_id=staff.id,
            registration_scheme="OMCEO",
            registration_number="ROMA-1",
            status="ACTIVE",
            created_at=NOW,
            updated_at=NOW,
        )
        db.add(practitioner)
        db.flush()
        db.add_all(
            [
                PractitionerRole(
                    practitioner_id=practitioner.id,
                    code="SPECIALIST",
                    specialty_id=specialty.id,
                    location_id=location.id,
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                ProfessionalCredential(
                    practitioner_id=practitioner.id,
                    issuer="OMCEO Roma",
                    credential_number="CRED-1",
                    valid_from=date(2020, 1, 1),
                    valid_until=date(2030, 1, 1),
                    verified_at=NOW,
                    status="VALID",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                PractitionerService(
                    practitioner_id=practitioner.id,
                    healthcare_service_id=service.id,
                    location_id=location.id,
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                ),
                AvailabilityTemplate(
                    practitioner_id=practitioner.id,
                    location_id=location.id,
                    healthcare_service_id=service.id,
                    weekday=local_day.weekday(),
                    local_start=time(8, 0),
                    local_end=time(12, 0),
                    valid_from=local_day,
                    valid_until=date(2027, 12, 31),
                    status="ACTIVE",
                    created_at=NOW,
                    updated_at=NOW,
                ),
            ]
        )
        user_role.organization_id = organization.id
        user_role.location_id = location.id
        principal = Principal(
            user_id=user.id,
            user_public_id=user.public_id,
            session_id=None,
            active_user_role_id=user_role.id,
            active_role_code=role,
            permissions=frozenset(
                {
                    "appointment.search",
                    "appointment.create",
                    "appointment.manage",
                    "appointment.check_in",
                    "organization.manage",
                }
            ),
            organization_id=organization.id,
            location_id=location.id,
        )
        db.flush()
        return SchedulingFixture(
            organization.id,
            organization.public_id,
            location.id,
            location.public_id,
            room.id,
            room.public_id,
            second_room.id,
            second_room.public_id,
            service.id,
            service.public_id,
            patient.id,
            patient.public_id,
            practitioner.id,
            practitioner.public_id,
            principal,
            local_day,
        )
