# ADR-008 — Deterministic first-available algorithm

**Status:** Accepted — 2026-08-22

## Context

Senza ordinamento completo, il “primo disponibile” varia con query plan/ordine fisico DB e rende booking/test non riproducibili.

## Decision

Dopo tutti i filtri di validità e disponibilità, ordinare combinazioni esattamente per `starts_at ASC`, `practitioner.public_id ASC`, `room.public_id ASC` e scegliere la prima. Tutti i tie-break sono espliciti nell'algoritmo/query.

## Rationale

Stesso snapshot e Clock producono la stessa risposta; UUID pubblici offrono tie-break stabile senza esporre PK.

## Consequences

La preferenza non rappresenta qualità/fairness clinica. Cambiare ordine è decisione di prodotto e richiede ADR/test. Gli indici devono sostenere la query.

## Alternatives considered/rejected

- Ordine DB implicito/casuale: rifiutato.
- Round-robin/load balancing: Advanced, richiede stato/fairness policy.
- Room scelta prima del practitioner: rifiutata rispetto alla baseline approvata.
