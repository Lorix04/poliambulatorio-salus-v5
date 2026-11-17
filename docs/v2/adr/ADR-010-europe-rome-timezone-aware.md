# ADR-010 — Europe/Rome e timestamp timezone-aware

**Status:** Accepted — 2026-08-22

## Context

V1 normalizza input a datetime naive e chiama l'orologio direttamente. Scheduling sanitario richiede confini, DST e test riproducibili.

## Decision

Il dominio usa Clock/SystemClock/FrozenClock. Istanti sono aware e persistiti PostgreSQL `timestamptz` UTC; timezone organizzativa `Europe/Rome`. Gap DST è invalido, fold richiede offset/disambiguazione. Date/time ricorrenti restano civili fino all'espansione.

## Rationale

Separa istante assoluto da presentazione locale ed elimina dipendenza dall'orologio browser/processo nei test.

## Consequences

Ogni API time usa RFC3339 aware; conversioni legacy richiedono remediation DST. Availability può produrre due candidati offset-distinti nel fold. Servono test di mezzanotte, fine mese, fine anno, gap/fold e occupancy oltre mezzanotte.

## Alternatives considered/rejected

- Datetime naive/local DB: rifiutato per ambiguità.
- Tutto UTC anche per ricorrenze: rifiutato perché un ambulatorio segue ora civile locale.
- Timezone client come autorità: rifiutata.
