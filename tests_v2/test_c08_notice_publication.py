"""C08 N9: one way to put a privacy notice in force. The demo generator and the V1 importer used to insert a PUBLISHED row
directly; they now use the same function as the API: advisory lock of the organization first, then the notices in force, then
the publication, and a refusal instead of a second notice or of a silent retirement."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest
from sqlalchemy import event, select, text

from app.v2.demo.generator import generate_demo_dataset
from app.v2.identity.errors import PrivacyNoticeCurrentChangedError
from app.v2.migration.v1_import import migrate_v1_copy
from app.v2.organization.models import Organization
from app.v2.privacy.models import PrivacyNoticeVersion
from app.v2.privacy.service import publication_key, put_in_force
from tests_v2.identity_support import NOW, create_user
from tests_v2.test_c06_nurse_participation_races import _wait_for_lock_wait
from tests_v2.test_demo_data import REFERENCE
from tests_v2.test_v1_migration import REFERENCE as V1_REFERENCE, _write_mapping, _write_source, migration_database  # noqa: F401


@contextmanager
def recorded(engine):
    seen = []

    def record(conn, cursor, statement, parameters, context, many):
        if "pg_advisory_xact_lock" in statement:
            seen.append(("lock", next(iter(parameters.values())) if isinstance(parameters, dict) else parameters[0]))
        elif "privacy_notice_versions" in statement and statement.lstrip().startswith(("INSERT", "UPDATE")):
            seen.append((statement.split()[0], str(parameters)))
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _published_under_the_lock(factory, seen):
    """The lock of that organization comes first; the row is inserted as a draft and then published."""
    with factory() as db:
        organization, notice = db.execute(select(Organization, PrivacyNoticeVersion).join(
            PrivacyNoticeVersion, PrivacyNoticeVersion.organization_id == Organization.id)).one()
        assert (notice.status, notice.retired_at) == ("PUBLISHED", None) and notice.published_at is not None
        key = publication_key(organization.id)
    position = seen.index(("lock", key))
    publication = next(i for i, (kind, values) in enumerate(seen) if kind != "lock" and "PUBLISHED" in values)
    assert position < publication, seen


def test_the_demo_generator_publishes_under_the_lock(identity_database, owner_settings, tmp_path):
    with recorded(identity_database.kw["bind"]) as seen:
        generate_demo_dataset(owner_settings, identity_database, seed=11, reference_time=REFERENCE, storage_root=tmp_path)
    _published_under_the_lock(identity_database, seen)


def test_the_v1_importer_publishes_under_the_lock(migration_database, tmp_path):  # noqa: F811
    settings, factory = migration_database
    source, mapping = tmp_path / "source.db", tmp_path / "mapping.json"
    source_hash = _write_source(source); _write_mapping(mapping)
    with recorded(factory.kw["bind"]) as seen:
        migrate_v1_copy(settings, factory, source_copy=source, expected_source_sha256=source_hash, mapping_path=mapping, reference_time=V1_REFERENCE)
    _published_under_the_lock(factory, seen)


def _organization(factory):
    author = create_user(factory, email="notice.author@example.com", roles=("HEALTH_MANAGER",))
    with factory.begin() as db:
        row = Organization(code="N9", name="Organizzazione N9", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(row); db.flush()
        return row.id, author


def _draft(db, where, code):
    row = PrivacyNoticeVersion(organization_id=where[0], created_by=where[1], version_code=code, title="Informativa di prova", body="Testo di prova.",
                               status="DRAFT", created_at=NOW)
    db.add(row); db.flush()
    return row


def test_an_offline_publication_never_replaces_a_notice_in_force(identity_database):
    where = _organization(identity_database)
    with identity_database() as db, db.begin():
        put_in_force(db, _draft(db, where, "ONE"), now=NOW, expected_current=None)
    with pytest.raises(PrivacyNoticeCurrentChangedError), identity_database() as db, db.begin():
        put_in_force(db, _draft(db, where, "TWO"), now=NOW, expected_current=None)
    with identity_database() as db:
        assert db.execute(select(PrivacyNoticeVersion.version_code, PrivacyNoticeVersion.status)).all() == [("ONE", "PUBLISHED")]


def test_two_first_publications_wait_for_each_other_and_only_one_wins(identity_database):
    where = _organization(identity_database)

    def publish(code):
        with identity_database() as db, db.begin():
            put_in_force(db, _draft(db, where, code), now=NOW, expected_current=None)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with identity_database() as db, db.begin():
            put_in_force(db, _draft(db, where, "ONE"), now=NOW, expected_current=None)
            waiting = pool.submit(publish, "TWO")
            assert _wait_for_lock_wait(identity_database, db.scalar(text("SELECT pg_backend_pid()"))), "the second publication did not wait"
        assert isinstance(waiting.exception(timeout=10), PrivacyNoticeCurrentChangedError)
    with identity_database() as db:
        assert db.scalars(select(PrivacyNoticeVersion.version_code)).all() == ["ONE"]
