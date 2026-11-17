# ADR-015 — Core in-app notifications

**Status:** Accepted — 2026-08-22

## Context

Il Core deve comunicare booking e disponibilità referto senza dipendere da provider esterni o trattare e-mail/SMS come requisito tesi.

## Decision

Implementare inbox Notification in-app per Appointment BOOKED/RESCHEDULED/CANCELLED e Report FINAL/AMENDED. OutboxEvent genera una notification per recipient/type con unique dedupe. Il testo è non clinico e punta a resource public ID autorizzato.

## Rationale

Fornisce un flusso completo, testabile e locale, mantenendo provider esterni Advanced.

## Consequences

La notification non concede accesso: aprirla rivaluta authorization. Read/archive ha version. Delivery lag è monitorato; retry non duplica.

## Alternatives considered/rejected

- E-mail/SMS Core: rifiutati per provider, privacy e affidabilità extra.
- Nessuna notification: rifiutata perché report/appointment UX incompleta.
- Contenuto clinico nel messaggio: rifiutato per minimizzazione.
