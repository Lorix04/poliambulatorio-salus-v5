# Salus V2 — roadmap eseguibile

## Collaudo locale V5 autorizzato — 2026-10-29

Intervento di manutenzione separato dall'avanzamento delle fasi: riproduttori
Playwright reali, correzioni di login/Privacy/reflow/isolamento e snapshot della
sede CareRelationship autorizzato esplicitamente dall'utente (ADR-036).
Migrazione soltanto nei PostgreSQL di test verificati; V1/demo protette,
nessun push, merge, tag o deploy. Dossier: `REPORT_QA_SALUS_V5_WORK.md`.

> **F33 implementation e self-audit: PASS; RC2 non taggata.**
> Vedi [evidence F33](evidence/f33-final-validation.md). Il final release gate
> indipendente resta separato.

## Regole di esecuzione

Questa è la trasformazione operativa della Master Implementation Roadmap v2.3, verificata contro V1. Ogni fase usa un branch dedicato dal precedente milestone, modifica solo il proprio scope, aggiorna contratti/traceability, produce un commit logico locale e poi **STOP**. Nessun push, merge, tag release o fase successiva è implicito.

Precheck di ogni fase: branch, HEAD, working tree, `APP_ENV`, database target e milestone precedente. Prima delle modifiche: leggere tutta `docs/v2`, decisioni/traceability, identificare moduli, migration, security, authorization e test. Se un elemento DoR manca o è incoerente: **NOT READY → STOP**, senza correzioni Git distruttive o improvvisazioni.

FASE 2 introduce `AuditEvent` minimale persistente e il relativo write contract sincrono; le FASI 3–11 lo estendono con nuovi codici/produttori senza degradare a best-effort. FASE 12 aggiunge query/governance Audit e fornisce Outbox/worker/Notification, integrando e ritestando gli `OutboxPort` delle slice precedenti. Nessuna build con side effect asincroni Core è release-ready prima di FASE 12.

## Baseline tecnica e readiness incrementale

Support matrix Core: Python `3.12.x`, PostgreSQL `17.x`, estensione `btree_gist`, SQLAlchemy `2.0.x`, psycopg `3.x`, Alembic compatibile con SQLAlchemy 2.0 e combinazione FastAPI/Pydantic compatibile con V1/Python 3.12 senza cambi major inutili. Major/minor sono congelati; FASE 1 pinna l'ultima patch security/bugfix validata e ogni release registra le versioni esatte.

Configurazione Core congelata da ADR-019: `APP_ENV` obbligatoria e senza default ammette esclusivamente `development`, `test`, `demo`, `production_like`; `DATABASE_URL` obbligatoria e senza default usa `postgresql+psycopg://`; `ORGANIZATION_TIMEZONE` ha default `Europe/Rome`. Process environment prevale su `.env`, consentito solo come convenienza in development/test/demo; `production_like` usa process environment/secret injection. Configurazione invalida fallisce prima di Engine/server senza fallback SQLite.

I test DB mutativi richiedono congiuntamente `APP_ENV=test`, `SALUS_TEST_DATABASE=1` esatto, DSN PostgreSQL/psycopg e dbname `salus_test` o `salus_test_<suffix>` conforme a `^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$`; ogni mismatch rifiuta prima della creazione di qualsiasi Engine e quindi prima di migration/schema/fixture. Convenzioni: `salus_dev`, `salus_test`/`salus_test_<suffix>`, `salus_demo`, `salus_production_like`.

`/ready` verifica soltanto capability presenti: da FASE 1 configurazione backend, PostgreSQL e Alembic head; da FASE 11 aggiunge storage read/write; da FASE 12 aggiunge worker/outbox quando applicabile. Una capability futura non rende non-ready una release precedente.

## CORE THESIS — HISTORICAL RC1 (F0–F28)

Le fasi seguenti conservano piano ed evidenze del percorso RC1. Role selection,
role switching e multi-role qui descritti sono storici/non normativi per il
post-RC1. I principi di sicurezza e dominio non superseded restano validi.
Il contratto attuale Identity/UI è ADR-021 e la sezione F29–F33 sotto.


### FASE 0 — Architecture Freeze (questa fase)

Obiettivo: proteggere V1, verificare repository e congelare la specifica/ADR in `docs/v2` senza codice.

- **Dipendenze:** `main` pulito a `32e2168…`; V1 hash registrati; roadmap v2.3 disponibile.
- **Decisioni:** tutti i contratti architetturali congelati nei documenti canonici.
- **Schema:** modello solo documentale; nessuno schema runtime.
- **Permission:** matrice e field policy documentate; nessun enforcement runtime.
- **API:** contratti `/api/v2` solo documentali.
- **Invarianti:** catalogate con enforcement DB/domain/API/UI futuro.
- **Test:** analisi dei test V1 e controlli documentali/integrità; nessun test applicativo richiesto.
- **Security impact:** threat model e policy documentati, nessun secret/dato toccato.
- **Migration impact:** piano soltanto; nessuna migration o import eseguiti.
- **UI flow:** architettura/accessibilità soltanto documentate; frontend invariato.
- **Done:** tag `v1.0.0`, branch `v2` e `feat/v2-00-specification`, documenti/ADR completi, solo `docs/v2` nel diff, singolo commit `docs: freeze Salus V2 architecture and implementation plan`.

### FASE 1 — Platform

Obiettivo: PostgreSQL, SQLAlchemy V2 config, Alembic, ambienti, Clock, public ID e fondazione `/api/v2`.

- **Dipendenze:** FASE 0 revisionata; ADR-001/002/010/011/018/019 accepted; support matrix e contratto configurazione sopra congelati; ambiente operativo Python 3.12 e PostgreSQL 17 disponibile.
- **Decisioni richieste:** nessuna nuova decisione architetturale su config: APP_ENV enum, DATABASE_URL PostgreSQL/psycopg, precedenza, fail-fast, UUID v4, timestamp UTC, migration classification e test-DB guard sono congelati.
- **Schema:** Alembic baseline/shared metadata, estensioni consentite; nessun domain model prematuro.
- **Permission/API:** nessun ruolo clinico; `/health`, `/ready` con config+PostgreSQL+Alembic ed envelope V2 base.
- **Invarianti:** TIME-INV-01, DATA-INV-01 e OPS-INV-01; requisiti `OPS-010`–`OPS-015` verificabili prima dell'apertura dell'engine; app non usa `create_all`; V1 intatta.
- **Test:** config matrix completa (missing/invalid APP_ENV, missing/SQLite DSN), Clock/FrozenClock, PG integration, fresh upgrade/downgrade safe, guard ridondante APP_ENV/acknowledgement/dbname incluse negative case demo/production_like, contract error base.
- **Security impact:** segreti/env, CORS base, error sanitization; niente default credentials.
- **Migration impact:** nuovo PostgreSQL vuoto; nessun import SQLite.
- **UI flow:** nessuno; frontend V1 invariato.
- **Done:** backend avvia su support matrix, PG/readiness/migration funzionano; lock versioni esatto registrato; commit `feat: establish V2 application platform`; STOP.

**Implementazione FASE 1:** namespace `app/v2/` nello stesso Modular Monolith;
Python 3.12.13 in `.venv-v2`; PostgreSQL `postgres:17.11` con istanze separate
`salus_dev:5432` e `salus_test:5433`; baseline Alembic vuota
`20260824_0001` (`DOWNGRADE_SAFE`); configurazione/guard in
`app/v2/platform`; Clock e UUID in `app/v2/shared`; entry point
`app.v2.main:app`; test in `tests_v2`. Il nome DB test accetta soltanto
`salus_test` o `salus_test_<suffix>` conforme alla grammatica congelata in
ADR-019. Nessuna entità FASE 2+ è stata anticipata.

Le correzioni audit FASE 1 aggiungono il runner V1 fail-closed, guard test prima
di ogni Engine, `alembic_version` read-only per il runtime dopo ogni migration,
readiness Psycopg dedicata con timeout connect/statement di 3 secondi e lock
universale completo `requirements.in` → `requirements.txt` generato da `uv`.

### FASE 2 — Identity

Obiettivo: foundation account User/Role, sessioni opache, inviti/reset, active role e audit Identity minimale persistente.

