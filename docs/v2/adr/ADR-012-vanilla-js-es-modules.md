# ADR-012 — Vanilla JS ES Modules

**Status:** Accepted — 2026-08-22

## Context

Il frontend V1 è Vanilla JS responsive/accessibile ma concentrato in script globali. La V2 necessita session state, route, ruoli e client coerente.

## Decision

Mantenere Vanilla JS/Bootstrap/Chart.js e introdurre ES Modules progressivamente: router, API client, auth/session, store, pages, components, accessibility e utils. Migrare una vertical slice alla volta con test di caratterizzazione e adapter temporanei.

## Rationale

Preserva investimento/UI V1, limita scope tesi e migliora modularità senza dipendenza framework.

## Consequences

Servono disciplina sugli import, cleanup page e test browser. Nessun dato clinico persistente nel browser e nessuna capability UI è security boundary. Il refactor completo non precede i flussi.

## Alternatives considered/rejected

- Framework SPA: rifiutato per costo/mega-refactor non necessario.
- Conservare tutti i globali: rifiutato per race/stato crescente.
- Riscrittura totale: rifiutata per regressione e scope.
