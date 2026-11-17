# ADR-001 — Modular Monolith

**Status:** Accepted — 2026-08-22

## Context

V1 è un singolo FastAPI con router, servizi e ORM parzialmente separati. V2 aggiunge identity, scheduling, clinical, report, audit e worker, ma il team/progetto di tesi non richiede deploy indipendenti.

## Decision

Usare un Modular Monolith con moduli e dipendenze definiti in [architecture.md](../architecture.md). Business logic vive in domain/application handler, fuori dai router. Un Unit of Work PostgreSQL è il confine di ogni command; moduli collaborano tramite contratti/porte in-process e non interrogano ORM altrui.

## Rationale

Mantiene transazioni atomiche per booking/encounter/report/audit, riduce complessità operativa e rende espliciti i confini senza costi di rete/distributed consistency.

## Consequences

Un deployable può contenere API e worker process separati; un solo database resta condiviso con ownership logica. Test architetturali devono prevenire cicli/import vietati. Scaling indipendente per modulo non è Core.

## Alternatives considered/rejected

- Monolite senza confini: rifiutato per accoppiamento V1 e policy non testabili.
- Microservizi: rifiutati per transazioni distribuite, operations e scope non necessari.
- Plugin dinamici: rifiutati; nessun requisito di terze parti Core.