- **Dipendenze:** FASE 1; ADR-003/004; identity/time/error policy revisionate.
- **Decisioni:** stati/password invariant; e-mail `email-validator`+casefold; profilo Argon2id Salus con `pwdlib 0.3.1`; login single/multi-role senza Session prima della scelta e policy temporale UserRole half-open condivisa; revoca/audit senza fallback se l'active role scade; rotazione token+CSRF al cambio effettivo; cookie per ambiente; origin/CSRF; throttle PostgreSQL 5/15m con HMAC dedicato distinto da LOCKED; Audit IP con seconda chiave HMAC; IdentityDelivery esclusivamente post-commit con reissue controllato; inviti 24h/reset 30m hash-only e concorrenti; bootstrap SysAdmin CLI.
- **Schema:** User field-by-field con version e credential_version distinte; Role, Permission, RolePermission, UserRole senza scope Organization/Location, Session, Invitation, PasswordResetToken, AuditEvent minimale write-only con FK actor interne/snapshot minimizzati/JSONB allowlisted/indici espliciti, e AuthThrottle. Role Core deterministici; catalogo Permission/mapping rinviati a FASE 3. Nessun Patient, PatientAccountLink, StaffMember, Practitioner o Organization.
- **Permission/API:** solo auth/self-service: login, session, context, logout, recovery, reset e activation. Primo SysAdmin via CLI operator-only; nessuna API amministrativa HTTP.
- **Invarianti:** password/status, normalized_email unique, AUTH-INV-04, token hash-only, Session sempre con active UserRole dello stesso User, audit atomico fail-closed e append-only.
- **Test:** policy password/e-mail/Argon2 benchmark; login enumeration/throttle concorrente; confini temporali UserRole e active-role expiry; single/multi-role e assenza Session prima della scelta; rotation/token/cookie/activity; Origin+CSRF; invitation/reset replay/expiry/concurrency; delivery post-commit/failure/reissue; HMAC pseudonymization; LocalFile path/permission; audit rollback su tutte le mutation Identity; migration/privilegi.
- **Security impact:** credential storage, rate limit, session fixation/revocation, origin/CSRF e audit persistente obbligatorio.
- **Migration impact:** `20260827_0002_identity` o equivalente `DOWNGRADE_SAFE`; reference Role deterministica, nessun User demo/account V1 e nessuna FK a entità future.
- **UI flow:** login, scelta ruolo, restore, logout, activation, recovery, reset e context switch tramite ES Modules incrementali; token HttpOnly e stato sensibile solo volatile/in-memory.
- **Done:** acceptance Identity, benchmark <1s, audit atomico, guardie browser e privilegi DB passano; commit dedicato; STOP.

**Implementation evidence (branch `feat/v2-02-identity`):** revision Alembic
`20260827_0002` classificata `DOWNGRADE_SAFE`; moduli `app/v2/identity/` e
frontend incrementale `frontend/v2/`; suite PostgreSQL `tests_v2/test_identity_*`
e suite Node `tests_v2/frontend_identity.test.mjs`. La migration contiene solo
le dieci tabelle FASE 2 e i sette Role Core; Permission e RolePermission restano
vuoti e l'enforcement Authorization resta esplicitamente FASE 3.

Le correzioni audit FASE 2 mantengono invariato lo schema: aggiungono HMAC con
due secret runtime distinti, policy UserRole half-open unica, revoca deterministica
della Session su active role non eleggibile, delivery commit→adapter con reissue e
sink locale privato esterno al repository. Nessun Outbox di prodotto è introdotto.

### FASE 3 — Authorization

Obiettivo: deny-by-default, reference Permission/RolePermission, authorization engine e field policy foundation.

- **Dipendenze:** FASE 2; permission matrix, error masking e field-policy contracts approvati.
- **Decisioni:** default deny, masked 404/403 policy e field DTO; CareRelationship capability model resta congelato ma il relativo schema/enforcement resource-aware arriva in FASE 9 quando esistono Patient e Practitioner.
- **Schema:** reference data Permission e mapping RolePermission; policy engine e query predicate interfaces, senza FK a risorse future.
- **Permission/API:** enforcement RBAC e capability nel session DTO; superfici amministrative User/ruoli/sessioni protette, senza provisioning StaffMember; nessun endpoint clinico artificiale.
- **Invarianti:** AUTH-INV-01..04; default deny e no role-name check nei router.
- **Test:** default-deny, mapping RolePermission, active role/no union, admin API e DTO/field engine su risorse disponibili; matrice Patient/CareRelationship viene eseguita in FASE 9.
- **Security impact:** boundary principale PHI, denial audit/redaction.
- **Migration impact:** reference data Permission/RolePermission soltanto; nessuna CareRelationship o FK a resource future.
- **UI flow:** capability gates solo UX; backend sempre autorevole.
- **Done:** acceptance authorization e field snapshots passano; STOP.

**Implementazione FASE 3:** revision `20260830_0003` (`DOWNGRADE_SAFE`) con
catalogo Permission e RolePermission deterministici; modulo
`app/v2/authorization/` con evaluator deny-by-default basato esclusivamente sul
`Session.active_user_role_id`, projection field allowlisted e superfici Identity
admin protette. Il contesto sessione espone capability dell'unico ruolo attivo;
CareRelationship e policy Patient resource-aware restano rispettivamente F9 e
F8.

Il final gate F3/F4 rende inoltre gli ETag forti e resource-bound, vieta
l'auto-assegnazione nelle API Identity admin, applica lo scope del ruolo attivo
ai target amministrativi e verifica la matrice RolePermission esatta.

### FASE 4 — Organization

Obiettivo: struttura, Patient master, catalogo, staff clinico, qualifiche e codici.

- **Dipendenze:** FASE 3; domain ownership/lifecycle approvati.
- **Decisioni:** Organization singola, location scope, room capabilities, service snapshot, ClinicalCode catalog.
- **Schema:** Organization, Location, Patient master minimo, StaffMember e link User, scope organizzativo/location delle assegnazioni tramite migration, Room, Specialty, HealthcareService, Practitioner, PractitionerRole, ProfessionalCredential, PractitionerService, ClinicalCode.
- **Permission/API:** vero provisioning staff protetto, Health Manager manage; Reception/clinici catalog read limitato; endpoint catalog/admin definiti.
- **Invarianti:** service/credential/qualification attivi; storico preservato.
- **Test:** unique/lifecycle, expiry Clock, role field visibility, archive con riferimenti.
- **Security impact:** separazione RBAC Role/PractitionerRole e metadata clinici.
- **Migration impact:** revision organization/catalog/Patient/Staff; mapping V1 non eseguito.
- **UI flow:** gestione catalogo minima solo se nel contratto fase; responsive/accessibile.
- **Done:** service inattivo, practitioner non qualificato e credential scaduta bloccano; STOP.

**Implementazione FASE 4:** revision `20260830_0004` (`DOWNGRADE_SAFE`) con
Organization singola, Location/Room, Patient master minimo, StaffMember e
Practitioner, cataloghi Specialty/HealthcareService/ClinicalCode, qualifiche e
scope Organization/Location su UserRole. Il modulo `app/v2/organization/`
espone API master protette e query sempre filtrate sul principal derivato
dall'active role. Il provisioning account staff crea User `INVITED`, UserRole
scoped e Invitation nella stessa transazione Identity, quindi invoca
IdentityDelivery soltanto dopo il commit. I cataloghi pubblicano soltanto
service attivi e practitioner con service assignment e credential verificata
temporalmente valida; Scheduling, Appointment, CareRelationship e portale
Patient non sono stati anticipati.

Il final gate F4 prova paginazione stabile oltre 100 record con link
next/previous raggiungibili ed ETag resource-bound per le mutation master.

### FASE 5 — Scheduling

Obiettivo: disponibilità persistente, slot calcolati, first available, room allocation e DST.

- **Dipendenze:** FASE 4; ADR-006/008/009/010; scheduling/time policy approvate.
- **Decisioni:** 15m/180d, `[)` occupancy, template/exception precedence, DST gap/fold, deterministic order e protocollo lock comune a tutti i writer scheduling.
- **Schema:** AvailabilityTemplate, AvailabilityException, ClosureDay, ScheduleBlock; occupancy interface/projection concordata con FASE 6.
- **Permission/API:** manage per Health Manager/limitato Doctor; GET availability/first per Patient/Reception.
- **Invarianti:** SCHED-INV-03..05, TIME-INV-01; nessuna Slot table.
- **Test:** deterministic, horizon, qualification, room/practitioner filters, mezzanotte/fine mese/fine anno/DST, adjacent/buffer e writer concorrenti.
- **Security impact:** scoped availability non deve enumerare staff privato; input range cap.
- **Migration impact:** revision scheduling DOWNGRADE_SAFE; zero V1 import.
- **UI flow:** ricerca slot/empty/error state; timezone leggibile.
- **Done:** acceptance scheduling completa, nessun ordine DB implicito; STOP.

**Evidence F5 (2026-08-30):** revision `20260830_0005`, modelli persistenti
template/exception/closure/block e motore slot calcolato in `app/v2/scheduling/`.
`tests_v2/test_scheduling.py` prova assenza della tabella Slot, ordine canonico,
buffer, range/horizon, query count bounded, eccezioni/chiusure/blocchi, DST
gap/fold e lock multi-data. La UI ES Modules espone search/first-available.

### FASE 6 — Appointment

Obiettivo: booking/state/history/idempotency e overlap PostgreSQL.

