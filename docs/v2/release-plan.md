# Release plan

## Stato F33

Baseline verificata: `v2` e `v2.0.0-rc1` puntano entrambi a
`0aeb4184ba0da1168fd257899702b75219a7886e`.
La proposta di tag riportata sotto è evidenza storica F28: il tag ora esiste.
F29 congela solo documentazione; F30–F32 implementano il modello single-role e
il redesign. Il self-audit F33 del 2026-09-20 è PASS: responsive/accessibilità,
full regression, migration, backup/restore, performance, supply chain e fresh
clone sono registrati in [evidence F33](evidence/f33-final-validation.md).
`v2.0.0-rc2` resta soltanto candidata: final release gate indipendente,
integrazione e tag richiedono autorizzazioni successive. I risultati F23–F28
restano **HISTORICAL RC1** e non provano il target F30–F33.

## Versioning e artifact

Release SemVer dell'applicazione e API path `/api/v2`. Artifact immutabile identifica commit, dependency lock, SBOM release evidence, image digest, OpenAPI hash e Alembic head. Database e document backup manifest ricevono release/backup ID. Non si ricostruisce un artifact dopo approvazione.

FASE 22 produce come artifact non sensibili `sbom.cdx.json`,
`release-metadata.json` e una copia dell'OpenAPI canonica. I metadata registrano
commit, Python effettivo, image PostgreSQL, Alembic head e SHA-256 degli
artifact; non includono DSN, secret, path storage o dati demo/clinici.

FASE 28 congela soltanto la proposta `v2.0.0-rc1` e la relativa evidence. La
creazione del tag richiede una successiva autorizzazione esplicita; il passaggio
del Core Freeze o il merge nel branch `v2` non costituiscono tale autorizzazione.

La release evidence registra Python 3.12 patch, PostgreSQL 17 patch, `btree_gist`, SQLAlchemy 2.0 patch, psycopg 3 patch, Alembic e la combinazione FastAPI/Pydantic effettivamente usati. Major/minor rispettano la support matrix; si adotta l'ultima patch security/bugfix validata della linea.

## Definition of Release Ready

- tutte le fasi Core autorizzate Done e traceability senza requisito Core `BLOCKED`;
- CI main/release verde, zero vulnerability critica non risolta;
- migration classificata/testata, backup e restore drill passati;
- authorization/contract/concurrency/idempotency/E2E/accessibility/performance passati;
- UAT firmata e risk/waiver documentati;
- runbook deploy/rollback/on-call, release note e support matrix pronti;
- dataset demo sintetico e guard non-production verificati;
- MFA obbligatoria e verificata per SYSADMIN, HEALTH_MANAGER, DOCTOR, NURSE, RECEPTION e AUDITOR, con decisione documentata per PATIENT ([ADR-040](adr/ADR-040-mfa-and-adaptive-authentication-requirement.md), fase C02);
- requisito «nessun blocco di altri utenti provocabile da terzi» non più PARTIAL (ADR-039, ADR-040).

## Promozione

1. tag release candidate e distribuzione staging dell'artifact;
2. migration rehearsal, performance, UAT e restore;
3. go/no-go con Product, Engineering, Security/Privacy, Operations;
4. backup production verificato e maintenance/compatibility gate;
5. migration job, readiness, smoke read-only e mutativo controllato;
6. apertura traffico progressiva, monitoraggio intensivo 60 minuti;
7. firma evidence e tag release; nessun merge/push automatico da agenti.

## Rollback

Si applica [rollback-plan.md](rollback-plan.md). Error budget iniziale: qualsiasi accesso clinico indebito, corruzione/perdita dati, doppio booking o document mismatch determina stop/containment immediato. 5xx >2% per 5 minuti o readiness failure avvia rollback evaluation. Outbox lag senza perdita può essere recuperato forward.

## Fresh clone

Un reviewer su macchina/runner pulito deve poter: clonare, configurare variabili example non segrete, avviare PostgreSQL/storage/API/worker/frontend, migrare da zero, caricare solo dataset demo V2 sicuro, eseguire test e smoke seguendo il [fresh-clone runbook](operations-plan.md#fresh-clone-runbook-core). Nessuna dipendenza da file locali, chat o database V1.
