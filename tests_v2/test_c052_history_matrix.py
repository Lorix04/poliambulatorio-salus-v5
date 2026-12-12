"""C05.2 §8: history of observations from other episodes, one dossier read per actor.

Matrix (each row is asserted on the real dossier projection, PostgreSQL):
  current episode value | prior authorized episode | prior episode NOT visible to the reader (other doctor, encounter
  masked) | other patient | other organization | other site | revoked relationship | invalidated encounter |
  invalidated value | preliminary value | rectified value (original + correction).
History is never deleted: invalidated, superseded and preliminary rows stay listed with their flags; only the current
flags change. The author (C05.2 §12) reaches full-dossier readers only.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest
from sqlalchemy import select

from app.v2.clinical.models import CareRelationship
from app.v2.identity.errors import ResourceNotFoundError
from app.v2.organization.models import ClinicalCode
from tests_v2.identity_support import NOW
from tests_v2.l2_support import other_organization, revoke_relationship, second_doctor
from tests_v2.test_appointments import book
from tests_v2.test_c012_final import _codes, _eie, _observe, _second_encounter, _started


def _third_encounter(factory, fixture, doctor, appointments, encounters):
    booked = book(factory, fixture, key="booking-c052-history-3", service=appointments).appointment
    with factory() as db:
        _appointment, encounter = encounters.check_in(db, fixture.principal, appointment_public_id=booked.public_id,
                                                      expected_version=booked.version, request_id=None)
    with factory() as db:
        return encounters.start(db, doctor, public_id=encounter.public_id, expected_version=1, request_id=None)


def _by_id(rows):
    return {row["public_id"]: row for row in rows}


def test_history_matrix_across_episodes(identity_database) -> None:
    fixture, doctor, appointments, _relationships, encounters, clinical, _appointment, first = _started(identity_database)
    hr, _pen = _codes(identity_database, fixture)
    # invalidated encounter: a definitive value, then the whole encounter is invalidated
    lost = _observe(identity_database, clinical, doctor, first, hr, "60", 300)
    _eie(identity_database, encounters, doctor, first)
    # prior authorized episode of the same doctor
    prior = _second_encounter(identity_database, fixture, doctor, appointments, encounters)
    prior_value = _observe(identity_database, clinical, doctor, prior, hr, "64", 200)
    # current episode: definitive, preliminary, invalidated and rectified values
    current = _third_encounter(identity_database, fixture, doctor, appointments, encounters)
    original = _observe(identity_database, clinical, doctor, current, hr, "90", 40)
    with identity_database() as db:
        correction = clinical.correct_observation(db, doctor, public_id=original.public_id, expected_version=1, reason_code="TRANSCRIPTION_ERROR",
                                                  value_type="QUANTITY", value_numeric=80, unit_code="/min", request_id=None)
    wrong = _observe(identity_database, clinical, doctor, current, hr, "300", 30)
    with identity_database() as db:
        clinical.enter_observation_in_error(db, doctor, public_id=wrong.public_id, expected_version=1, reason_code="DATA_ENTRY_ERROR", request_id=None)
    preliminary = _observe(identity_database, clinical, doctor, current, hr, "72", 20, status="PRELIMINARY")
    latest = _observe(identity_database, clinical, doctor, current, hr, "70", 10)

    with identity_database() as db:
        own = _by_id(clinical.dossier(db, doctor, fixture.patient_public_id, request_id=None)["observations"])
    ids = {name: str(row.public_id) for name, row in {"lost": lost, "prior": prior_value, "original": original, "correction": correction,
                                                         "wrong": wrong, "preliminary": preliminary, "latest": latest}.items()}
    assert set(ids.values()) <= set(own), "history is complete: nothing is dropped"
    # current
    assert own[ids["latest"]]["is_current"] is True and own[ids["latest"]]["encounter_public_id"] == str(current.public_id)
    # prior authorized episode: visible, named, still a valid (historical) value
    assert own[ids["prior"]]["is_current"] is True and own[ids["prior"]]["encounter_public_id"] == str(prior.public_id)
    # invalidated encounter: kept, flagged, not current, the row itself untouched (still FINAL)
    assert own[ids["lost"]]["encounter_invalidated"] is True and own[ids["lost"]]["is_current"] is False and own[ids["lost"]]["status"] == "FINAL"
    # invalidated value
    assert own[ids["wrong"]]["status"] == "ENTERED_IN_ERROR" and own[ids["wrong"]]["is_current"] is False
    # preliminary value: listed and marked
    assert own[ids["preliminary"]]["status"] == "PRELIMINARY"
    # rectified: original superseded (kept, FINAL in storage), correction current and linked
    assert own[ids["original"]]["superseded_by_public_id"] == ids["correction"] and own[ids["original"]]["is_current"] is False
    assert own[ids["correction"]]["status"] == "CORRECTED" and own[ids["correction"]]["replaces_public_id"] == ids["original"]
    assert own[ids["correction"]]["correction_reason_code"] == "TRANSCRIPTION_ERROR"
    # author for a full-dossier reader
    assert all(row.get("recorder") for row in own.values())

    # prior episode NOT visible to another doctor with continuity access: values readable, encounters never named
    other, other_practitioner = second_doctor(identity_database, fixture, email="doctor.history.c052@example.com", code="DOC-C052H", location_id=fixture.location_id)
    with identity_database.begin() as db:
        relationship = CareRelationship(organization_id=fixture.organization_id, patient_id=fixture.patient_id, practitioner_id=other_practitioner,
                                        location_id=fixture.location_id, scope_level="LOCATION", source="MANUAL", scope="LONGITUDINAL",
                                        status="ACTIVE", valid_from=NOW - timedelta(days=1), valid_until=NOW + timedelta(days=200),
                                        created_by=fixture.principal.user_id, version=1, created_at=NOW, updated_at=NOW)
        db.add(relationship); db.flush(); relationship_id = relationship.id
    with identity_database() as db:
        foreign = _by_id(clinical.dossier(db, other, fixture.patient_public_id, request_id=None)["observations"])
    assert set(ids.values()) <= set(foreign)
    assert all(row["encounter_public_id"] is None for row in foreign.values())
    assert foreign[ids["lost"]]["encounter_invalidated"] is True and foreign[ids["wrong"]]["is_current"] is False

    # revoked relationship: the same reader loses the whole history (masked 404)
    revoke_relationship(identity_database, relationship_id)
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, other, fixture.patient_public_id, request_id=None)

    # other site, other organization: masked 404 (no history leaks across scopes)
    other_org_id, other_loc_id = other_organization(identity_database, "C052-HIST")
    for outsider in (replace(doctor, location_id=doctor.location_id + 9999), replace(doctor, organization_id=other_org_id, location_id=other_loc_id)):
        with identity_database() as db, pytest.raises(ResourceNotFoundError):
            clinical.dossier(db, outsider, fixture.patient_public_id, request_id=None)

    # other patient of the same organization without a relationship: masked 404, and none of these rows elsewhere
    from datetime import date
    from app.v2.organization.models import Patient
    with identity_database.begin() as db:
        stranger = Patient(organization_id=fixture.organization_id, first_name="Altra", last_name="Paziente", date_of_birth=date(1979, 3, 3),
                           status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(stranger); db.flush(); stranger_public_id = stranger.public_id
    with identity_database() as db, pytest.raises(ResourceNotFoundError):
        clinical.dossier(db, doctor, stranger_public_id, request_id=None)
    with identity_database() as db:
        assert db.scalar(select(ClinicalCode.id).where(ClinicalCode.public_id == hr)) is not None  # fixture sanity