- **Dipendenze:** FASE 5; ADR-007/017; FSM/invariants/API contracts approvati.
- **Decisioni:** ResourceOccupancy projection persistita derivata da trigger/funzione Alembic, state semantics active/inactive, lock order multi-data, Idempotency-Key fingerprint/24h, pricing snapshot, cancellation/reschedule/no-show.
- **Schema:** Appointment, AppointmentHistory, IdempotencyRecord, ResourceOccupancy e GiST `btree_gist`.
- **Permission/API:** appointment create/list/detail/reschedule/cancel/check-in/no-show; check-in può essere completato in FASE 9 dietro flag.
- **Invarianti:** SCHED-INV-01/02, APP-INV-01..03, IDEM/TX invariants.
- **Test:** 20+ concurrent same interval, trigger/reconciliation/drift/failure projection, FULFILLED storico active, occupancy oltre mezzanotte, same/different key, timeout, transition matrix, history/version, price snapshot e PG constraint mapping.
- **Security impact:** patient ownership, staff reason, CSRF, no internal ID.
- **Migration impact:** revision con exclusion constraint classificata; V1 non importata.
- **UI flow:** controlli base non ancora persona-specifici; nessun rilascio senza FASE 12 audit/outbox.
- **Done:** un solo booking confliggente, retry unico, invalid transition rejected, history preservata; STOP.

**Evidence F6 (2026-08-30):** revision `20260830_0006`, Appointment/history,
idempotency e ResourceOccupancy con trigger PostgreSQL e constraint GiST.
`tests_v2/test_appointments.py` prova replay/conflict idempotente, booking
concorrente con connessioni separate, conflitti practitioner/room/block,
snapshot prezzo, ETag/If-Match, cancel/reschedule/no-show, projection drift,
privilegi runtime e rollback audit. In questo incremento Patient-own resta
deny-by-default fino al PatientAccountLink F8; check-in/fulfillment restano F9
perché creano/chiudono Encounter. Outbox/Notification restano F12: F6 conserva
AuditEvent e AppointmentHistory sincroni e non inventa una coda anticipata.

### FASE 7 — Reception

Obiettivo UI: Oggi, Agenda, Pazienti, Sala d'attesa, Disservizi agenda.

- **Dipendenze:** FASE 6 endpoint stabili; permission matrix Reception; frontend architecture.
- **Decisioni:** route/componenti, field DTO senza clinico, schedule disruption reason.
- **Schema:** nessuno nuovo salvo read model; usa Patient/Appointment/ScheduleBlock.
- **Permission/API:** Reception book/reschedule/cancel/check-in/no-show e patient demographics.
- **Invarianti:** Reception no clinical body; state/version/idempotency mantenuti.
- **Test:** Node/component, contract, E2E Reception, 390/768/1440 browser, keyboard/modal/error.
- **Security impact:** nessun dato clinico in DOM/cache; CSRF e capability UX.
- **Migration impact:** nessuno schema inatteso; eventuale read index via migration separata.
- **UI flow:** tutti i flussi acceptance con loading/empty/error/focus.
- **Done:** book/reschedule/cancel/check-in/no-show/disruption passano; STOP.

**Evidence F7 (2026-08-30):** la slice Reception riusa Patient F4 e
Appointment F6: ricerca demografica organization-scoped, create/update con
ETag, agenda per giorno locale Europe/Rome e filtri stabili, dettaglio,
booking/reschedule/cancel/no-show con history/audit già transazionali. La SPA
Vanilla ES Modules espone ricerca/create/edit e agenda odierna soltanto con le
capability del ruolo attivo. Il vero check-in resta esplicitamente F9 perché il
contratto canonico lo rende proprietario della creazione Encounter e
ACTIVE_CARE; F7 non crea placeholder clinici.

### FASE 8 — Patient Portal

Obiettivo: Dashboard, booking, appointments, profile e notification center minimo.

- **Dipendenze:** FASE 7 con Patient persistente; Identity FASE 2 e Authorization FASE 3.
- **Decisioni:** PatientAccountLink storico `PENDING/ACTIVE/REVOKED`, re-invitation sullo stesso PENDING e nuovo record dopo REVOKED; profile fields editabili, first available UX, 24h policy messaging.
- **Schema:** PatientAccountLink con unique parziali live/active e CHECK User obbligatorio in ACTIVE; Invitation estesa al subject link se necessario. Notification resta rinviata a FASE 12.
- **Permission/API:** invito portale Reception protetto, activation integrata senza self-link, own-only Patient; availability/appointment/profile.
- **Invarianti:** IDN-INV-01, Patient A/B isolation, no room choice, no browser time authority.
- **Test:** primo invito/re-invitation/activation/revoca/nuovo binding e race unique; authorization, booking/idempotency, policy boundary, responsive/a11y, session/context.
- **Security impact:** no data clinici persistenti nel browser; generic denied/not-found.
- **Migration impact:** nuova revision Alembic richiesta per PatientAccountLink e per le sole estensioni Identity strettamente necessarie al Patient Portal; classificazione attesa `DOWNGRADE_SAFE` salvo incompatibilità concreta rilevata nel DoR FASE 8. Nessun revision ID è congelato ora.
- **UI flow:** dashboard→search→first slot→confirm→appointment; cancel/reschedule/profile.
- **Done:** own data only, first available e self-cancel passano; STOP.

**Evidence F8 (2026-08-31):** revision `20260830_0007` introduce
`PatientAccountLink` storico e i vincoli PostgreSQL parziali su link live per
Patient e binding ACTIVE per User. L'invito Reception crea o riusa soltanto il
PENDING corrente, consegna il token dopo il commit e l'attivazione atomica
crea/associa User, ruolo PATIENT, link e consumo Invitation. Revoca e nuovo
binding preservano lo storico. Le API `patients/me` e Appointment derivano il
Patient dal link ACTIVE server-side; profilo parziale con ETag, list/detail,
booking, cancel e reschedule rispettano isolamento, active role e finestra 24h.
La SPA ES Modules non offre un selettore Patient nel portale. Notification
center resta FASE 12; check-in, Encounter e CareRelationship restano FASE 9.

### FASE 9 — Encounter

Obiettivo: Encounter, Doctor Today, My Patients, Dossier shell e Patient Banner.

- **Dipendenze:** FASE 8; Encounter FSM e CareRelationship policy approvate.
- **Decisioni:** check-in atomic create, responsible Doctor, completion fields e error path.
- **Schema:** CareRelationship, Encounter, EncounterParticipant base e source links.
- **Permission/API:** Doctor relationship; Reception check-in; start/complete/error endpoints.
- **Invarianti:** CLIN-INV-01, fulfillment/check-in transaction, relationship scope.
- **Test:** check-in race, unauthorized Doctor, start/complete/version, rollback, field policy, unione/expiry/revoca CareRelationship e Patient A/B.
- **Security impact:** Patient banner minimizzato, sensitive read audit port.
- **Migration impact:** revision Encounter; no walk-in API Core.
- **UI flow:** worklist→Patient banner→start→complete; responsive/focus/errors.
- **Done:** PLANNED on check-in e completion fulfills Appointment atomicamente; STOP.

**Evidence F9 (2026-09-13):** revisions `20260913_0008` and the
`app/v2/clinical` module keep Appointment and Encounter separate, enforce one
Encounter per Appointment in PostgreSQL, and atomically coordinate check-in,
AppointmentHistory, PRE_VISIT→ACTIVE_CARE, audit, start, completion→FULFILLED,
FOLLOW_UP and entered-in-error. Doctor access requires a valid relationship;
Nurse access requires an active EncounterParticipant task. Reception, Patient,
Auditor and SysAdmin have no clinical body access. PostgreSQL race/failure tests
are the acceptance evidence for the checkpoint commit.

### FASE 10 — Clinical Record

Obiettivo: Observation, Allergy, MedicationStatement, Problem e Nurse worklist.

- **Dipendenze:** FASE 9; clinical field policy/code catalog.
- **Decisioni:** tri-state, provenance/correction, participant task scope.
- **Schema:** quattro clinical entities e participant assignments completi.
- **Permission/API:** Doctor relationship, Nurse assigned create Observation; no Nurse report.
- **Invarianti:** UNKNOWN≠KNOWN_ABSENT, completed/final records corrected not overwritten.
- **Test:** value types, provenance, field visibility, nurse assignment revoke, negative reports.
- **Security impact:** massimo rischio PHI; logging/output allowlist e audit port.
- **Migration impact:** revision clinical, nessun dato V1 inventato.
- **UI flow:** dossier sections/form/worklist con accessibility e autosave solo se esplicitamente sicuro.
- **Done:** tri-state e Nurse acceptance passano; STOP.

**Evidence F10 (2026-09-13):** revision `20260913_0009` introduces structured
Observation, Allergy, MedicationStatement and Problem tables only. Observation
typed values are DB-constrained; final corrections append a linked replacement
without overwriting the clinical value, use resource-bound ETags, and retain an
entered-in-error history. Nurse writes are limited by active participant task
scope. The dossier is allowlisted and remains unavailable to Patient Portal in
this phase. No Report, ReportVersion or Document schema is introduced.

### FASE 11 — Reports/Documents

