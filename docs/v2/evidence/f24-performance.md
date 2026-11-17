# FASE 24 — Performance evidence

Date: 2026-09-15. Environment: Windows 11 host, Docker Desktop 29.7.2,
Linux containers on WSL2, PostgreSQL `17.11`, Python `3.12.13`, 12 logical
CPUs and 15.18 GiB assigned to Docker Desktop. The benchmark used the isolated
database `salus_test_perf_20260915`; no V1 or development database was used.

## Dataset and method

`scripts/generate_v2_performance_data.py` creates a deterministic synthetic
profile behind both the normal mutative-test guard and an additional exact
`salus_test_perf_<suffix>` database-name guard. The measured profile contained
50,000 Patients, 200,000 Appointments, and 500,000 AuditEvents before the first
run. The benchmark exercises the real ASGI application, session authentication,
authorization, SQLAlchemy queries, audit writes, booking transactions, and the
Outbox worker. Read scenarios use two warm-ups followed by 30 measured requests.
The booking scenario uses 20 concurrent, distinct valid slots.

The first trial exposed a benchmark-input error: 16 of 20 candidate slots
overlapped and were correctly rejected by the product. The runner was corrected
to select non-overlapping slots at least 45 minutes apart, then the database was
recreated from a clean Alembic baseline. This setup error is not counted as a
product error or a target pass.

## Repeatable results

All values are milliseconds. `error` is the HTTP/application error rate.

| Scenario | Run 1 p50/p95 | Run 2 p50/p95 | Run 3 p50/p95 | Error | Canonical target |
| --- | ---: | ---: | ---: | ---: | --- |
| Patient search | 110.511 / 125.113 | 108.620 / 117.742 | 110.034 / 120.247 | 0% | p95 <= 500; error < 0.5% |
| Patient list | 19.105 / 19.687 | 17.109 / 18.473 | 17.149 / 18.430 | 0% | informational |
| Appointment list | 27.028 / 27.774 | 26.788 / 28.247 | 26.855 / 28.881 | 0% | informational |
| Daily reception agenda | 14.799 / 17.594 | 14.730 / 15.532 | 14.484 / 15.294 | 0% | p95 <= 700; error < 0.5% |
| Availability | 41.212 / 42.882 | 43.350 / 47.097 | 46.283 / 48.976 | 0% | p95 <= 1000; error < 1% |
| First available | 40.567 / 44.565 | 42.851 / 53.121 | 44.493 / 45.417 | 0% | informational |
| Booking, 20 concurrent | 669.271 / 999.027 | 658.379 / 985.494 | 645.276 / 967.419 | 0% | p95 <= 1000; error < 0.5%; no double booking |
| Patient portal appointments | 15.450 / 16.462 | 15.896 / 16.879 | 15.876 / 16.382 | 0% | informational |
| Assigned encounters | 16.026 / 17.265 | 15.852 / 16.747 | 16.859 / 19.105 | 0% | informational |
| Report list | 16.287 / 19.217 | 16.421 / 19.391 | 16.289 / 19.430 | 0% | informational |
| Audit query | 36.846 / 39.226 | 34.968 / 36.372 | 34.376 / 36.265 | 0% | informational |

The worker processed all 20 generated Outbox events on every run, left zero
pending events, and recorded p95 Outbox lag of 1.0 second. Worker wall time was
209.291, 235.220, and 234.624 ms respectively. No duplicate booking or duplicate
notification was observed.

## Query-plan review

`EXPLAIN (ANALYZE, BUFFERS)` was captured against the same profile:

- patient substring search performs a sequential scan of 50,000 rows (1,110
  shared buffers, 54.131 ms execution). This is expected for five leading-wildcard
  `ILIKE` predicates and remains well below the frozen p95 target. A trigram/search
  index is deferred until evidence shows the target is threatened;
- daily agenda uses `ix_appointments_org_time` with an index scan (six shared
  buffers, 0.037 ms execution for the sampled day);
- audit recent-event query uses the occurred-at index with incremental sort
  (26 shared buffers, 0.106 ms execution for 50 rows).

No schema or index change was justified by the evidence. Maximum and p99 values
remain informational as specified; p50, p95, error rate, repeatability, hardware,
dataset, and Outbox lag are the release evidence. The three valid runs pass every
frozen Core performance target and show no regression greater than 20%.

## Reproduction

Use only an isolated guarded database named `salus_test_perf_<suffix>`:

```powershell
.\.venv-v2\Scripts\python.exe scripts/generate_v2_performance_data.py
.\.venv-v2\Scripts\python.exe scripts/run_v2_performance.py --run-label run-1
```

The scripts refuse development, demo, V1, generic test, and malformed database
targets before creating an engine.
