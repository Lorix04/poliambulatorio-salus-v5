# ADR-017 — Optimistic versioning

**Status:** Accepted — 2026-08-22

## Context

Più operatori possono modificare Appointment, Encounter e Report draft; last-write-wins perderebbe decisioni e history.

## Decision

Aggregate mutabili critici hanno `version bigint` incrementale. API restituisce ETag e richiede `If-Match` sulle mutation concorrenti. Update include versione nel predicate; zero row produce `CONCURRENT_MODIFICATION`. FSM/lock/DB constraint restano separati.

## Rationale

Rileva stale update con protocollo standard e consente refresh/decisione esplicita.

## Consequences

Client deve conservare ETag e gestire 409; ogni successful command incrementa una volta. Final Report resta immutable anziché versionato in-place. Bulk update bypass è vietato.

## Alternatives considered/rejected

- Last-write-wins: rifiutato per perdita dati.
- Lock pessimista durante interazione UI: rifiutato per lock lunghi.
- Timestamp `updated_at` come versione: rifiutato per precisione/ambiguità.