Obiettivo: report versionati, provenance e storage documenti controllato.

- **Dipendenze:** FASE 10; ADR-013, report FSM e document policy.
- **Decisioni:** Report.status unica fonte, draft/If-Match/final/amend/error senza marker body, current_version storico; Document.kind CLINICAL/ADMINISTRATIVE e stato iniziale `PENDING_UPLOAD`; filesystem adapter; 10MiB PDF/JPEG/PNG/SHA.
- **Schema:** Report, ReportVersion, Document (`PENDING_UPLOAD/AVAILABLE/QUARANTINED/ARCHIVED`), DocumentLink.
- **Permission/API:** report create/draft/finalize/amend/read; upload/download gated.
- **Invarianti:** REP-INV-01, DOC-INV-01/02/04 e requisito PRIV-005; Reception/SysAdmin no body.
- **Test:** immutable final, amendment, concurrent draft, transizione `PENDING_UPLOAD→AVAILABLE`, malicious upload, hash/missing storage, authorization/audit port.
- **Security impact:** file boundary, nosniff/private stream, body redaction.
- **Migration impact:** revision metadata + volume/runbook; no V1 referto import.
- **UI flow:** editor draft/final confirmation, version history, upload/download/error.
- **Done:** acceptance reports/documents completa e `/ready` include storage read/write; STOP.

**Evidence F11 (2026-09-13):** revision `20260913_0010` introduces only
Report, ReportVersion, Document and DocumentLink. Report mutations use strong
resource-bound ETags; PostgreSQL keeps finalized/amended versions immutable and
enforces current-version ownership and Encounter context. Amendments append a
new version with version-local provenance. Private filesystem storage uses
server-generated keys outside repository/web roots, a 10 MiB bounded multipart
path, content-signature/MIME checks and SHA-256 verification on download;
tampered bytes quarantine the metadata. Patient access is derived from the live
account binding, while Reception remains limited to administrative documents.
`/ready` now includes the installed document-storage capability. Product Outbox
events remain deliberately deferred to FASE 12.

### FASE 12 — Audit / Outbox / Notification

Obiettivo: estendere la foundation AuditEvent persistente di FASE 2 con query/governance e introdurre outbox/worker/inbox Core.

- **Dipendenze:** FASI 2–11; ADR-014/015/016; tutti i producer port censiti.
- **Decisioni:** query Auditor, access reporting, retention hardening, analytics/denial dashboard sopra AuditEvent esistente; catalogo/allowlist/no recursion/no purge; worker lease/dedupe/dead-letter; Outbox Core esclusivamente APPOINTMENT_BOOKED/RESCHEDULED/CANCELLED e REPORT_FINALIZED/AMENDED; IdentityDelivery separata.
- **Schema:** estensioni compatibili ad AuditEvent già creato in FASE 2, OutboxEvent, Notification e constraint dedupe; AuditEvent non viene ricreato.
- **Permission/API:** Auditor query, own notifications; SysAdmin security subset.
- **Invarianti:** AUD/OUT/TX invariants; audit no clinical body.
- **Test:** forced rollback, grant, forbidden keys, worker crash/retry/order, producer integration retroattiva.
- **Security impact:** append-only e payload minimization.
- **Migration impact:** revision classificata; deploy worker coordinato.
- **UI flow:** in-app notification center e unread/read accessible.
- **Done:** rollback no effect, retry no duplicate, audit atomico; tutte le slice precedenti ritestate; STOP.

**Evidence F12 (2026-09-13):** revision `20260913_0011` extends the existing
AuditEvent with metadata-query indexes and a database-enforced metadata
allowlist, and adds only OutboxEvent and Notification. Auditor search is
explicit-column, filtered, deterministic and bounded to 100 rows per page;
the synchronous JSON export is bounded to 1000 rows, includes a SHA-256
manifest and is itself audited once without recursion or Outbox. SysAdmin has
only `audit.read.security`; clinical audit events remain unavailable.
Appointment and Report commands append exactly the five Core product events in
their business transaction. The separately invokable PostgreSQL worker uses
`FOR UPDATE SKIP LOCKED`, a 30-second lease, aggregate-version ordering,
idempotent Notification delivery, bounded retry/backoff and dead-letter after
10 attempts. Notification is IN_APP only and scoped to the recipient User.
`/ready` now checks that the installed outbox capability is queryable; an empty
queue is healthy. Python and Node acceptance tests cover rollback, crash/retry,
deduplication, two-worker contention, poison isolation, grants, API scope and
the accessible inbox UI.

### FASE 13 — Privacy Core

Obiettivo: consent history, notice version e Patient access-log view.

- **Dipendenze:** FASE 12; privacy/data lifecycle/field policy approvate.
- **Decisioni:** event consent model, published notice immutable, quali audit event sono mostrabili al Patient.
- **Schema:** ConsentRecord, PrivacyNoticeVersion; query view autorizzata.
- **Permission/API:** Reception collect; Patient own history/access log; Auditor metadata.
- **Invarianti:** nessun boolean universale/sovrascrittura; minimizzazione.
- **Test:** grant/withdraw/correct, notice versions, cross-patient deny, forbidden audit fields.
- **Security impact:** privacy transparency senza rivelare staff/security metadata eccessivo.
- **Migration impact:** revision; legacy consent solo in FASE 21.
- **UI flow:** storico consenso/accessi comprensibile e responsive.
- **Done:** history e own access events passano; STOP.

**Evidence F13 (2026-09-14):** revision `20260914_0012` introduce informative
versionate e consenso append-only con vincoli/trigger PostgreSQL, permission
atomiche e access-log Patient minimizzato. `tests_v2/test_privacy_core.py`, i
test authorization/schema/migration e `frontend_privacy.test.mjs` verificano
grant/withdraw/correction, pubblicazione/ritiro, immutabilità, ownership,
campi vietati e UI responsive a contenuto testuale. L'export clinico esteso
resta Advanced.

### FASE 14 — API Maturity

Obiettivo: uniformare pagination/search/sort/error/OpenAPI/optimistic locking.

- **Dipendenze:** FASI 1–13 endpoint inventory; ADR-011/017; error/API docs.
- **Decisioni:** default/max page, allowlist sort/filter, ETag/If-Match, compatibility policy.
- **Schema:** version già presente; soli indici misurati via migration.
- **Permission/API:** nessun endpoint unbounded; schema field-specific e error catalog completo.
- **Invarianti:** DATA-INV-01, CONCURRENT_MODIFICATION e stable order.
- **Test:** OpenAPI snapshot/diff, every error/status, pagination bounds, stale ETag, forbidden fields.
- **Security impact:** enumeration/range cap e error sanitization.
- **Migration impact:** eventuali indici DOWNGRADE_SAFE.
- **UI flow:** pagination/search/sort/error mapping centralizzato.
- **Done:** contract suite verde e OpenAPI coerente; STOP.

**Evidence F14 (2026-09-14):** `app/v2/shared/pagination.py` uniforma default
25/max100 e link nullable; anche gli elenchi Identity sono ora bounded.
Middleware request ID, handler framework/unexpected e modelli OpenAPI
garantiscono envelope pubblico senza stack/SQL/constraint. L'inventario
versionato `docs/v2/openapi-v2.json` e `test_api_maturity.py` bloccano route
duplicate, route senza autenticazione esplicita, drift, limiti incoerenti,
pagination con oltre 100 righe e correlation ID non sicuri.

### FASE 15 — Data Lifecycle

Obiettivo: archive, expiry e preparazione di una futura policy retention; nessun purge automatico Core.

- **Dipendenze:** FASE 14; lifecycle/ownership e approvazione DPO owner.
- **Decisioni:** retention deployment/privacy da approvare; nessun purge automatico Core per AuditEvent, Outbox, Notification o dati clinici; legal hold e approval per eventuale evoluzione.
- **Schema:** archive/status/legal-hold fields necessari; nessun job purge automatico.
- **Permission/API:** archive/restore solo ruoli governance espliciti; nessun endpoint purge Core.
- **Invarianti:** history/ref/report/audit preservati, normal app no Audit delete.
- **Test:** FK history, expiry jobs, legal hold e DB grants; eventuale purge futuro richiederà nuovi test/ADR.
- **Security impact:** deletion/retention entrambi ad alto rischio.
- **Migration impact:** archive fields classificati; nessuna migration distruttiva/purge Core.
- **UI flow:** archived state e governance confirmations se previste.
- **Done:** acceptance archive/expiry completa e retention non approvata resta non automatizzata; STOP.

**Evidence F15 (2026-09-14):** `app/v2/lifecycle/` espone transizioni soft-state
scoped, motivate, auditate e ottimistiche per i master assegnati. Booking e
scheduling rivalidano Organization/Patient e condividono lock globali con
Service/Location/Room/Practitioner. Le liste operative escludono gli archiviati,
mentre riferimenti e storico restano intatti. `test_lifecycle.py` copre
archive/restore, blocco dei nuovi flussi, conservazione Appointment/history e
race PostgreSQL service/practitioner contro booking. Nessun purge o migration
distruttiva è stato introdotto.

