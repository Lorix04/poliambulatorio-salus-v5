# ADR-035 — Manual Role Review Gate

**Status:** Accepted — F47
**Date:** 2026-09-22

## Context

F30 congela il modello single-current-role e F39–F45 rendono visibili sette workspace
distinti. Le suite backend/frontend verificano permission, 403/404, field projection e
routing, mentre F46 protegge il raster approvato. Rimane però un rischio di integrazione:
un ruolo può apparire corretto nei test isolati ma esporre nel browser reale una voce,
una deep-link o un dato non previsto quando sessione, API, shell e routing operano insieme.

OWASP WSTG raccomanda di identificare/documentare i ruoli, tentare l'accesso alle
funzioni di altri ruoli e provare escalation orizzontale/verticale. Il progetto richiede
quindi un gate umano esplicito prima del release decision, senza trasformare un agente o
uno screenshot harness in una falsa attestazione manuale.

## Decision

F47 introduce un manifest versionato e un runner fail-closed:

- `tests_v2/f47_role_review_manifest.json` definisce i sette ruoli canonici, account
  context, login, landing, tutte le route protette, forced-browsing representative,
  boundary sensibile e 4 check obbligatori per ruolo;
- `tests_v2/run_f47_manual_role_review.py --init-review` genera un template PENDING;
- il runner verifica che manifest e router/Identity non siano driftati;
- la review finale deve essere eseguita su `compose.v2.yml` live con dati sintetici;
- ogni check richiede evidence nominata e non vuota; il report finale ne calcola SHA-256;
- ogni check deve essere PASS; zero Severity 1/2 può restare OPEN;
- la review è legata al SHA-256 del manifest corrente;
- il PASS richiede l'acknowledgement esplicito `F47_MANUAL_ROLE_REVIEWED` e
  `human_confirmation: true`.

Il runner non automatizza click o verdict e non crea evidence fittizia. F47 è dunque
un gate manuale verificabile, non una seconda suite E2E mascherata.

La UI/backend di produzione non viene modificata da F47. F46 viene rieseguito prima e
dopo l'introduzione del gate per dimostrare assenza di drift visuale.

## Consequences

### Positive

- copertura manuale esplicita di PATIENT, RECEPTION, DOCTOR, NURSE, HEALTH_MANAGER,
  AUDITOR e SYSADMIN;
- forced browsing e boundary sensibili diventano parte del release evidence;
- template generato non può essere scambiato per una review completata;
- evidence legate a manifest/commit/ambiente e checksumate;
- nessun secret o dato reale necessario;
- nessun allargamento di capability per facilitare il test.

### Trade-offs

- richiede un operatore umano e uno stack Docker live;
- F47 non può essere dichiarato PASS in un ambiente che non dispone del runtime release;
- la review richiede account sintetici distinti e preparazione degli scope clinici;
- SHA-256 protegge l'integrità dei file ma non sostituisce una firma digitale del reviewer.

## Rejected alternatives

- **Automatizzare il verdict:** rifiutato; i test automatici già esistono e non
  sostituiscono l'ispezione manuale richiesta.
- **Solo checklist Markdown:** rifiutata; non garantisce completezza, binding al manifest
  o presenza delle evidence.
- **Una sola review SysAdmin/Patient:** rifiutata; i cinque ruoli Staff intermedi hanno
  boundary distinti e sono proprio il rischio che F47 deve rendere visibile.
- **Usare fixture statiche come prova finale:** rifiutato; F47 richiede sessioni/API
  reali su runtime Docker Compose.
