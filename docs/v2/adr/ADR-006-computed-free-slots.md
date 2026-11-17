# ADR-006 — Computed free slots

**Status:** Accepted — 2026-08-22

## Context

Persistire ogni slot libero crea grandi quantità di stato derivato e rischio di stale data quando cambiano disponibilità, blocchi o booking.

## Decision

Persistire template, eccezioni, chiusure, blocchi e appointment; non persistire Slot. Il backend genera candidati a step 15 minuti, applica service/buffer/qualification/resource/time filters, li mostra e li rivalida integralmente nella transaction di booking.

## Rationale

Una sola fonte di verità evita sincronizzazioni e permette horizon/DST deterministici.

## Consequences

Availability è computation/query da indicizzare e misurare. Uno slot mostrato può diventare indisponibile e produrre 409. Il client non può considerare il token una reservation.

## Alternatives considered/rejected

- Tabella Slot pre-generata: rifiutata per stale state/cleanup.
- Calcolo client-side: rifiutato per sicurezza e race.
- Hold implicito alla visualizzazione: rifiutato; non richiesto nel Core.
