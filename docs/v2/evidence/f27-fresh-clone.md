# F27 fresh-clone reproducibility evidence

Date: 2026-09-16. Source baseline: F26 checkpoint `b4ab746783585b6f7e758f7358e9c09cffd5f95b` plus the F27 tracked candidate delta. No V1 database, local `.env`, prior virtual environment, source mount in the application stack, existing application image, network or volume was reused.

## Environment and isolation

- Docker Engine 29.7.2, Linux containers; Compose 5.5.1.
- Application image: Python `3.12.13-slim-bookworm`; PostgreSQL `17.11`.
- New clone under the OS temporary directory, separate private secret files and unique Compose projects `salus-f27` and `salus-f27-ci`.
- Public frontend port 8091; isolated CI PostgreSQL port 55433. Existing ports 5432/5433 and pre-existing stacks were not touched.
- Repository safety found 341 tracked paths and no tracked database, environment file, virtual environment, dump or recognizable credential marker.

## Documented bootstrap and smoke

| Gate | Result |
|---|---|
| `docker compose config` | PASS |
| `docker compose build --no-cache` from tracked source | PASS |
| fresh volumes/networks and PostgreSQL health | PASS |
| Alembic zero-to-head migration | PASS, through `20260914_0014` |
| API, worker and frontend startup | PASS |
| `/health`, `/ready`, frontend | 200 / 200 / 200 |
| API and worker internal `/metrics` | 200 / 200 |
| public `/metrics` through frontend | 404, as required |
| deterministic F20 demo loader | PASS: 1 organization, 4 users, 2 patients, 2 appointments, 1 encounter/report/document/notification |
| real-session booking smoke | PASS: computed availability and POST appointment 201 |
| clinical/report read smoke | PASS: Doctor saw one encounter and read the synthetic report with 200 |

## Fast gate reproduction

- Fresh lock sync/check: 44 installed packages, compatible.
- Workflow and repository policy: PASS; all GitHub Action references immutable.
- OpenAPI export: PASS and no drift after aligning the canonical artifact with the committed lock toolchain.
- Frontend: V1 112/112; V2 25/25.
- V1 safe runner: 37/37 and protected database unchanged. Windows application control rejected the uv-managed `_sqlite3` DLL, so this one job was rerun without weakening policy in the canonical Linux Python 3.12.13 shape with checkout read-only.
- V2/PostgreSQL: 397/397 on the dedicated `salus_test` database in an ephemeral Linux Python 3.12.13 runner.
- Lock regeneration: PASS using a pre-populated temporary output exactly as the workflow prescribes.
- `pip-audit 2.9.0`: no known vulnerability.

## Findings and corrections

1. The runtime image did not contain the documented demo script. Versioned operational scripts are now copied into the immutable application image; no checkout mount is required.
2. Compose represented the absent test acknowledgement as an empty string in demo. Typed configuration now normalizes only the empty optional value to absent; test safety still accepts only the exact string `1` in `APP_ENV=test`.
3. The developer Compose test port was fixed at 5433. It is now overridable with a safe default, enabling a collision-free isolated gate.
4. Compose interpolates required development variables even when selecting only the test service. The runbook now states the synthetic placeholders required without starting development PostgreSQL.
5. The canonical OpenAPI upload schema differed from output produced by the locked toolchain. The committed artifact now matches a fresh lock-only environment.

No PHI, raw token, DSN, password or machine-specific absolute path is recorded here. F27 containers, networks, volumes, clone, temporary storage and secret files were designated for exclusive cleanup after evidence capture.
