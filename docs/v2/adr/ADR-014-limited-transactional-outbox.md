# ADR-014 — Limited Transactional Outbox

**Status:** Accepted — 2026-08-22

## Context

Notifiche/invii non devono avvenire dopo rollback né bloccare la transaction. Usare Outbox per ogni evento aggiungerebbe complessità e consistenza eventuale non necessaria.

## Decision

Outbox di prodotto Core solo per `APPOINTMENT_BOOKED`, `APPOINTMENT_RESCHEDULED`, `APPOINTMENT_CANCELLED`, `REPORT_FINALIZED` e `REPORT_AMENDED`, tutti materializzati come Notification `IN_APP`. History, AuditEvent, ReportVersion, stato, audit export, purge e incident workflow restano fuori. Invitation/reset usano `IdentityDelivery`: InMemory test, LocalFile development/demo privato e adapter production-capable obbligatorio in production_like. Non sono Notification di prodotto e non devono transitare dall'Outbox Core.

## Rationale

Risolve il dual-write nei soli confini esterni mantenendo consistenza forte per evidenze business.

## Consequences

API può committare anche se notification è in ritardo; operations monitora lag quando il worker esiste. Payload minimizzato/versionato. Ogni producer/consumer ha test rollback/crash/retry. Il Core non implementa purge automatico Outbox/Notification; il riferimento origine Notification è uno snapshot/public event ID non distruttivo.

## Alternatives considered/rejected

- Chiamata side effect inline: rifiutata per rollback/latency.
- Event sourcing/tutto Outbox: rifiutato per scope/consistenza eventuale.
- Job senza record transactionale: rifiutato per perdita eventi.
