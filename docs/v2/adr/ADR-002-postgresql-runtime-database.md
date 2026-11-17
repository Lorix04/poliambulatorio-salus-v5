# ADR-002 — PostgreSQL runtime database

**Status:** Accepted — 2026-08-22

## Context

SQLite V1 usa `create_all`, timestamp naive e controlli overlap applicativi. V2 richiede concorrenza, exclusion constraint, locking, migration e audit privilege.

## Decision

PostgreSQL 17.x con estensione `btree_gist` è l'unico database runtime V2 in dev/test/demo/prod-like. Il runtime usa Python 3.12.x, SQLAlchemy 2.0.x e psycopg 3.x; Alembic resta sulla linea compatibile con SQLAlchemy 2.0. Test di integrazione critici usano PostgreSQL reale ephemeral. SQLite V1 resta solo fonte read-only di una futura importazione.

## Rationale

PostgreSQL fornisce `timestamptz`, GiST/exclusion constraint, transactional DDL/locking, ruoli/grant e comportamento coerente tra ambienti.

## Consequences

Serve servizio PostgreSQL, migration discipline, backup/restore e pool monitoring. Test SQLite non provano semantica runtime. `create_all` è vietato nell'avvio V2. Le patch esatte sono pin/lock di FASE 1 e release evidence; major/minor restano congelati.

## Alternatives considered/rejected

- Conservare SQLite: rifiutato per concorrenza e vincoli richiesti.
- Supportare entrambi: rifiutato per doppia semantica e costo test.
- Database distribuito: rifiutato per scope e operations.
