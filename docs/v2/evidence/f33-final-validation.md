# F33 — Final validation and RC2 candidate evidence

Date: 2026-09-20. This self-audit validates the post-RC1 single-role runtime
and redesigned UI. It does not create, tag, merge, or publish RC2.

## Candidate and recovered work

The verified starting point was branch `v2` at
`fef17b75fcc9aac4b7c5ec6710492479cf3bf6c2`. Work continued on
`feat/v2-33-final-validation`; no reset, stash, rebase, merge, tag, or push was
used. The runtime/tooling candidate validated by the final campaign is
`26ef6b2`.

| Commit | Purpose |
|---|---|
| `fb2745d` | close ORM/Alembic metadata drift and add the repeatable F33 browser gate |
| `9d6838a` | align the performance login payload with the single-role account context and add harness tests |
| `26ef6b2` | preserve transaction-time authorization while restoring release performance; complete the release performance scenarios |

Protected V1 artifacts remained byte-identical before and after the campaign:

| Artifact | SHA-256 |
|---|---|
| `poliambulatorio.db` | `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811` |
| `poliambulatorio.db.backup-20260712-190741` | `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35` |
| `seed.py` | `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B` |

## Findings

| ID | Severity | Cause | Resolution and evidence | State |
|---|---|---|---|---|
| F33-FG-001 | MAJOR | The versioned performance harness still sent the pre-F30 login payload without `account_context`, so the post-single-role release rehearsal was not reproducible. | The harness now uses `PATIENT`, `STAFF`, or `ADMINISTRATION` for the synthetic account, never sends role IDs or eligible-role data, never calls `/auth/context`, and redacts failed-login response bodies. Focused tests and three full performance runs pass. | RESOLVED |
| F33-FG-002 | MAJOR | Once the harness could run, the F30 transaction guard serialized concurrent bookings with exclusive account/assignment locks and repeated a capability query. The booking p95 exceeded the frozen 1,000 ms target. | Account, Session, and UserRole revalidation uses shared locks that still conflict with administrative writes; capability validation is folded into the guarded assignment query; the guard is skipped for authorization-only transactions and retained for the protected command. Twenty independent authenticated sessions model concurrent platform requests. Transaction race tests pass and three measured booking runs pass. | RESOLVED |
| F33-FG-003 | MAJOR | ORM metadata omitted the canonical partial unique constraint `uq_privacy_notice_one_published`, producing Alembic drift. | Added the matching SQLAlchemy index only. Migration `0012` already held the correct DDL, so no new revision was created. Fourteen migration checks passed and final `alembic check` reports no new upgrade operations. | RESOLVED |

No BLOCKER, MAJOR, or correctness/security/clinical-safety MINOR remains open.
Docker Scout image CVE lookup was unavailable without an authenticated external
service; the locked Python dependency audit was available and found no known
vulnerabilities. No waiver or dependency change was introduced.

## Responsive and accessibility gate

The versioned Chrome gate covered 30 context/viewport combinations: the three
login contexts plus Patient, Reception, Doctor, Nurse, Auditor, Health Manager,
and Administration at 1440x900, 768x1024, and 390x844. It passed reflow and
overflow, one main/heading structure, accessible names and labels, 40 px target
floor, token contrast, reduced motion, off-canvas focus/Escape/restore, dialog
Escape, and the absence of clinical context in Administration. This is an
AA-oriented engineering gate, not a claim of third-party WCAG certification.

## Performance rehearsal

The guarded fresh database began with 50,000 Patients, 200,000 Appointments,
and 500,000 AuditEvents. Each read scenario used two warm-ups and 30 measured
requests. Booking used 20 distinct valid slots and 20 independently
authenticated Patient sessions. The real ASGI app, non-privileged PostgreSQL
runtime role, authorization, synchronous audit, booking transaction, and
Outbox worker were included. Values below are p95 milliseconds; every HTTP
scenario had 0% errors.

| Scenario | Run 1 | Run 2 | Run 3 | Frozen target |
|---|---:|---:|---:|---|
| Patient search | 131.832 | 147.290 | 124.840 | <= 500 |
| Daily Reception agenda | 18.938 | 17.876 | 19.552 | <= 700 |
| Availability | 51.585 | 52.535 | 49.628 | <= 1,000 |
| Booking, 20 concurrent | 975.777 | 987.581 | 959.989 | <= 1,000 |
| Doctor assigned encounters | 21.649 | 22.350 | 21.518 | informational |
| Audit registry | 44.769 | 41.118 | 41.281 | informational |
| Governance service list | 19.353 | 18.601 | 17.767 | informational |
| Administration users | 45.195 | 39.609 | 42.479 | informational |
| Administration sessions | 18.861 | 20.070 | 19.774 | informational |

