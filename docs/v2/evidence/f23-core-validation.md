# FASE 23 — Core validation evidence

Data: 2026-09-15. Baseline: `e8470b29349bd88277d49ecacb4e9d7125d6b1f8`.
Branch di esecuzione: `feat/v2-23-28-validation-release`. Alembic head:
`20260914_0014`. PostgreSQL: official image `postgres:17.11`.

## Fresh database e suite

Il target isolato `salus_test_core_20260914` è stato creato vuoto (zero tabelle),
provisionato con owner e runtime separati, migrato da Alembic base a head e usato
esclusivamente con `APP_ENV=test`, `SALUS_TEST_DATABASE=1` e test guard valido.
La suite completa ha prodotto `383 passed` in 160,99 s. Il dataset demo F20 è
stato poi caricato con seed `20260914` e reference time
`2026-09-14T09:30:00Z`; la riconciliazione ha trovato 1 Organization, 4 User,
2 Patient, 1 Practitioner, 2 Appointment, 1 Encounter, 1 Report/ReportVersion,
1 Document e 1 Notification. Dopo i probe il database e lo storage temporaneo
sono stati rimossi; `salus_test` e `salus_dev` non sono stati usati come target
di questa evidence.

I test frontend V2 hanno prodotto `25 passed`. Le sessioni demo reali hanno
verificato via API:

- Patient: login, profilo own-scope, Appointment list, Notification list, logout;
- Reception: login, Patient list e Appointment list scoped, logout;
- Doctor: login, Encounter list e Report list autorizzati, logout;
- Auditor: login, Audit query autorizzata, Report body negato con 403, logout;
- richiesta Patient list senza sessione: 401.

## Finding e correzione

La prima esecuzione aveva prodotto `382 passed, 1 failed`: la race Room
deactivation/booking poteva acquisire row lock e advisory lock in ordine opposto.
Lifecycle e booking ora risolvono gli identificatori senza row lock, acquisiscono
prima tutte le advisory lock in ordine numerico deterministico e soltanto dopo
acquisiscono le row lock/rivalidano lo stato. Lo stesso ordine copre Service,
Practitioner, Location e Room. La suite lifecycle (`12 passed`) è stata eseguita
cinque volte consecutive: zero deadlock, zero commit parziale.

## Matrice negativa

| Gate | Evidence automatica |
|---|---|
| unauthorized/wrong active role | `test_authorization.py`, `test_identity_api.py` |
| cross-organization/location/patient | `test_organization.py`, `test_appointments.py`, `test_clinical_record.py` |
| missing CareRelationship | `test_clinical_record.py`, `test_encounters.py` |
| revoked PatientAccountLink | `test_patient_portal.py` |
| stale ETag/invalid transition | `test_api_maturity.py`, `test_appointments.py`, `test_lifecycle.py` |
| CSRF/Origin/proxy spoof | `test_identity_api.py`, `test_security_hardening.py` |
| inactive master/concurrent mutation | `test_lifecycle.py`, `test_appointments.py` |
| document tamper | `test_reports_documents.py`, `test_backup_restore.py` |
| Audit failure | domain failure-injection tests in Appointment, Encounter, Clinical, Report and Identity suites |
| Outbox retry | `test_audit_outbox_notifications.py`, `test_observability.py` |

## State e atomicità cross-domain

La suite completa copre tutte le transizioni Core di User/Session,
PatientAccountLink, Appointment, Encounter, CareRelationship, Report e Document.
Le prove di failure injection confermano rollback atomico per booking con
history/audit/outbox, check-in con Encounter/CareRelationship/audit, Encounter
completion con Appointment FULFILLED, finalize/amend con versione/provenance/
audit/outbox, redemption link/invitation, password reset/session revocation e
lifecycle con lock/rivalidazione. Gli errori canonici non lasciano mutazioni
parziali.

## Verdict

FASE 23 PASS. Nessun BLOCKER o MAJOR residuo.
