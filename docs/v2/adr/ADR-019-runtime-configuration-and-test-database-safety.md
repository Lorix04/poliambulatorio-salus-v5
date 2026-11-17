# ADR-019 — Runtime configuration and test database safety

**Status:** Accepted — 2026-08-24

## Context

La FASE 1 deve sostituire la configurazione SQLite hard-coded della V1 senza poter scegliere implicitamente ambiente o database. Un default di ambiente, un fallback SQLite o un guard test basato su un solo flag potrebbe causare migration o fixture contro il database sbagliato.

## Decision

La configurazione V2 è tipizzata tramite `pydantic-settings` o equivalente. `APP_ENV` e `DATABASE_URL` sono obbligatorie e senza default; `ORGANIZATION_TIMEZONE` ha default Core `Europe/Rome`.

`APP_ENV` ammette esattamente `development`, `test`, `demo`, `production_like`; `production` non è un valore Core. `DATABASE_URL` usa esclusivamente lo schema applicativo `postgresql+psycopg://USER:PASSWORD@HOST:PORT/DATABASE`. SQLite resta solo fonte legacy read-only.

Process environment prevale sul `.env` locale. `.env` è consentito come convenienza in development/test/demo, non è versionato e non può selezionare `production_like`; quest'ultimo usa process environment/secret injection. `.env.example` è versionato senza secret.

APP_ENV/DSN/timezone vengono validati prima di Engine, Session factory o server. Missing/invalid produce fail-fast senza fallback. Gli errori non riportano password o DSN completa.

I test DB mutativi sono abilitati soltanto se tutte le condizioni sono vere:

```text
APP_ENV == test
SALUS_TEST_DATABASE == 1
DATABASE_URL usa PostgreSQL + psycopg
dbname è `salus_test` oppure `salus_test_<suffix>` conforme alla grammatica sicura
```

L'acknowledgement accetta soltanto la stringa `1`, non `true`, `yes` o `on`. Il nome test deve corrispondere a `^salus_test(?:_[a-z0-9]+(?:_[a-z0-9]+)*)?$`; `salus_testproduction` e `salus_test-demo` sono quindi rifiutati. Ogni mismatch rifiuta prima della factory Engine, di ogni connessione, migration, schema setup o fixture. Il bootstrap applicativo e la factory Engine applicano entrambi la stessa policy fail-closed. Convenzioni database: `salus_dev`, `salus_test`/`salus_test_<suffix>`, `salus_demo`, `salus_production_like`; credenziali e host non sono hard-coded.

## Rationale

L'assenza di default rende esplicito il target; la DSN chiusa mantiene una sola semantica runtime; guard ridondanti su ambiente, acknowledgement, driver e nome riducono il rischio di scritture distruttive. La precedenza permette sviluppo locale senza trasferire `.env` o secret nel repository o in production-like.

## Consequences

FASE 1 deve implementare e testare parsing, precedenza, redazione e tutte le negative case definite in `test-plan.md`. `/ready` da FASE 1 verifica configurazione valida, PostgreSQL raggiungibile e Alembic head, senza anticipare storage o worker. La `.venv` V1 Python 3.11.9 non viene riutilizzata implicitamente: l'implementazione usa un ambiente Python 3.12 compatibile. La disponibilità locale di PostgreSQL/Docker resta prerequisito operativo, non modifica questa decisione.

## Alternatives considered/rejected

- Default `development`: rifiutato perché nasconde un ambiente mancante.
- DSN SQLite nei test: rifiutata perché non prova la semantica PostgreSQL e rischia il database V1.
- Solo `SALUS_TEST_DATABASE=1`: rifiutato perché un flag isolato non identifica con sicurezza ambiente, driver e database.
- `.env` in `production_like`: rifiutato per dipendenza da file locale e gestione secret non controllata.