Outbox p95 lag was 1 second in all runs, zero items remained pending, and worker
wall time was 207.425 / 225.399 / 206.092 ms. Lists use their real paginated
API. Review and tests found no fetch-all in these workspaces and no obvious N+1
in the measured paths.

## Role UAT and safety/security coverage

The post-RC1 synthetic journey and negative suites cover:

| Actor | Positive journey | Material deny/safety check |
|---|---|---|
| Reception | Patient registry, booking, check-in and permitted appointment mutation | organization scope is server-derived; clinical record and governance are denied |
| Patient | own booking, appointments, finalized report, profile, consent/privacy history | own-only binding; another Patient and staff contexts cannot be selected |
| Doctor | assigned Encounter, observations, record, report draft/save/finalize/amend and completion | responsible/relationship binding, ETag, dirty-finalize block and stale-response cleanup |
| Nurse | assigned task and permitted vital observation | unassigned task, report finalize/amend and broader clinical overreach denied |
| Auditor | paginated/filtered registry and canonical JSON export | metadata allowlist; no report/observation body and no privileged Identity search |
| Health Manager | scoped master data, privacy notices and CareRelationship projection | cross-organization and clinical body access denied |
| SYSADMIN | users, provisioning, single-role reassignment, session list/revoke | separate Administration login and shell; Patient, Encounter, Report and Document content denied |

The full suite also passes deny-by-default, IDOR, cross-organization,
cross-context, historical UserRole, CSRF, Origin, session expiry/revocation,
audit fail-closed, report immutability, Patient Safety Banner context, and no
sensitive browser persistence. Pagination has server totals/links and bounded
page sizes for worklists, reports, Audit, governance, users, and sessions.

## Migration, continuity, and recovery

- Fresh Alembic base to `20260918_0015`, RC1-like to head, valid single-role
  remediation, ambiguous legacy fail-closed, revision check, runtime grants,
  and zero metadata drift pass in the final V2 suite.
- V1-to-V2 migration uses only controlled copies/fixtures. Reconciliation
  covers Patient, Practitioner, Specialty, Appointment, Report, legacy consent,
  and document metadata; failure cases roll back and invent no clinical data.
  The protected V1 hashes above are unchanged.
- PostgreSQL plus private document backup/restore tests verify manifest hashes,
  isolated restore, Alembic version, read smoke, and document integrity.

## Fresh clone and Docker

The existing tracked-only clone was advanced to `26ef6b2`. A no-cache build
created the application and frontend images from the committed lock. The first
start used the Compose default database name while the isolated rehearsal
secrets referred to `salus_demo`; migration correctly failed before schema/data
creation. After setting the intended isolated database name and recreating only
the `salus-f33` volumes, the clean start passed:

- migration completed at `20260918_0015`;
- PostgreSQL, web, worker, and frontend became healthy;
- internal metrics returned 200, public `/metrics` returned 404;
- `/health` and `/ready` returned 200;
- the synthetic demo generator ran from the immutable image;
- real Chrome at 390x844 logged into the Patient context, reached
  `/app/patient/home`, rendered `Buongiorno, Alba`, and had no horizontal
  overflow;
- the tracked image contains the updated performance harness and no local
  checkout mount or untracked dependency was used.

The isolated stack and its volumes were removed after the smoke.

## Release artifacts and final regression

| Gate | Result |
|---|---|
| Backend V2/PostgreSQL | 448/448 PASS in one final campaign |
| Frontend V2 Node | 54/54 PASS |
| Browser release matrix | 30/30 context/viewports PASS |
| V1 backend | 37/37 PASS through `run_v1_tests_safely.py`; protected DB unchanged |
| V1 frontend | 112/112 PASS |
| Python compile / JavaScript syntax | PASS |
| Alembic / OpenAPI | no upgrade operations; generated OpenAPI has no diff |
| Requirements lock | deterministic SHA-256 `EE2B2ED928D0913897C2473CF76D67AB6EC32D3DEFA7757FBEDBD026949D6328` |
| Dependency vulnerability audit | `pip-audit 2.9.0`: no known vulnerabilities |
| SBOM / release metadata | CycloneDX with 45 components; metadata generated for `26ef6b2` |
| Repository/workflows | 386 tracked paths safe; 3 workflows with immutable action refs valid |
| Fresh clone/Docker | PASS after explicit isolated environment selection |

The Starlette `TestClient` deprecation warning is known in the locked toolchain
and caused no skipped or failed test. Release artifacts were generated outside
the repository; no secret, database, SBOM, image, or generated runtime file was
added. RC2 remains a candidate until a separate independent final release gate
authorizes integration and tagging.
