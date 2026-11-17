# ADR-016 — Synchronous AuditEvent persistence

**Status:** Accepted — 2026-08-22

## Context

Un audit asincrono può mancare se il worker/evento fallisce o può esistere per un business rollback; le letture cliniche devono essere tracciate prima della disclosure.

## Decision

FASE 2 crea la foundation `AuditEvent` minimale persistente e write-only necessaria agli eventi Identity. Il contratto field-by-field autorevole è in [audit-policy.md](../audit-policy.md): PK bigint/public UUID, `occurred_at`, `event_code` varchar, outcome checked, FK interne nullable `actor_user_id`/`actor_session_id` con `RESTRICT`, snapshot ruolo/target, request ID, source IP hash, JSONB allowlisted e schema version. Ogni evento obbligatorio è nella stessa transaction della mutation e il fallimento insert causa rollback. Il runtime può INSERT e soltanto l'eventuale SELECT interno minimo, ma non UPDATE/DELETE/TRUNCATE e non riceve una API di lettura generale. FASE 12 estende la tabella/servizio con query Auditor, reporting, lifecycle hardening e analytics; non ricrea AuditEvent.

Per le future letture sensibili, persistere l'evento sincronicamente prima di restituire/streammare. Audit usa il catalogo canonico, allowlist metadata e nessun corpo clinico/token. Una query audit può generare un singolo evento di consultazione, mai un evento per riga, evitando ricorsione. Nel Core non esiste purge automatico AuditEvent e Audit non usa Outbox.

## Rationale

Allinea evidence a ciò che è realmente committed/disclosed e semplifica la prova di completezza applicativa.

## Consequences

Audit failure rende il command/read sensibile non disponibile; performance DB include audit. Una futura retention deployment/privacy richiede decisione e ruolo separato. Outbox non è usato per Audit.

## Alternatives considered/rejected

- Audit via Outbox/log: rifiutato per gap/alterabilità.
- Audit best-effort: rifiutato per compliance.
- Copiare request/response: rifiutato per leakage e minimizzazione.
