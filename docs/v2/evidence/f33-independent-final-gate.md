# F33 — Independent final release gate for RC2

Date: 2026-09-20. This evidence is independent from the F33 self-audit and
records the final release gate performed on `feat/v2-33-final-validation`.

## RC2-FG-001 — transaction-time expiry race

**Severity:** MAJOR. **State:** RESOLVED.

The original F33 candidate read the current Clock after locking the User but
before acquiring shared locks on Session and UserRole. A protected command could
therefore authorize, wait behind an incompatible Session lock, cross its idle or
absolute expiry while waiting, and then perform the business mutation using the
stale pre-wait time. An independent PostgreSQL race reproduced the defect: the
session expired while the command waited and the command returned HTTP 200.

The hardened guard now uses this sequence in the protected business transaction:

1. lock and validate the authoritative User row;
2. acquire shared locks on Session, current UserRole, Role, RolePermission and
   Permission rows that establish the required capability;
3. read the current Clock only after all those locks have been acquired;
4. validate Session idle/absolute expiry and UserRole half-open validity against
   that current time;
5. retain all locks through the business mutation and commit.

The same locked query validates session revocation, current/active assignment,
captured organization/location scope, active Role, active Permission and the
required RolePermission mapping. This leaves no interval between the final
authorization validation and the protected mutation.

## PostgreSQL lock semantics

`FOR SHARE` permits concurrent protected commands to validate the same account.
PostgreSQL guarantees that it conflicts with `UPDATE`, `DELETE` and stronger row
locks on the same User, Session, UserRole, Role, RolePermission and Permission
rows. Administrative account suspension, session revocation and reassignment
lock the User first and then their dependent rows. Direct role/capability changes
conflict with the catalog-row locks. The guard follows User then
Session/UserRole then authorization-catalog order, matching the administrative
identity writers and retaining every lock until transaction completion.

The final gate exercises real separate PostgreSQL transactions for account
suspension, Session revocation, role reassignment, UserRole closure,
Organization/Location scope changes, Role disablement, Permission disablement
and RolePermission removal. It also verifies that shared command locks coexist,
each corresponding writer lock times out while a command owns the shared lock,
and no denied race changes the target business object.

Boundary tests cover idle expiry, absolute expiry and assignment expiry while
waiting for Session or UserRole locks, plus a future `valid_from`. The guard
denies at the exact half-open expiry boundary. Existing Identity/API tests retain
canonical authentication/session 401 behavior, authorization 403 behavior,
synchronous AuditEvent semantics and fail-closed audit rollback.

## RC2-FG-002 — concurrent booking performance stability

**Severity:** MAJOR. **State:** RESOLVED.

Profiling used the canonical 50,000 Patient / 200,000 Appointment / 500,000
AuditEvent dataset, the unprivileged runtime role, 20 independently
authenticated sessions and 20 concurrent non-overlapping bookings. The observed
booking p95 was 1,007.243 ms. PostgreSQL sampling recorded 474
`Lock/advisory` waits and 473 ungranted advisory `ExclusiveLock` samples. The
scheduling advisory calls consumed 6,840.526 ms in aggregate, with 217.333 ms
p95 and 575.832 ms maximum. Pool checkout wait was secondary at 184.814 ms p95.

The transaction-time authorization fix was not the bottleneck: its binding and
capability lock query measured 5.383 ms p95 and its User lock 9.738 ms p95.
Capability lookup, authentication Session lookup/lock, commit, Appointment,
AuditEvent and Outbox writes were also individually below 12 ms p95. The
protected booking request does not touch or update the Session, so there was no
Session-touch convoy to remove. No PostgreSQL server or connection-pool setting
was changed.

The root cause was that booking used exclusive scheduling advisory locks for
master and occupancy resources. Independent bookings against the same
organization, Patient, Service, Practitioner and Room therefore formed a convoy
even when their intervals did not overlap. Booking and reschedule now take the
same ordered advisory keys in shared mode and use `FOR SHARE` for eligibility
rows. Lifecycle and scheduling mutations retain exclusive locks on those keys,
so they still conflict with every protected booking. Booking-to-booking overlap
remains decided atomically by the existing PostgreSQL GiST occupancy
constraints. Idempotency retains its exclusive transaction lock.

The focused scheduling, booking and lifecycle campaign passed 39/39, including
same-slot concurrency, idempotency concurrency and lifecycle/booking races.
Three consecutive measurements each started from a newly created guarded
database, fresh migrations and the exact synthetic dataset. All scenarios had
zero HTTP/application errors.

| Scenario p95 ms | Fresh run 1 | Fresh run 2 | Fresh run 3 | Target |
|---|---:|---:|---:|---|
| Booking, 20 concurrent | 581.749 | 522.416 | 531.804 | <= 1,000 |
| Doctor assigned encounters | 23.479 | 19.720 | 20.153 | informational |
| Audit registry | 42.309 | 45.039 | 41.729 | informational |
| Governance service list | 19.244 | 17.783 | 16.450 | informational |
| Administration users | 39.946 | 39.093 | 43.071 | informational |
| Administration sessions | 20.169 | 20.917 | 17.411 | informational |

Outbox processed all 20 events in each run, left zero pending, and measured
1.0-second p95 lag. Worker wall time was 238.484 / 235.420 / 246.064 ms. Every
complete benchmark returned `passed=true`.

## Release disposition

The post-fix release campaign completed on performance commit
`811b1408637d3f29adf6f5dc7910bd0a4caff0f0`:

| Gate | Result |
|---|---|
| Backend V2/PostgreSQL | 465/465 PASS; the host lacked `pg_dump`, so the 14 backup/restore tests were completed with the explicitly selected PostgreSQL 17 container client instead of repeating the 456 tests already green |
| Targeted transaction/security | 94/94 PASS after the scheduling change |
| Frontend V2 | 54/54 PASS |
| V1 backend | 37/37 PASS through `run_v1_tests_safely.py` |
| V1 frontend | 112/112 PASS |
| Migration and recovery | Alembic checks in the full suite PASS; backup/restore 14/14 PASS; final `alembic check` reports no new upgrade operations |
| OpenAPI | regenerated deterministically with no tracked diff |
| Static/repository | Python compile PASS; 49 tracked JavaScript files parse; 3 workflows valid; 389 tracked paths safe |
| Dependencies | 45 locked requirement lines form a valid conservative resolution; `uv pip check` PASS; lock SHA-256 remains `EE2B2ED928D0913897C2473CF76D67AB6EC32D3DEFA7757FBEDBD026949D6328`; `pip-audit 2.9.0` reports no known vulnerabilities |
| Protected V1 | database, backup and `seed.py` hashes match the frozen baseline |

The tracked-only clone was advanced to exactly `811b140`, remained clean and
contained 389 tracked paths. No-cache builds produced the application and
frontend images from that clone. The isolated `salus-rc2-final` stack passed:

- migration at `20260918_0015`;
- healthy PostgreSQL, web, worker and frontend services;
- `/health`, `/ready` and the frontend returned 200;
- worker-internal metrics returned 200 and public `/metrics` returned 404;
- the immutable image generated only the guarded synthetic demo dataset;
- a real HTTP Patient login returned 200, availability returned 200, and a
  protected booking command returned 201;
- stack containers, networks and all three isolated volumes were removed.

RC2-FG-001 and RC2-FG-002 are resolved. No BLOCKER or MAJOR remains open, the
release target is unchanged, and the final release candidate is approved for
the authorized local integration and annotated tag. Publication remains
separately prohibited.
