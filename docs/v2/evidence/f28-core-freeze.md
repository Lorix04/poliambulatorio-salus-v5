# F28 Core Freeze evidence

Date: 2026-09-16. Code gate HEAD:
`f81003d23c0bb24f73b15cbf0619a69236f5fb76`. Canonical baseline before the
F23–F28 campaign: `e8470b29349bd88277d49ecacb4e9d7125d6b1f8`.

## Final release gate

| Gate | Result |
| --- | --- |
| V2 backend/PostgreSQL | PASS: 399/399 on guarded `salus_test`, Linux Python 3.12.13 |
| V2 frontend | PASS: 25/25 |
| V1 backend | PASS: 37/37 through the versioned safe runner |
| V1 frontend | PASS: 112/112 |
| dependency lock | PASS: canonical `uv pip compile --universal --python-version 3.12` produced no drift; environment check passed |
| OpenAPI | PASS: locked-toolchain regeneration produced no drift |
| SBOM | PASS: parseable CycloneDX 1.5, 45 universal locked components |
| vulnerability scan | PASS: `pip-audit 2.9.0`, no known vulnerabilities |
| workflow/repository policy | PASS: three workflows with immutable action references; 342 tracked paths checked |
| Docker release smoke | PASS: Compose config/startup, migration, API, worker, frontend and private storage |
| `/health`, `/ready`, `/api/v2`, frontend | 200 / 200 / 200 / 200 |
| metrics boundary | API and worker internal metrics 200; public `/metrics` 404 |
| migration/backup/restore/security | PASS in the full V2 suite; prior real F21 import and F16 restore evidence remain canonical |

The full V2 suite includes the authorization negative matrix, CSRF/Origin and
trusted-proxy enforcement, throttling, append-only audit, document tamper,
transaction/concurrency/idempotency, backup/restore and V1-migration tests.
The Docker smoke used a new `salus-f28` project and new volumes, then removed
only those containers, networks and volumes.

## Core closure

The final self-audit found one incomplete Core contract: Appointment `late`
was specified as derived but not exposed. It is now derived from immutable
`CHECKED_IN` history, never persisted as a state, and tested at exactly 10
minutes and 10 minutes plus one second. The canonical OpenAPI upload schema was
then regenerated with the exact locked Linux toolchain. Core traceability now
contains zero `PLANNED` and zero `PARTIALLY_VERIFIED` status rows; optional
deployment wiring and future historical-access grants are explicitly
`NOT_APPLICABLE` to Core.

The campaign evidence is:

- F23 Core validation: PASS;
- F24 performance: three valid runs PASS every frozen target;
- F25 accessibility: no unresolved WCAG 2.2 AA target blocker or major;
- F26 UAT/structured acceptance: four Core journeys PASS, zero unresolved
  Severity 1 or Severity 2;
- F27 tracked-only fresh clone: PASS with no hidden dependency remaining;
- F28 release gate: PASS with zero BLOCKER or MAJOR.

## Integrity and release status

- V1 SQLite SHA-256:
  `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811`;
- V1 backup SHA-256:
  `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35`;
- `seed.py` SHA-256:
  `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B`.

All three matched before and after the final regressions. `seed.py` was not
executed. Evidence contains no PHI, credential, DSN or machine-specific path.
`v2.0.0-rc1` is proposed only: no tag is authorized or created by F28.
