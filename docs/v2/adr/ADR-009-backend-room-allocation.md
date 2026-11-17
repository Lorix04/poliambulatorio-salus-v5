# ADR-009 — Backend room allocation

**Status:** Accepted — 2026-08-22

## Context

Il Patient non conosce compatibilità/capacità delle Room e una scelta client può creare conflitti o esporre dettagli operativi.

## Decision

Il backend seleziona una Room compatible/active/free in ordine `public_id ASC` durante search e rivalida al booking. Patient non invia room normalmente. Reception può fare override solo con permesso/reason, senza bypass di compatibilità o overlap, e l'azione è auditable.

## Rationale

Centralizza vincoli operativi e mantiene il booking semplice/deterministico.

## Consequences

Service deve dichiarare room type/capability; la risposta Patient non deve esporre dettagli non necessari. Override può fallire 409/422.

## Alternatives considered/rejected

- Patient sceglie Room: rifiutato per UX/security/compatibilità.
- Assegnazione casuale: rifiutata per non determinismo.
- Nessuna Room nel Core: rifiutata perché i conflitti sono requisito esplicito.