Il self-audit F15 estende la stessa regola ai writer di availability,
exception, closure e schedule block: lock globali e rivalidazione post-lock
impediscono nuovi riferimenti a Organization/Service/Location/Room/Practitioner
o StaffMember non attivi.

### FASE 16 — Operations

Obiettivo: backup DB/documenti/manifest, restore, health/readiness.

- **Dipendenze:** FASE 15; operations/rollback policy e storage definitivi.
- **Decisioni:** schedule/retention/ownership backup, RPO24h/RTO2h; readiness aggiunge worker/outbox da FASE 12 e storage da FASE 11 senza anticiparli in FASE 1.
- **Schema:** backup metadata opzionale, nessun clinical body.
- **Permission/API:** health public minimale, ready operativo minimale; restore fuori API ordinaria.
- **Invarianti:** PostgreSQL+document bytes+manifest/hash stesso backup; metadata senza file = restore failed; session/token handling after restore.
- **Test:** restore temporaneo, checksum, smoke authorization/booking/document.
- **Security impact:** encryption/access/secret e break-glass.
- **Migration impact:** rehearsal su current head.
- **UI flow:** nessun frontend clinico.
- **Done:** restore e smoke passano entro target; STOP.

**Evidence F16 (2026-09-14):** `scripts/backup_v2.py`,
`scripts/verify_backup_v2.py` e `scripts/restore_v2.py` governano un dump
PostgreSQL 17 custom su snapshot esportato, la copia verificata dei document
bytes e un manifest SHA-256 con revision Alembic, build/timestamp, conteggi e
metadata. `test_backup_restore.py` esegue backup e restore reali su un nuovo
`salus_restore_*`, verifica relazioni Report/Document, hash, session/token
revocation e distrugge il target; copre inoltre dump fallito, file mancante o
corrotto, manifest/versione alterati, destinazioni preesistenti e restore
parziale. Il tool non sovrascrive target e non implementa PITR, HA o cifratura.

### FASE 17 — Docker

Obiettivo: Compose Core frontend/backend/worker/postgres con volumi persistenti.

- **Dipendenze:** FASE 16; port/config/health definiti.
- **Decisioni:** image base pin, non-root, network, volume, migration one-shot.
- **Schema:** nessuno; migration job usa Alembic.
- **Permission/API:** nessuna porta DB/storage pubblica non necessaria.
- **Invarianti:** artifact unico API/worker; document volume non web root.
- **Test:** `docker compose up`, health, restart persistence, fresh volume migrate.
- **Security impact:** secrets, image scan, least privilege.
- **Migration impact:** startup non esegue migration concorrenti.
- **UI flow:** frontend raggiunge API per config ambiente.
- **Done:** servizi healthy e dati persistenti; STOP.

**Evidence F17 (2026-09-14):** `Dockerfile` produce l'unico artifact non-root
per migration/API/worker, `Dockerfile.frontend` serve la SPA V2 e
`compose.v2.yml` orchestra PostgreSQL 17.11 privato, migration one-shot, web,
worker e volumi persistenti. I secret sono file-mounted e lo stack non monta
sorgenti, Docker socket o database V1. `test_deployment.py` verifica il shape;
uno smoke `salus_test_f17` fresh-volume ha raggiunto Alembic `20260914_0013`,
`/health`, `/ready`, `/api/v2` e frontend 200, ha preservato un marker storage
dopo restart e ha terminato/rimosso soltanto lo stack isolato.

### FASE 18 — Security Hardening

Obiettivo: completare CSRF/CSP/headers/rate/request/CORS/session/upload/error/dependency controls.

- **Dipendenze:** FASE 17; threat model e route inventory.
- **Decisioni:** CSP sources/CDN integrity, rate budgets, trusted proxy/origin, blocklist/common-password corpus e throttle distribuito/proxy-aware.
- **Schema:** rate/security storage se necessario; nessun PHI.
- **Permission/API:** review completa default deny e error masking.
- **Invarianti:** SEC requirements e audit redaction.
- **Test:** OWASP-style negative, CSRF/XSS/upload/enumeration/rate/session/dependency scan.
- **Security impact:** fase owner Security; finding critico blocca.
- **Migration impact:** solo se rate/event store nuovo, classificato.
- **UI flow:** CSP-compatible assets, session expiry/re-auth feedback.
- **Done:** checklist e test passano; STOP.

**Evidence F18 (2026-09-14):** la policy password conserva esattamente i
code point immessi (nessun trim/normalizzazione) e applica una blocklist Core
versionata con confronto case-insensitive prima di activation/reset. Il client
address canonico usa il peer ASGI oppure una catena `X-Forwarded-For` risolta da
destra solo quando il peer appartiene a `TRUSTED_PROXIES`; header malformati o
peer non fidati ricadono sul peer. Uvicorn non interpreta autonomamente proxy
header. API e reverse proxy applicano CSP senza inline/eval, frame protection,
nosniff, referrer policy e no-store; HSTS è emesso soltanto nel profilo HTTPS
production-like. `test_security_hardening.py` più le regression Identity,
Document, Origin/CSRF e deployment costituiscono l'evidence verificata.
Il dependency gate ha inoltre aggiornato in modo mirato FastAPI/Starlette e
pytest alle minime linee compatibili prive degli advisory rilevati; il lock
universale è deterministico e `pip-audit` non segnala vulnerabilità note.

### FASE 19 — Observability

Obiettivo: request ID, log strutturati, latency/error/DB/worker metriche senza clinico.

- **Dipendenze:** FASE 18; metriche/alert e audit separation approvati.
- **Decisioni:** label cardinality, retention/redaction, alert thresholds.
- **Schema:** nessuna tabella clinica; backend metrics/log adapter.
- **Permission/API:** metrics endpoint ristretto; no public internals.
- **Invarianti:** nessun body/token/PII nei log/metriche.
- **Test:** log capture forbidden keys, correlation, alert/failure smoke.
- **Security impact:** osservabilità può diventare canale di esfiltrazione.
- **Migration impact:** nessuno.
- **UI flow:** nessuno Core.
- **Done:** segnali e redaction verificati; STOP.

**Evidence F19 (2026-09-14):** il middleware API emette JSON strutturato con
request ID, route template, metodo, status e durata, disabilitando access log
raw di Uvicorn/Nginx. Lo stesso request ID già persiste in AuditEvent e Outbox
ed è riportato dai log claim/delivery del worker. Registry bounded espone
counter/errori e histogram HTTP, pool gauge, stato/lag/retry Outbox e outcome/
durata worker. `/metrics` API e porta worker 9100 restano soltanto sulla rete
backend; il reverse proxy pubblico risponde 404. Test di cardinalità vietano
UUID/e-mail/raw path come label. Nessun tracing è introdotto: distributed
tracing resta Advanced secondo il threat model.

### FASE 20 — Demo Data

Obiettivo: dataset V2 sintetico e deterministico.

- **Dipendenze:** FASE 19; schema Core stabile e data ownership.
- **Decisioni:** seed V2 separato, marker ambiente e volume/count profile.
- **Schema:** nessuno ad hoc.
- **Permission/API:** account demo multi-role espliciti, password solo dev/demo.
- **Invarianti:** zero dati reali, guard impedisce prod/V1, stati/relazioni coerenti.
- **Test:** determinismo, referential integrity, no duplicate/forbidden patterns.
- **Security impact:** credenziali demo non abilitate fuori demo.
- **Migration impact:** loader idempotente solo non-prod; non `seed.py` V1.
- **UI flow:** dataset copre tutti gli empty/populated/error scenario.
- **Done:** generazione verificata e documentata; STOP.

**Evidence F20 (2026-09-14):** `app.v2.demo.generator` e
`scripts/generate_v2_demo.py` producono un dataset Core compatto usando un seed
e un reference time timezone-aware espliciti. Public UUID, codici, intervalli e
contenuti sono deterministici; gli indirizzi appartengono al dominio dimostrativo
`demo.example.com` e documenti/referti dichiarano il carattere sintetico. Il
guard ammette soltanto `APP_ENV=demo` su `salus_demo`, oppure un target test che
supera integralmente ADR-019, e viene valutato prima dell'Engine nel comando.
Un rerun con lo stesso seed è idempotente e verifica i conteggi, mentre un
dataset parziale o un reference time differente falliscono chiusi. Il percorso
copre Reception, Patient, Doctor e Auditor senza leggere né chiamare `seed.py`
o SQLite V1. Evidence: `tests_v2/test_demo_data.py`.

### FASE 21 — V1 Migration

Obiettivo: migrare esclusivamente una copia protetta con conteggi/relazioni riconciliati.

