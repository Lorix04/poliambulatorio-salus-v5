# FASE 31 — Salus frontend redesign core

Data gate: 2026-09-19. Branch: `feat/v2-31-ui-core`. Baseline `v2`:
`bc2713a0d188c2a18ad889c5cc47aa5be041499a`.

## Stato dopo gate indipendente

**PASS — APPROVATA PER L’INTEGRAZIONE.** Il
[gate indipendente](f31-independent-final-gate.md) conferma 0 BLOCKER e 0 MAJOR
dopo la risoluzione dei finding su paginazione e azioni appuntamento. I risultati
seguenti restano evidenza della campagna originale e del successivo hardening.

## Risultato storico del self-audit

**PASS con gap contrattuale delimitato.** Il runtime frontend V2 implementa il
design system Salus, routing SPA, componenti globali e i flussi Authentication,
Reception e Patient Portal previsti da F31. Non implementa Doctor, Nurse,
Auditor, Health Manager o l'applicazione Administration; non modifica backend,
schema, migrazioni, OpenAPI, dipendenze o database.

## Superfici implementate

- tre accessi distinti e activation/recovery/reset contestuali, senza scelta o
  cambio ruolo;
- StaffShell Reception con header 64 px, ruolo passivo, sidebar 240 px e
  off-canvas; PatientShell con navigazione semplice;
- router con deep link, history/back, guardia UX derivata dal ruolo server,
  focus del contenuto e abort delle richieste al cambio route;
- Card, DataTable/card responsive, SummaryList, form/error summary, Alert,
  StatusBadge, Modal, Drawer notifiche, Pagination primitive, Skeleton,
  EmptyState e ServiceError;
- Reception: agenda oggi/completa, ricerca/dettaglio paziente, contatti,
  invito/revoca portale, booking condiviso, dettaglio/check-in e notifiche;
- Patient: home composta da API own, appuntamenti/dettaglio/cancellazione,
  booking own, referti/dettaglio/download, profilo e privacy/access-log own.

La UI mostra solo campi presenti nei DTO. Timeline, waitlist, bulk notification,
impostazioni account e contatori non autorevoli dei visual non sono inventati.
Administration conferma soltanto il contesto autenticato e non contiene
navigazione o body clinici.

## Lifecycle, sicurezza e accessibilità baseline

CSRF resta solo in memoria, cookie sessione resta HttpOnly e nessun dato viene
salvato in storage browser. Il client applica timeout 15 secondi e AbortSignal di
route. ETag/If-Match sono preservati; il booking riusa la stessa Idempotency-Key
dopo un errore e la azzera dopo commit o nuova selezione. Capability UI sono
affordance; authorization server-side resta il confine.

Il baseline include skip link, landmark e heading, focus visibile, target 44 px,
error summary focalizzabile, stati testuali non color-only, dialog/drawer con
close ed Escape, reduced motion, off-canvas e reflow senza overflow documento.
Il collaudo esteso WCAG 2.2 AA, contrasto e visual regression resta F33.

## GAP-02 delimitato

`GET /auth/session` espone e-mail, ruolo e capability, ma non
`organization_public_id`; `POST /patients` lo richiede. Reception non ha
`organization.read` e non può ricavarlo da un catalogo autorizzato. F31 quindi
non mostra un campo UUID: disabilita la creazione e spiega che manca il contesto,
mentre ricerca, dettaglio e aggiornamento restano disponibili. F32 deve definire
una proiezione minima dello scope corrente o un input server-derived. Il problema
non richiede una nuova decisione di principio e non autorizza un ampliamento di
capability.

## Verifiche

| Gate | Risultato |
|---|---|
| Sintassi moduli ES | PASS |
| Frontend V2 Node | PASS — 32 test |
| Backend V2 PostgreSQL | PASS — 428 test coperti: 426 verdi nella campagna unica; i 2 fallimenti descritti sotto corretti e riverificati con toolchain bloccata |
| Backend V1 protetto | PASS — 37 test tramite `scripts/run_v1_tests_safely.py` |
| Frontend V1 Node | PASS — 112 test |
| Browser F31 | PASS — auth, Reception today/booking, Patient home/booking/report; 390×844, 768×1024, 1440×900 senza overflow documento |
| OpenAPI | PASS — export con toolchain bloccata, diff vuoto |
| Dependency/lock | PASS — `pip check` nell'immagine bloccata; requirements invariati |
| Python compile / JS syntax | PASS |
| Diff, secret e artifact scan | PASS — nessun ZIP/PNG/mockup aggiunto |
| V1 SQLite, backup e seed | PASS — SHA-256 invariati |

La campagna backend completa è stata eseguita una sola volta. Ha prodotto 426
PASS e due failure di integrazione frontend/toolchain: il test deployment cercava
form statici F30 dopo il passaggio a form ES Modules; il test OpenAPI usava la
`.venv-v2` locale con drift già documentato in F30. Il primo test è stato adeguato
al submit JS con `preventDefault`; entrambi i casi sono poi passati insieme
(`2 passed`) nell'immagine bloccata `salus-v2-app:rc1-eval`. La suite completa
non è stata ripetuta, secondo il vincolo di una sola campagna.

Hash finali protetti:

- SQLite: `24E8E695B9463EE08349CAEDA2EC98C4FC38EF9D4DF7DD2ADD7FD5F453624811`;
- backup: `E717762CEC07E7001AD9EE8B0D579ACF830C5B98B14AF57D49B6964E18F2CF35`;
- `seed.py`: `4268462A2F7FC84EAEC8DC727EC480E3DBB588ECD6D008E7B8B465DB0AC6032B`.

## Self-audit

Rimossi/corretti prima del gate: loop di landing per ruoli Staff F32, anteprima
globale delle notifiche troppo estesa, raw event code nell'access-log Patient,
report non finali nella lista Patient, key idempotente instabile, menu/drawer
senza Escape e booking senza “prima disponibilità”. Nessun BLOCKER o MAJOR
residuo nello scope F31. GAP-02 resta un limite contrattuale esplicito, non un
bypass o una decisione architetturale irrisolta.

I visual sono stati letti dal pacchetto esterno; ZIP e immagini non sono stati
aggiunti al repository. `99_Obsolete_Do_Not_Use` non è stato usato.
