# ADR-020 — Stateful Identity Security Model

**Stato post-RC1:** parzialmente superseded da
[ADR-021](ADR-021-single-role-account-contexts.md). Il testo originale seguente è
**HISTORICAL RC1** per multi-role, scelta/switch, trasferimento sessione e timeout
da ruoli alternativi: non è norma futura. Sessioni opache, password, cookie,
CSRF, Origin, throttle e audit restano validi come confermati da ADR-021.
Motivazione ed evidence originali sono preservate.

**Status:** Accepted — 2026-08-27

## Context

ADR-003 e ADR-004 scelgono sessioni opache server-side e un solo active role, ma il preflight FASE 2 ha rilevato decisioni mancanti su password, login multi-role, rotazione, CSRF pre/post-auth, cookie, token monouso, throttle e sequenza Audit. Senza un profilo unico implementazioni diverse potrebbero creare Session senza ruolo, esporre token in URL o affidarsi soltanto a SameSite.

## Decision

FASE 2 implementa Identity stateful come definito in [identity-policy.md](../identity-policy.md):

- password 15–128 Unicode code point senza trim/normalizzazione/composition; `pwdlib[argon2]==0.3.1`, Argon2id 19456 KiB/2/1, salt 16/hash 32 e benchmark <1s;
- e-mail normalizzata da `email-validator`, poi casefold e unique;
- raw session/invitation/reset token da 32 byte CSPRNG URL-safe, solo SHA-256 in DB; Session sempre con un active UserRole;
- login multi-role in due richieste credenziali senza challenge/session intermedia; cambio ruolo effettivo ruota session token e CSRF atomici;
- cookie HttpOnly/Lax/Path `/`, Domain omesso, nome/Secure dipendenti dall'ambiente; server-side expiry autorevole;
- Synchronizer CSRF per mutazioni autenticate; endpoint anonimi JSON-only protetti da exact Origin, Referer fallback fail-closed e Fetch Metadata;
- throttle PostgreSQL 5 failure/15m su HMAC identifier+client IP con chiave dedicata, distinto dallo stato LOCKED; Audit IP usa una seconda chiave HMAC e domain separation;
- one-time token consumati con row lock; activation/reset non creano Session;
- IdentityDelivery avviene esclusivamente dopo il commit; recovery/bootstrap falliti sono reissue controllabili senza nuovo User bootstrap;
- AuditEvent Identity persistente sincrono dalla FASE 2 con schema/FK/snapshot/indici minimali congelati in audit-policy; failure fail-closed e nessun Outbox.

`TRUSTED_ORIGINS` è configurazione esplicita. IdentityDelivery ha adapter InMemory test, LocalFile development/demo e richiede adapter production-capable in production_like. I dettagli normativi e i test sono nelle policy linkate, non duplicati in codice router.

## Rationale

Lo stato server-side rende revoca e cambio contesto immediati; il digest veloce è appropriato a token ad alta entropia, mentre Argon2id protegge password a bassa entropia. Exact-origin più Synchronizer token copre sia pre-auth sia authenticated CSRF senza creare pre-session. Il secondo login multi-role mantiene Session sempre valida strutturalmente senza introdurre JWT/challenge temporanei.

## Consequences

La FASE 2 richiede tabelle Session, token, throttle e AuditEvent, configurazione origin/cookie/delivery e test PostgreSQL concorrenti. Il frontend conserva password/CSRF soltanto in memoria e non può leggere il cookie. FASE 3 aggiunge capability/admin authorization; FASE 4 Patient master/Staff/Organization; FASE 8 PatientAccountLink; FASE 9 CareRelationship; FASE 12 query Audit; FASE 18 blocklist password e hardening proxy/distribuito.

## Alternatives considered/rejected

- JWT o LoginChallenge temporaneo: rifiutati per revoca/complessità e perché non necessari.
- Session senza active role o ruolo default: rifiutati per escalation/ambiguità.
- Double-submit cookie o SameSite soltanto: rifiutati rispetto al Synchronizer server-side più Origin.
- Argon2 per session token: rifiutato perché il token CSPRNG ha entropia sufficiente e lookup deve essere indicizzabile.
- Auto-LOCKED dopo N failure: rifiutato; throttle e stato amministrativo hanno semantica diversa.
- Token in URL: rifiutato per leakage in history, log e referrer.
