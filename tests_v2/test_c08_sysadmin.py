"""C08-C: SYSADMIN account administration: documented audit events, refusals audited, no unknown or free-text field, invitation
state, and two administrators acting on each other (the last one able to act always remains)."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, BrokenBarrierError
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select

from app.v2.identity.models import AuditEvent, Invitation, Session, User, UserRole
from app.v2.organization.models import Location, Organization
from tests_v2.identity_support import NOW, create_user
from tests_v2.mfa_support import mutation_headers
from tests_v2.test_c07f_i7_practitioner_reasons import SITE_HM, _signed, i7  # noqa: F401
from tests_v2.test_identity_api import identity_app, login

ROOT = "/api/v2/admin/users"
ONE, TWO, STAFF = "sysadmin.one@example.com", "sysadmin.two@example.com", "doctor.c08@example.com"


class Console:
    def __init__(self, client, email=ONE):
        self.client = client
        self.headers = mutation_headers(login(client, email).json()["data"]["csrf_token"])

    def etag(self, public_id):
        return self.client.get(f"{ROOT}/{public_id}").headers["ETag"]

    def status(self, public_id, status, reason="ACCESS_REVIEW", etag=None, **extra):
        return self.client.patch(f"{ROOT}/{public_id}/status", headers={**self.headers, "If-Match": etag or self.etag(public_id)},
                                 json={"status": status, "reason_code": reason, **extra})


@pytest.fixture
def world(identity_database, runtime_settings):
    ids = {email: create_user(identity_database, email=email, roles=(role,)) for email, role in ((ONE, "SYSADMIN"), (TWO, "SYSADMIN"), (STAFF, "DOCTOR"))}
    with identity_database.begin() as db:
        organization = Organization(code="C08", name="Organizzazione C08", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(organization); db.flush()
        db.scalar(select(UserRole).where(UserRole.user_id == ids[STAFF])).organization_id = organization.id
        ids["organization"] = str(organization.public_id)
        ids["public"] = {email: str(db.get(User, ids[email]).public_id) for email in (ONE, TWO, STAFF)}
    with TestClient(identity_app(runtime_settings)) as client:
        yield identity_database, ids, Console(client), client


def _events(factory, code):
    with factory() as db:
        return db.execute(select(AuditEvent.target_public_id, AuditEvent.metadata_json).where(AuditEvent.event_code == code).order_by(AuditEvent.id)).all()


# ---- audit events --------------------------------------------------------------------------------------------------------
def test_an_unlocked_account_is_audited_as_unlocked_and_a_reinstated_one_as_reenabled(world):
    """state-machines.md (User): LOCKED->ACTIVE is USER_UNLOCKED, SUSPENDED->ACTIVE is USER_REENABLED."""
    factory, ids, console, _ = world
    target = ids["public"][STAFF]
    for status in ("LOCKED", "ACTIVE", "SUSPENDED", "ACTIVE"):
        assert console.status(target, status).status_code == 200
    assert [len(_events(factory, code)) for code in ("USER_LOCKED", "USER_UNLOCKED", "USER_SUSPENDED", "USER_REENABLED")] == [1, 1, 1, 1]


def test_the_security_events_include_the_password_changes(world):
    """Own password changes, successful or not, are security events like the resets (audit-policy.md)."""
    factory, ids, _, client = world
    with factory.begin() as db:
        for code in ("PASSWORD_CHANGED", "PASSWORD_CHANGE_FAILED", "ENCOUNTER_STARTED"):
            db.add(AuditEvent(event_code=code, outcome="SUCCESS", actor_user_id=ids[STAFF], target_type="User", occurred_at=NOW,
                              metadata_json={}, schema_version=1))
    listed = client.get("/api/v2/audit-events", params={"page_size": 100})
    assert listed.status_code == 200, listed.text
    codes = {row["event_code"] for row in listed.json()["items"]}
    assert {"PASSWORD_CHANGED", "PASSWORD_CHANGE_FAILED"} <= codes and "ENCOUNTER_STARTED" not in codes


COMMANDS = {
    "status": ("PATCH", "status", {"status": "SUSPENDED", "reason_code": "ACCESS_REVIEW"}, "identity.user.manage"),
    "roles": ("POST", "roles", {"role_code": "DOCTOR", "reason_code": "JOB_CHANGE"}, "identity.user_role.manage"),
    "sessions": ("POST", "sessions/revoke", None, "identity.session.manage"),
}


@pytest.mark.parametrize("name", COMMANDS)
@pytest.mark.parametrize("target, status, reason", [("self", 403, "SELF_TARGET"), ("unknown", 404, "OUT_OF_SCOPE")])
def test_a_refused_privileged_command_is_audited(world, name, target, status, reason):
    factory, ids, console, client = world
    method, path, body, permission = COMMANDS[name]
    public_id = ids["public"][ONE] if target == "self" else str(uuid4())
    if body is not None and name == "roles":
        body = {**body, "organization_public_id": ids["organization"]}
    answer = client.request(method, f"{ROOT}/{public_id}/{path}", json=body, headers={**console.headers, "If-Match": f'"user:{public_id}:1"'})
    assert answer.status_code == status, answer.text
    denied = [(str(row.target_public_id), row.metadata_json) for row in _events(factory, "ACCESS_DENIED")]
    assert denied == [(public_id, {"permission_code": permission, "reason_code": reason})]


def test_an_account_outside_the_scope_is_refused_and_audited_like_an_unknown_one(world):
    factory, ids, _, client = world
    with factory.begin() as db:            # administrator bound to the organization; the other administrator is outside it
        organization = db.scalar(select(Organization))
        db.scalar(select(UserRole).where(UserRole.user_id == ids[ONE])).organization_id = organization.id
    console = Console(client)
    outside, unknown = ids["public"][TWO], str(uuid4())
    answers = [console.status(public_id, "SUSPENDED", etag=f'"user:{public_id}:1"') for public_id in (outside, unknown)]
    assert [(r.status_code, r.json()["code"]) for r in answers] == [(404, "RESOURCE_NOT_FOUND")] * 2
    assert [(str(r.target_public_id), r.metadata_json["reason_code"]) for r in _events(factory, "ACCESS_DENIED")] == [(outside, "OUT_OF_SCOPE"), (unknown, "OUT_OF_SCOPE")]


def test_a_conflict_or_a_stale_version_is_not_an_access_denial(world):
    factory, ids, console, _ = world
    target = ids["public"][STAFF]
    assert console.status(target, "SUSPENDED", etag=f'"user:{target}:9"').status_code == 412
    assert console.status(target, "INVITED").status_code == 409
    assert _events(factory, "ACCESS_DENIED") == []


# ---- input -----------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("reason", ["Assenza per malattia di Mario", "minuscolo", "1ABC", "A-B"])
def test_the_reason_of_a_status_change_is_a_code_and_never_free_text(world, reason):
    factory, ids, console, _ = world
    assert console.status(ids["public"][STAFF], "SUSPENDED", reason).status_code == 422
    assert _events(factory, "USER_SUSPENDED") == []


def test_unknown_fields_are_refused(world):
    """Mass assignment: a field the contract does not know is an error, not something silently ignored."""
    _, ids, console, client = world
    target = ids["public"][STAFF]
    status = console.status(target, "SUSPENDED", version=9)
    role = client.post(f"{ROOT}/{target}/roles", headers={**console.headers, "If-Match": console.etag(target)},
                       json={"role_code": "DOCTOR", "organization_public_id": ids["organization"], "reason_code": "JOB_CHANGE", "permissions": ["audit.read"]})
    account = client.post("/api/v2/admin/staff-accounts", headers=console.headers,
                          json={"organization_public_id": ids["organization"], "email": "new.c08@example.com", "role_code": "DOCTOR", "status": "ACTIVE"})
    assert [r.status_code for r in (status, role, account)] == [422, 422, 422]


# ---- invitations -------------------------------------------------------------------------------------------------------------
def _invite(world, email="invited.c08@example.com"):
    _, ids, console, client = world
    body = {"organization_public_id": ids["organization"], "email": email, "role_code": "DOCTOR"}
    answer = client.post("/api/v2/admin/staff-accounts", headers=console.headers, json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()["data"]["public_id"], body


def test_the_detail_shows_the_state_of_the_invitation_and_never_its_secret(world):
    factory, ids, console, client = world
    public_id, body = _invite(world)
    seen = client.get(f"{ROOT}/{public_id}").json()["data"]["invitation"]
    assert set(seen) == {"status", "expires_at"} and seen["status"] == "ISSUED"
    with factory.begin() as db:
        db.scalar(select(Invitation)).expires_at = NOW
    assert client.get(f"{ROOT}/{public_id}").json()["data"]["invitation"]["status"] == "EXPIRED"
    assert client.post("/api/v2/admin/staff-accounts", headers=console.headers, json=body).status_code == 201     # the existing reissue
    assert client.get(f"{ROOT}/{public_id}").json()["data"]["invitation"]["status"] == "ISSUED"
    assert client.get(f"{ROOT}/{ids['public'][STAFF]}").json()["data"]["invitation"] is None


def test_the_invitation_is_not_shown_to_whoever_only_reads_the_accounts(world):
    factory, ids, _, client = world
    public_id, _ = _invite(world)
    create_user(factory, email="auditor.c08@example.com", roles=("AUDITOR",))
    with factory.begin() as db:
        reader = db.scalar(select(UserRole).join(User, User.id == UserRole.user_id).where(User.email == "auditor.c08@example.com"))
        reader.organization_id = db.scalar(select(Organization.id))
    assert login(client, "auditor.c08@example.com").status_code == 200
    answer = client.get(f"{ROOT}/{public_id}")
    assert answer.status_code == 200 and "invitation" not in answer.json()["data"], answer.text


def test_an_assignment_to_a_place_outside_the_scope_is_refused_and_audited(world):
    """The account is inside the scope of the administrator, the new organization is not."""
    factory, ids, _, client = world
    with factory.begin() as db:
        other = Organization(code="C08B", name="Altra organizzazione", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other); db.flush()
        outside = str(other.public_id)
        db.scalar(select(UserRole).where(UserRole.user_id == ids[ONE])).organization_id = db.scalar(select(Organization.id).where(Organization.code == "C08"))
    console, target = Console(client), ids["public"][STAFF]
    answer = client.post(f"{ROOT}/{target}/roles", headers={**console.headers, "If-Match": console.etag(target)},
                         json={"role_code": "DOCTOR", "organization_public_id": outside, "reason_code": "JOB_CHANGE"})
    assert (answer.status_code, answer.json()["code"]) == (403, "FORBIDDEN"), answer.text
    assert [(str(row.target_public_id), row.metadata_json["reason_code"]) for row in _events(factory, "ACCESS_DENIED")] == [(target, "OUT_OF_SCOPE")]
    assert _events(factory, "USER_ROLE_REASSIGNED") == []


def test_disabling_an_invited_account_revokes_its_invitation(world):
    factory, _, console, client = world
    public_id, _ = _invite(world)
    assert console.status(public_id, "DISABLED").status_code == 200
    with factory() as db:
        row = db.scalar(select(Invitation))
    assert row.status == "REVOKED" and row.revoked_at is not None


# ---- two administrators ---------------------------------------------------------------------------------------------------------
def _active_admins(factory):
    with factory() as db:
        return db.scalar(select(func.count()).select_from(User).where(User.email.in_((ONE, TWO)), User.status == "ACTIVE"))


@pytest.mark.parametrize("repeat", range(3))
def test_two_administrators_suspending_each_other_leave_exactly_one(world, runtime_settings, repeat):
    """Each transaction holds its own account (FOR SHARE, authorization guard) and asks for the other's: PostgreSQL ends one of
    them. Its answer must say that nothing was registered, and never be a server error."""
    factory, ids, console, client = world
    application = client.app
    both = Barrier(2, timeout=10)

    with TestClient(application) as second:
        other = Console(second, TWO)
        commands = [(console, ids["public"][TWO], console.etag(ids["public"][TWO])), (other, ids["public"][ONE], other.etag(ids["public"][ONE]))]

        def meet(conn, cursor, statement, parameters, context, many):
            if "FROM users" in statement and "users.public_id" in statement and statement.rstrip().endswith("FOR UPDATE"):
                try:
                    both.wait()
                except BrokenBarrierError:
                    pass

        ended = []

        def failed(context):
            ended.append(getattr(context.original_exception, "sqlstate", None))
        engine = application.state.engine
        event.listen(engine, "before_cursor_execute", meet)     # after the sign-ins, which lock accounts too
        event.listen(engine, "handle_error", failed)
        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                answers = [f.result(timeout=30) for f in [pool.submit(c.status, target, "SUSPENDED", etag=etag) for c, target, etag in commands]]
        finally:
            event.remove(engine, "before_cursor_execute", meet)
            event.remove(engine, "handle_error", failed)
    assert ended == ["40P01"], ended           # the deadlock itself, not a given up wait
    assert sorted(r.status_code for r in answers) == [200, 409], [r.text for r in answers]
    assert next(r for r in answers if r.status_code == 409).json()["code"] == "LOCK_WAIT_TIMEOUT"
    assert _active_admins(factory) == 1 and len(_events(factory, "USER_SUSPENDED")) == 1


def test_the_suspended_administrator_cannot_suspend_the_other_one(world):
    factory, ids, console, client = world
    with TestClient(client.app) as second:
        other = Console(second, TWO)
        etag = other.etag(ids["public"][ONE])
        assert console.status(ids["public"][TWO], "SUSPENDED").status_code == 200
        assert other.status(ids["public"][ONE], "SUSPENDED", etag=etag).status_code == 401
    assert _active_admins(factory) == 1
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(Session).where(Session.user_id == ids[TWO], Session.revoked_at.is_(None))) == 0


# ---- the same refusals on the Health Manager path -----------------------------------------------------------------------------------
@pytest.mark.parametrize("site", ["missing", "other"])
@pytest.mark.parametrize("path", ["staff", "staff-accounts"])
def test_a_site_manager_provisioning_outside_the_site_is_refused_and_audited(i7, runtime_settings, identity_database, path, site):  # noqa: F811
    with identity_database.begin() as db:
        organization = db.get(Organization, i7.organization_id)
        other = Location(organization_id=organization.id, code="C08-OTHER", name="Altra sede", status="ACTIVE", created_at=NOW, updated_at=NOW)
        db.add(other); db.flush()
        organization_id, location = str(organization.public_id), str(other.public_id) if site == "other" else None
    body = {"organization_public_id": organization_id, "location_public_id": location, "email": "new.c08@example.com", "employee_code": "C08-NEW",
            "first_name": "Nuova", "last_name": "Persona", **({"role_code": "RECEPTION"} if path == "staff-accounts" else {})}
    with TestClient(identity_app(runtime_settings)) as client:
        answer = client.post(f"/api/v2/admin/{path}", json=body, headers=_signed(client, SITE_HM))
    assert answer.status_code in (403, 404), answer.text
    assert [row.metadata_json for row in _events(identity_database, "ACCESS_DENIED")] == [{"permission_code": "staff.manage", "reason_code": "OUT_OF_SCOPE"}]
    with identity_database() as db:
        assert db.scalar(select(User.id).where(User.email == "new.c08@example.com")) is None