- **Dipendenze:** FASE 20; migration/rollback mapping e remediation approvati; hash V1.
- **Decisioni:** mapping organization/location/service/room, timestamp ambigui e dati invalidi; nessun valore inventato.
- **Schema:** staging/import batch/source key; current Alembic head.
- **Permission/API:** nessun User/link automatico; authorization defaults post-import.
- **Invarianti:** source read-only/hash invariato, count/state/report version/FK.
- **Test:** dry-run, rerun idempotente, invalid data stop, auth smoke, restore.
- **Security impact:** copia dati protetta e accesso temporaneo minimo.
- **Migration impact:** import dati separato dalle revision schema; rollback via restore.
- **UI flow:** review read-only import in ambiente V2 temporaneo.
- **Done:** conteggi/relazioni spiegati, evidence e source immutata; STOP.

**Evidence F21 (2026-09-14):** revision `20260914_0014`, package
`app.v2.migration`, CLI `scripts/migrate_v1_to_v2.py`, mapping esplicito
`docs/v2/v1-migration-mapping.example.json` e test di schema corrotto/errato,
chiavi duplicate, relazioni rotte, stato sconosciuto, target non vuoto, hash e
document mismatch, rollback atomico e rerun. Il dry-run da copia V1 verificata
su `salus_test_migration_real_f21` ha prodotto 21 Appointment, 15 Encounter,
10 Report/Version FINAL e 8 ConsentRecord; 8 PRENOTATA passate sono remediation,
zero User/Availability/CareRelationship/credential verificata sono inventati.
Il target è stato distrutto e SHA-256 V1 è rimasto invariato. Dettagli e
nullability import-only sono in `migration-plan.md`.

### FASE 22 — CI

Obiettivo: automatizzare il fast gate e release jobs definiti.

- **Dipendenze:** FASE 21; comandi/test/containers stabili.
- **Decisioni:** required checks, runner, cache/artifact/secret policy.
- **Schema:** PG ephemeral e migration matrix.
- **Permission/API:** contract/authorization suite required.
- **Invarianti:** test DB guard, no real data/artifact secrets.
- **Test:** fast gate static/backend/frontend/authorization/contract/migration/dependency/secret; test DB guard verifica acknowledgement esatto e grammatica chiusa `salus_test`/`salus_test_<suffix>`, rifiutando ogni ambiente non-test; full E2E, restore e performance come heavy/release gate; intentional failure checks.
- **Security impact:** supply chain/CI permissions; dependency/vulnerability e secret scan nel fast gate; SBOM come release evidence.
- **Migration impact:** fresh/upgrade/downgrade/import jobs.
- **UI flow:** Node/E2E/a11y smoke.
- **Done:** fast gate automatico verde e bloccante; STOP.

**Evidence F22 (2026-09-14):** GitHub Actions implementa i workflow versionati
`v2-fast.yml`, `v2-heavy.yml` e `v2-release-evidence.yml`. Python 3.12.13,
Node 24.15.0, uv 0.11.32 e PostgreSQL 17.11 sono pin espliciti; installazione e
test usano esclusivamente `requirements.txt`, mentre un compile conservativo
su una copia temporanea del lock verifica il no-drift. Action esterne sono bloccate a commit SHA,
permessi sono read-only e i job non usano secret reali. I tool
`scripts/ci/validate_workflows.py`, `generate_sbom.py` e
`generate_release_metadata.py` rendono verificabili policy e release evidence;
`tests_v2/test_ci_pipeline.py` copre inventory, pin, fail-closed e
determinismo. SBOM/OpenAPI/metadata sono i soli artifact della pipeline release.

### FASE 23 — Core Validation

Obiettivo: E2E completo Reception→Patient→Doctor→Report→Auditor e test negativi/concorrenza/idempotency.

- **Dipendenze:** FASE 22; stack Core integrato e audit/outbox attivi.
- **Decisioni:** scenario fixture/Clock ed evidence format.
- **Schema:** current head; nessuna modifica opportunistica.
- **Permission/API:** tutti i contract Core congelati.
- **Invarianti:** tutte quelle in invariants.md.
- **Test:** E2E principale, Reception/SysAdmin/Doctor deny, double booking, duplicate retry, worker failure.
- **Security impact:** validation sign-off; finding torna alla fase owner.
- **Migration impact:** suite sia fresh sia imported synthetic V1.
- **UI flow:** desktop/mobile multi-role con console/network puliti.
- **Done:** tutti gli scenari passano; risultati reali registrati; STOP.

### FASE 24 — Performance

Obiettivo: misurare i target congelati.

- **Dipendenze:** FASE 23; dataset/hardware/OS/PG dichiarati.
- **Decisioni:** concurrency profile e baseline version.
- **Schema:** indici current; ogni tuning richiede migration e nuova misura.
- **Permission/API:** carico include auth/audit reali.
- **Invarianti:** zero double booking/deadlock/duplicate sotto carico.
- **Test:** p50/p95/error come primari sul dataset 50k Patient/200k Appointment/500k AuditEvent; max informativo, p99 opzionale con campione; query plans; Outbox lag p95 solo con worker.
- **Security impact:** metriche/load data sintetici, no log PHI.
- **Migration impact:** analyze/index changes tracciati.
- **UI flow:** performance smoke pagine Core opzionale ma misurato.
- **Done:** report reale contro target, nessun risultato inventato; STOP.

### FASE 25 — Accessibility

Obiettivo: audit completo Core UI rispetto al target/riferimento WCAG 2.2 AA, senza dichiarare certificazione o conformità già ottenuta.

- **Dipendenze:** FASE 24 UI stabile; accessibility plan/scenari.
- **Decisioni:** browser/AT support matrix.
- **Schema:** nessun cambiamento salvo fix autorizzati.
- **Permission:** matrice già congelata; nessun bypass per accomodare la UI.
- **API:** error/capability semantics stabili.
- **Invarianti:** A11Y-001..003 e security non indebolita da alternative accessibili.
- **Test:** axe + keyboard + NVDA + zoom/reflow + 390/768/1440.
- **Security impact:** ARIA/DOM non espone dati nascosti.
- **Migration impact:** nessuno.
- **UI flow:** tutti Core inclusi dialog/error/session.
- **Done:** report e defect risolti/triaged secondo gate; STOP.

### FASE 26 — UAT

Obiettivo: eseguire UAT moderato su quattro journey Core con 3–5 partecipanti quando realisticamente disponibili, sul dataset sintetico.

- **Dipendenze:** FASE 25; RC deployata, tester/ruoli e checklist pronti.
- **Decisioni:** owner/sign-off e severity policy.
- **Schema:** frozen candidate; cambi richiedono ritorno fase/ADR.
- **Permission:** matrice frozen e account UAT con scope controllato.
- **API:** contract frozen candidate.
- **Invarianti:** nessuna waiver authorization/privacy/data integrity.
- **Test:** journey Reception/Doctor/Patient/SysAdmin con completion/time/errori/assistenza/feedback; gli altri item 01–16 sono checklist security/operations/accessibility/acceptance.
- **Security impact:** account/test data isolati, session cleanup.
- **Migration impact:** restore scenario incluso.
- **UI flow:** workflow persona end-to-end.
- **Done:** zero Severity 1 irrisolte e zero Severity 2 irrisolte nei journey Core, secondo definizioni uat-plan; sign-off; non inventare risultati; STOP.

**Evidence F26 (2026-09-15/16):** i quattro journey Core Patient, Reception,
Doctor e SysAdmin sono PASS sullo stack isolato `salus-f26` e sul dataset
sintetico F20. I sei finding deterministici emersi sono stati corretti e coperti
da regressioni; zero Severity 1/2 resta aperta. Non essendo disponibili tester
umani, l'evidence è classificata come structured acceptance agent-assisted e
non dichiara una UAT moderata con 3–5 partecipanti. Dettaglio in
`evidence/f26-uat.md`.

### FASE 27 — Fresh Clone

Obiettivo: provare riproducibilità in directory nuova senza risorse storiche.

- **Dipendenze:** FASE 26; documentazione setup/release completa.
- **Decisioni:** versioni esatte entro la support matrix congelata e release evidence.
- **Schema:** migrate da zero; dataset demo V2 soltanto.
- **Permission/API:** smoke tutti ruoli/contract minimi.
- **Invarianti:** nessuna dipendenza da chat, V1, file locali o secret committed.
- **Test:** clone→env→compose→migrate→demo seed→smoke→core tests.
- **Security impact:** secret/example e demo guards.
- **Migration impact:** fresh head e backup smoke.
- **UI flow:** browser smoke desktop/mobile.
- **Done:** reviewer riproduce tutto; STOP.

**Evidence F27 (2026-09-16):** un clone temporaneo nuovo, privo di file ignorati
o risorse storiche, ha completato build Docker no-cache, PostgreSQL/migration da
zero, web, worker, frontend, storage, demo, health/readiness, metriche protette,
smoke booking/referto e fast gate. Le dipendenze nascoste rilevate (script demo
assente dall'immagine, acknowledgement Compose vuoto, porta DB test fissa,
prerequisiti di interpolazione e OpenAPI non prodotto dal lock) sono state
corrette e la prova ripetuta. Dettaglio in `evidence/f27-fresh-clone.md`.

