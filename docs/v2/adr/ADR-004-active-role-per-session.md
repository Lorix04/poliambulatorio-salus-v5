# ADR-004 — Active role per session

**Status:** Superseded by [ADR-021](ADR-021-single-role-account-contexts.md) — 2026-09-17.

**HISTORICAL RC1 — NON NORMATIVE per il post-RC1.** Testo originale e alternative
allora rifiutate preservati; il contratto corrente è single-role con contesti separati.

## Context

Uno User può svolgere più funzioni. Sommare privilegi rende invisibile il contesto e può concedere accesso clinico durante attività amministrativa.

## Decision

User può avere più UserRole, ma Session conserva `user_id` e punta sempre a un solo `active_user_role_id` non-null. Una FK composta verso una chiave unique di UserRole garantisce che l'assegnazione appartenga allo stesso User; in FASE 2 `UserRole` è solo User↔Role e unique per `(user_id, role_id)`, senza Organization/Location. Lo scope arriva in FASE 4. Ogni authorization usa soltanto quel ruolo.

Login single-role crea direttamente la Session. Login multi-role senza scelta valida non crea Session/cookie e risponde 409 `ROLE_SELECTION_REQUIRED`; la seconda richiesta reinvia credenziali e UserRole, che vengono rivalidati. Non esiste ruolo default o Session senza active role. Un cambio effettivo via `POST /api/v2/auth/context` rivalida assignment e ruota session token/hash e CSRF nella stessa transaction dell'audit `ROLE_CONTEXT_CHANGED`; lo stesso ruolo è un no-op deterministico.

## Rationale

Rende il principio del minimo privilegio comprensibile, testabile e visibile all'utente.

## Consequences

La UI mostra chiaramente il contesto; alcune attività richiedono switch esplicito. Revoca del ruolo attivo interrompe la sessione o richiede nuova selezione, senza fallback privilegiato.

## Alternatives considered/rejected

- Union di tutti i ruoli: rifiutata per escalation implicita.
- Un account per ruolo: rifiutato per UX, auditing e duplicazione identità.
- Ruolo scelto solo dal client: rifiutato perché il frontend non è boundary.
