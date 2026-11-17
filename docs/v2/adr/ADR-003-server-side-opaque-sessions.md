# ADR-003 — Server-side opaque sessions

**Stato post-RC1:** parzialmente superseded da
[ADR-021](ADR-021-single-role-account-contexts.md). Il testo originale seguente è
**HISTORICAL RC1** per multi-role, scelta/switch, trasferimento sessione e timeout
da ruoli alternativi: non è norma futura. Sessioni opache, password, cookie,
CSRF, Origin, throttle e audit restano validi come confermati da ADR-021.
Motivazione ed evidence originali sono preservate.

**Status:** Accepted — 2026-08-22

## Context

V1 non ha autenticazione. V2 deve revocare sessioni, cambiare active role e non affidarsi a privilegi codificati dal client.

## Decision

Usare un raw token URL-safe da 32 byte CSPRNG in cookie HttpOnly/SameSite Lax/Path `/`, Domain omesso; nel DB conservare solo `SHA-256(raw)` come `BYTEA UNIQUE NOT NULL`. Development/test usano `salus_session` non-Secure; demo/production_like `__Host-salus_session` Secure. Session contiene User e un active UserRole dello stesso User. Timeout configurabili: Staff idle 30 minuti/absolute 8 ore; Patient idle 60 minuti/absolute 24 ore. Una sessione che può attivare Staff usa sempre la classe Staff; Patient vale solo per sessioni Patient-only.

Le mutazioni autenticate richiedono exact-origin e CSRF Synchronizer distinto da 32 byte, memorizzato nella Session e restituito in JSON alla SPA, mai in URL/log/cookie separato. Un cambio ruolo effettivo ruota atomicamente raw session token, token_hash e CSRF; activation/reset non creano Session. Conta come activity soltanto una richiesta API autenticata che supera i controlli dell'endpoint; health/ready/static/anonime/401/403 non estendono idle e nessun aggiornamento supera absolute expiry.

La revoca di un `PatientAccountLink ACTIVE` (FASE 8) revoca le sessioni del relativo User secondo la policy Identity, così un binding storico `REVOKED` non continua a concedere accesso.

## Rationale

Lo stato server-side permette revoca immediata, active-role coerente e policy temporale senza JWT stale o claim union.

## Consequences

Ogni richiesta richiede lookup sessione; servono cleanup, rate limit e cookie config per ambiente. Le cache non possono superare la request per autorizzazione critica.

## Alternatives considered/rejected

- JWT stateless: rifiutato per revoca/role switch complessi.
- Token in localStorage: rifiutato per rischio XSS.
- Basic auth: rifiutato per lifecycle/sessioni inadeguato.