### FASE 28 — Core Freeze

Obiettivo: congelare evidence Core e proporre `v2.0.0-rc1` senza crearlo.

- **Dipendenze:** FASE 27; traceability Core VERIFIED; nessun gate rosso.
- **Decisioni:** known limitations e Advanced esclusi confermati.
- **Schema:** migration head congelato.
- **Permission:** authorization matrix congelata e verificata.
- **API:** OpenAPI congelata.
- **Invarianti:** tutte tracciate e verificate.
- **Test:** report requirement, test, authorization, performance, a11y, UAT, migration e recovery completi.
- **Security impact:** final risk acceptance e SBOM/scan.
- **Migration impact:** release/rollback manifest finale.
- **UI flow:** evidence Core finale.
- **Done:** documenti generati, proposta rc1; tag solo su autorizzazione; STOP.

**Evidence F28 (2026-09-16):** il gate finale ha prodotto 399 test backend V2,
25 frontend V2, 37 backend V1 tramite safe runner e 112 frontend V1, tutti
verdi. Lock, OpenAPI, SBOM, vulnerability scan, workflow/repository policy e
Docker release smoke sono riproducibili; traceability Core non contiene stati
`PLANNED` o `PARTIALLY_VERIFIED`. Il residuo `late` è derivato dalla history di
check-in e testato ai confini senza nuovo stato persistito. Evidence completa
in `evidence/f28-core-freeze.md`. `v2.0.0-rc1` resta soltanto proposto: nessun
tag è creato senza autorizzazione esplicita.

## CURRENT POST-RC1 DESIGN CONTRACT — F29–F33

### FASE 29 — UI design freeze + single-role impact audit

**DESIGN FROZEN, B29-01 risolto dal product owner.** Solo docs/v2; nessuna
implementazione runtime. [ADR-021](adr/ADR-021-single-role-account-contexts.md),
[design system](ui-design-system.md), [catalogo 53 mockup](ui-mockup-catalog.md),
[impact plan e DoR](ui-redesign-impact-plan.md), [evidence](evidence/f29-design-freeze.md).
Account ed email distinti per contesto; UserRole storico; nessuna scelta utente.
DoR F30 PASS documentale; esecuzione F30 non avviata né implicitamente autorizzata.

### FASE 30 — Single-role persistence, session/auth e provisioning

**IMPLEMENTED sul branch F30; final gate indipendente.** Model A usa UserRole storico,
`is_current` e unique parziale PostgreSQL. La revision 0015 fa preflight fail-closed,
revoca le Session al cutover ed è `FORWARD_FIX_ONLY` con dati. Login richiede
`account_context`, `/auth/context`, picker e alternative roles sono rimossi.
Reassignment Staff crea una nuova riga, revoca tutte le Session e audita in modo
atomico con `If-Match` e motivo. Staff provisioning e Patient redemption applicano
single-role e collisione email globale serializzata. Le tre route login minime sono
operative senza anticipare shell o redesign F31. OpenAPI, test ed evidence F30 sono
aggiornati; nessuna Person globale o capability SYSADMIN clinica è introdotta.

### FASE 31 — Design system, shell e flussi principali

Tokens/componenti condivisi, router e tre shell, header/sidebar/off-canvas,
stati/error summary/modali/drawer; Authentication, Reception e Patient Portal.
Riutilizzare client/controller ES Modules correggendo cleanup, asset annidati,
timeout e retry idempotente. Nessun framework o dipendenza implicita.
Gate: capability UX coerenti con server, route/deep-link/back, stati completi,
keyboard/reflow e test dei flussi principali. GAP ancora aperti espliciti.

**Evidence F31 (2026-09-19):** `frontend/v2` implementa token, componenti,
router e lifecycle, AuthShell/StaffShell/PatientShell, Authentication, Reception
e Patient Portal senza framework o nuove dipendenze. ETag e capability restano
riusati, booking conserva l'idempotency key per tentativo, route change abortisce
le richieste e i mockup obsoleti non sono implementati. Alla chiusura F31 GAP-02
restava esplicito: la creazione Patient era disabilitata finché la sessione non esponeva lo scope
organizzativo richiesto, senza chiedere UUID tecnici. Dettagli e gate in
`evidence/f31-ui-core.md`; quella evidence non anticipava F32/F33.

### FASE 32 — Clinical, governance e Administration

Doctor, Nurse, Auditor, Health Manager, Administration; proiezioni minime necessarie
dei GAP-01..13, entro capability/field policy esistenti.
Safety context paziente/DOB/Encounter autorevole prima delle azioni cliniche.
Provisioning senza catalogo generale SYSADMIN, audit export JSON, no funzioni
inventate nei mockup. Endpoint finale delle proiezioni deciso e testato qui.
Gate: negative cross-patient/cross-scope, stale response, role boundaries e
assenza di dati clinici in Administration; chiusura o riduzione esplicita dei gap.

**Evidence F32 (2026-09-19):** implementati workspace e route distinti per
Doctor, Nurse, Auditor, Health Manager e SYSADMIN. Encounter e report espongono
proiezioni autorizzate per safety context; governance usa proiezioni scoped e
Administration solo metadati Identity/sicurezza. Sono inclusi paginazione,
documenti clinici gated, export audit JSON, informative versionate e provisioning
single-role. Nessuna migration o dipendenza nuova. Dettagli, scostamenti e gate
nel report `evidence/f32-clinical-governance-admin.md`.

### FASE 33 — Responsive/accessibilità, regression e RC2 gate

Tutti i viewport/reflow e keyboard/focus, contrasto e safety sticky; visual regression
sui mockup correnti con scostamenti funzionali motivati.
Full regression V2, V1 solo runner sicuro, fresh clone, upgrade/migration/remediation,
backup/rollback e security; nuove evidenze per il runtime post-RC1.
RC2 solo dopo gate completo e autorizzazione separata per release/tag/merge/push.
Nessun risultato RC1 viene riattribuito come verifica del nuovo contratto.

**Evidence F33 (2026-09-20): PASS SELF-AUDIT.** Gate Chrome su 30
context/viewport, regressione V2/V1, migration e Alembic zero-drift,
backup/restore, V1→V2, performance 50k/200k/500k, supply chain e fresh clone
post-fix sono verdi. I finding release-critical F33-FG-001..003 sono risolti.
Vedi `evidence/f33-final-validation.md`. RC2 non è stata creata: merge, tag e
push richiedono final release gate indipendente e autorizzazione separata.

## ADVANCED — solo dopo Core Freeze

Ogni voce richiede mini-scope, ADR/traceability, DoR completo e autorizzazione separata: Delegation, Payments, Waitlist, e-mail/SMS, ServiceRequest, ProcedureConsent, CorrectionRequest, export clinico esteso, CSV import, Patient Merge, Data Quality workflow, Security Incident workflow, FHIR, OIDC, RLS, antivirus/object storage e HA. Nessuna voce Advanced diventa dipendenza Core retroattiva. L'MFA non è più Advanced: è stata promossa da ADR-040 e attuata in C02 (ADR-042, sezione «Collaudo V5 — fasi C00–C11»).

## Collaudo V5 — fasi C00–C11

Audit per ruolo e collaudo di V5. Il dettaglio di C00–C10 è in `C00_ROLE_AUDIT_ROADMAP.md` (artefatto locale del collaudo); qui si fissa la sequenza e la fase finale.

