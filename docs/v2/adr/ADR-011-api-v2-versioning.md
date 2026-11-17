# ADR-011 — `/api/v2` versioning

**Status:** Accepted — 2026-08-22

## Context

V1 espone route root, ID interni, list unbounded e errori FastAPI `detail`. V2 introduce identità, stati e field response incompatibili.

## Decision

Tutti i nuovi endpoint sono sotto `/api/v2`; usano public UUID, error envelope, pagination default 25/max100, timestamp aware, response model per ruolo e contract OpenAPI. V1 non viene mutata in-place durante sviluppo V2.

## Rationale

Una boundary esplicita evita compatibilità accidentale e rende test/deprecation misurabili.

## Consequences

Frontend V2 migra endpoint per vertical slice. Cambi incompatibili richiedono nuova versione o piano; OpenAPI diff è gate CI. Endpoint non possono restituire `{"detail":...}`.

## Alternatives considered/rejected

- Sostituire route V1: rifiutato perché baseline immutabile.
- Version header-only: rifiutato per diagnosi/hosting più opachi.
- API non versionata: rifiutata.