| Fase | Ambito |
|---|---|
| C01 | Ambiente QA, smoke e prove dinamiche dei finding High |
| C02 | Autenticazione (3 contesti), shell condivise, MFA (ADR-040, ADR-042), percorso alternativo durante il blocco, recupero dell'account |
| C03–C09 | RECEPTION, PATIENT, DOCTOR, NURSE, HEALTH_MANAGER, SYSADMIN, AUDITOR |
| C10 | UI/UX globale, sicurezza globale, QA finale |
| **C11** | **Collaudo integrato finale** (aggiunto il 2026-12-02 su richiesta dell'utente): percorsi end-to-end tra ruoli con le correzioni C01–C10 integrate; regressione completa (backend, frontend, lane Playwright); QA reale nel browser dei 7 ruoli a 7 larghezze con MFA attiva, inclusa la cerimonia passkey reale (C02-BL-06); restore drill; scansione di sicurezza; verifica della Definition of Release Ready. La produzione resta BLOCKED fino alla decisione dell'utente. |

## FUTURE WORK

Microservizi, multi-tenancy multi-organizzazione, interoperabilità FHIR completa, telemedicina, pagamenti estesi, prescrizione elettronica, app native e AI clinica. Richiedono nuova roadmap, threat model e valutazione normativa.

## Release finale e changelog

Prima di `v2.0.0`: rieseguire CI, fresh clone, migration, backup/restore, E2E, authorization, concurrency, idempotency, worker retry, performance, accessibility, UAT e demo. Creare/aggiornare `CHANGELOG.md` solo nella fase autorizzata con milestone `v1.0.0`, `v2.0.0-rc1`, `v2.0.0`. Tag soltanto dopo autorizzazione.

## Protocollo di chiusura di ogni fase

Eseguire test pertinenti (unit/domain/integration/authorization/contract/frontend/migration/concurrency/security), browser 390×844, 768×1024 e 1440×900 quando UI, controllando console/network/focus/keyboard/ARIA/overflow. Prima del commit: `git diff --check`, `git status`, `git diff --stat`; esaminare file fuori scope. Aggiornare traceability, ADR/contratti/documenti interessati. Un commit locale, nessun push. Il report finale include fase, requirements, branch/HEAD, file, migration/entities/API/UI/permissions/invariants/time/transactions/concurrency/idempotency/outbox/audit/security/test/browser/DB/V1 integrity/performance/decisioni/debito/traceability/commit/issues. Poi **STOP**.

## POST-RC2 VISUAL WORK — F34+

### FASE 34 — Tailwind Foundation

**IMPLEMENTED localmente; visual baseline invariata.** Tailwind CSS 4 è
introdotto soltanto come compilatore CSS di sviluppo: prefisso `tw:`, Preflight
omesso, source scan limitato al frontend V2, output statico versionato e runtime
Vanilla JS/ES Modules invariato. F34 non adotta utility nei componenti e non
modifica token/layout: il suo gate è assenza di regressioni visuali rispetto
alla RC2. Decisione in [ADR-022](adr/ADR-022-tailwind-build-time-layer.md) ed
evidence in [evidence/f34-tailwind-foundation.md](evidence/f34-tailwind-foundation.md).

Le fasi successive possono adottare progressivamente Tailwind senza riaprire
F0–F33 e senza usare i mockup per introdurre nuove capability funzionali.

### FASE 35 — Salus Design System

**IMPLEMENTED localmente; visual baseline RC2 invariata.** F35 definisce un unico
contratto semantico in `styles/tokens.css` per palette, stati, tipografia, spacing,
radius, focus, elevation, layout, layering e motion; normalizza i fogli componenti
per consumare quel contratto e mappa gli stessi token in Tailwind con `@theme
static`. Prefisso `tw:` e Preflight OFF restano invariati.

Gate F35: test frontend design-system PASS, screenshot before/after equivalenti
sulle auth representative e harness componenti, nessuna modifica a API, routing,
authorization, schema, backend o F0–F33. Decisione in
[ADR-023](adr/ADR-023-salus-design-system-token-contract.md) ed evidence in
[evidence/f35-design-system.md](evidence/f35-design-system.md).

### FASE 36 — Asset System

**IMPLEMENTED localmente; delta visuale limitato a brand/iconografia condivisa.**
F36 introduce `frontend/v2/assets/`, mark/favicons SVG canonici, illustrazioni
trasparenti curate dai mockup CURRENT con manifest SHA-256 e un subset SVG locale
Lucide-compatible con licenza/provenienza versionate. I glyph Unicode condivisi
sono sostituiti dall'helper `js/icons.mjs`; nessun CDN/icon font/runtime package.

F36 non posiziona ancora le illustrazioni Authentication e non cambia API, routing,
authorization, schema o capability. Il wordmark resta testo HTML. Nessun binario
font viene aggiunto: resta lo stack resiliente F35. Screenshot before/after sono
obbligatori e documentati in [evidence F36](evidence/f36-asset-system.md). Decisione
in [ADR-024](adr/ADR-024-local-asset-and-icon-system.md).

F37+ è responsabile del restyling/composizione delle pagine con gli asset F36.

### FASE 37 — Authentication

**IMPLEMENTED + FIDELITY REVIEW PASS locale.** Le sei superfici pubbliche Authentication sono state
riallineate al linguaggio visuale dei mockup CURRENT usando Salus Design System F35
e asset F36: Patient/Staff/Administration login, activation, recovery e reset. La
review successiva alla prima F37 ha corretto scala/posizionamento di branding, card,
artwork, Admin geometry, Staff campus, Activation, Recovery e Reset; sono inoltre
versionati gli stati success reali di Recovery e Reset. Account context e single-role
restano invariati; nessun role picker/switch. Activation/reset mantengono il token
esplicito del contratto corrente e recovery/reset non mostrano successi prima del
commit. Password visibility e confirmation sono controlli client-side, senza modifica
del payload backend.

Screenshot before/after e confronto mockup sono obbligatori e versionati in
[evidence F37](evidence/f37-authentication.md) e [fidelity correction](evidence/f37-fidelity-fix.md). Decisione in
[ADR-025](adr/ADR-025-authentication-visual-composition.md).

### FASE 38 — Global Shell

**IMPLEMENTED localmente; authenticated shell contract consolidated.** F38
riallinea le shell Patient, Staff e Administration ai mockup CURRENT senza
modificare contenuto pagina o contratti backend: header/brand, contesto passivo,
navigazione desktop, sidebar/off-canvas, Patient bottom navigation, account menu,
notification drawer e footer condiviso. Il bug del simbolo `PATIENT_NAV` mancante
è chiuso con le cinque route Patient già esistenti.

Single-role resta definitivo: nessun picker/switch e nessuna action di Settings o
Change Password inventata dal mockup. Il notification drawer usa solo list/read
esistenti e non espone bulk-read non supportato. Gate frontend ed evidence in
[evidence F38](evidence/f38-global-shell.md); decisione in
[ADR-026](adr/ADR-026-global-shell-composition.md). F39+ resta responsabile del
restyling del contenuto specifico dei workspace.

### FASE 39 — Patient Portal

**IMPLEMENTED localmente; Patient content fidelity + contract gate PASS.** F39
riallinea al set CURRENT il contenuto del Portale Paziente senza riaprire la
Global Shell F38: Home, Appuntamenti/dettaglio, booking con conferma, Referti e
dettaglio/documenti, Profilo e Privacy. Il booking Patient ha ora una composizione
dedicata e non riusa la UI Reception, ma conserva lo stesso scheduling controller,
idempotenza e own-patient contract senza selector/public id del paziente.

Report visibility resta limitata agli stati già autorizzati; Profile conserva
l'update ETag-aware; Privacy usa current notice, own consents e own minimized access
log senza inventare identità staff o campi audit. Nessuna Settings/Change Password,
capability, endpoint, schema o stato persistito viene dedotto dai mockup.

Gate e screenshot before/after in
[evidence F39](evidence/f39-patient-portal.md); decisione in
[ADR-027](adr/ADR-027-patient-portal-content-composition.md). A seguito della revisione
IA del 21/09/2026, Privacy è una destinazione secondaria figlia di Profilo: la
navigazione primaria Patient espone Home, Appuntamenti, Referti e Profilo; la route
`/app/patient/privacy` resta diretta e Profilo rimane lo stato attivo durante la
navigazione Privacy. F40 resta responsabile del contenuto Reception.

### FASE 40 — Reception

**IMPLEMENTED localmente; Reception content fidelity + responsive gate PASS.** F40
riallinea il workspace Reception ai mockup CURRENT senza riaprire la Global Shell
F38: Panoramica/Agenda di oggi, Agenda completa, ricerca e dettaglio paziente,
nuovo paziente, booking assistito a quattro passaggi, dettaglio appuntamento con
check-in e Centro notifiche.

L'implementazione riusa esclusivamente i controller/API già esistenti per Patient,
Appointment, Catalog, Scheduling, Portal e Notifications. Nessuna timeline
amministrativa, stanza/ambulatorio, nota booking, bulk notification action o dato
clinico viene inventato quando non è disponibile nel contratto. Le azioni
appuntamento restano capability/state-aware.

Desktop e mobile sono coperti da screenshot before/after e confronto con mockup;
il layout è verificato senza overflow orizzontale a 320/360/390/412 CSS px. Gate
ed evidence in [evidence F40](evidence/f40-reception.md); decisione in
[ADR-028](adr/ADR-028-reception-workspace-composition.md).

### FASE 41 — Doctor

**IMPLEMENTED localmente; Doctor content fidelity + responsive gate PASS.** F41
riallinea il workspace Doctor ai mockup CURRENT senza riaprire la Global Shell F38:
Oggi/worklist, Encounter workspace, Parametri e osservazioni, Problemi e allergie,
Editor referto, Referto finalizzato/versioni/documenti e Correzione referto.

`01_Oggi_Variant_A` è la reference canonica della route `/app/doctor/today`;
Variant B resta una composizione alternativa della stessa pagina e non genera un
secondo runtime mode. Encounter e dossier restano legati all'accesso clinico
autorizzato; osservazioni/assertion riusano i controller esistenti; report draft,
finalizzazione e amendment mantengono ETag, versioni immutabili e assenza di
autosave/browser persistence. Nessun dato clinico o capability viene dedotto dai
mockup.

Screenshot before/mockup/after HQ e responsive sono in
[evidence F41](evidence/f41-doctor.md); decisione in
[ADR-029](adr/ADR-029-doctor-workspace-composition.md).
