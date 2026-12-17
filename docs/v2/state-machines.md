# State machines

**CURRENT POST-RC1 IMPLEMENTATION:** [ADR-021](adr/ADR-021-single-role-account-contexts.md), F30.

## Assegnazione operativa — implementata F30

| Transizione | Actor/precondition | Effetto atomico | Accesso |
|---|---|---|---|
| provisioning → unica corrente | flow autorizzato, contesto/e-mail unique | UserRole scoped + User/invito/audit | niente Session prima di login |
| corrente → storica + nuova corrente | amministratore, motivo, target/scope e concurrency | chiusura precedente, nuova riga, revoca tutte Session, audit | nuovo login |
| account/assignment inutilizzabile | status/Clock/Role | deny e revoca secondo Identity | nessun fallback |

Nessuna transizione utente di scelta/switch o conversione fra contesti. Patient
redemption con e-mail di QUALSIASI User esistente fallisce senza auto-link.
Stato User, PatientAccountLink e corrente/validità UserRole distinti; schema F30.

Ogni transizione non elencata è vietata con `INVALID_STATE_TRANSITION`. `Clock`, principal, active role, `If-Match` e policy vengono rivalutati nella transaction.

## User

```mermaid
stateDiagram-v2
  [*] --> INVITED: account e invito creati
  INVITED --> ACTIVE: invito valido + password
  INVITED --> DISABLED: revoca provisioning
  ACTIVE --> LOCKED: lock esplicito security/admin
  LOCKED --> ACTIVE: unlock autorizzato
  ACTIVE --> SUSPENDED: sospensione amministrativa
  LOCKED --> SUSPENDED: sospensione amministrativa
  SUSPENDED --> ACTIVE: riattivazione autorizzata
  SUSPENDED --> DISABLED: disabilitazione
  ACTIVE --> DISABLED: disabilitazione
  LOCKED --> DISABLED: disabilitazione
  DISABLED --> INVITED: nuovo invito se mai attivato
  DISABLED --> ACTIVE: riattivazione se hash esistente
```

| Transizione | Actor | Precondition | Side effect | Audit | Async effect |
|---|---|---|---|---|---|
| create→INVITED | bootstrap SysAdmin CLI F2; futuri command admin autorizzati | normalized_email unique; Role eleggibile | UserRole, Invitation | `USER_CREATED`, `INVITATION_CREATED` atomici | IdentityDelivery, non Outbox prodotto |
| INVITED→ACTIVE | destinatario token | token valido, password policy; hash iniziale NULL | hash Argon2id impostato, token used, credential version; nessuna Session | `INVITATION_USED`, `USER_ACTIVATED` | no Outbox prodotto |
| ACTIVE→LOCKED | SysAdmin/security flow autorizzato (da F3) | decisione esplicita, non soglia automatica login | revoca sessioni | `USER_LOCKED` | no |
| LOCKED→ACTIVE | SysAdmin/security flow (da F3) | verifica completata | stato ripristinato; throttle indipendente | `USER_UNLOCKED` | no |
| ACTIVE/LOCKED→SUSPENDED | SysAdmin | reason amministrativo | revoca sessioni | `USER_SUSPENDED` | no |
| SUSPENDED→ACTIVE | SysAdmin | reason e ruoli validi | nessun ripristino sessioni | `USER_REENABLED` | no |
| *→DISABLED | SysAdmin | reason | revoca sessioni/role usability | `USER_DISABLED` | no |
| DISABLED→INVITED | SysAdmin (da F3) | account mai attivato, hash NULL, reason | nuova Invitation; nessuna Session | `USER_REENABLED`, `INVITATION_CREATED` | IdentityDelivery |
| DISABLED→ACTIVE | SysAdmin (da F3) | hash non-NULL da precedente activation, reason e ruoli validi | nessun ripristino sessioni | `USER_REENABLED` | no |

## Appointment

```mermaid
stateDiagram-v2
  [*] --> BOOKED: booking
  BOOKED --> CHECKED_IN: check-in
  BOOKED --> CANCELLED: cancel
  BOOKED --> NO_SHOW: conferma no-show
  CHECKED_IN --> FULFILLED: Encounter COMPLETED
  CHECKED_IN --> BOOKED: rettifica check-in Reception (ADR-044)
  CHECKED_IN --> CANCELLED: Encounter PLANNED ENTERED_IN_ERROR (mai avviato, ADR-037)
```

| Transizione | Actor | Precondition | Side effect atomico | Audit | Outbox Core |
|---|---|---|---|---|---|
| create `BOOKED` | Patient/Reception | slot rivalidato, qualification, idempotency | occupancy, history, PRE_VISIT | `APPOINTMENT_CREATED` | `APPOINTMENT_BOOKED` |
| BOOKED→CHECKED_IN | Reception | giorno locale della visita (Europe/Rome) e paziente ACTIVE (ADR-043 D1); no-show/cancel non confermato | Encounter PLANNED, ACTIVE_CARE, history; late derivato se >+10m | `PATIENT_CHECKED_IN` | no |
| BOOKED→CANCELLED | Patient/Reception | patient ≥24h; Reception reason | occupancy inactive, PRE_VISIT revoked, history | `APPOINTMENT_CANCELLED` | `APPOINTMENT_CANCELLED` |
| CHECKED_IN→CANCELLED (Reception eccezionale) | **non implementato e respinto** (ADR-043 D2, ADR-044 alternative): l'utente ha scelto la rettifica del check-in | — | — | — | — |
| CHECKED_IN→BOOKED, rettifica check-in | Reception con `appointment.check_in` (ADR-044) | `If-Match`; motivo da elenco chiuso; `patient_public_id` coincidente; stesso giorno locale; Encounter PLANNED mai avviato, mai un infermiere, nessuna riga clinica; nessun referto del paziente dal check-in; nessun documento collegato all'Encounter o a una versione di referto del paziente dal check-in (CS-F1, ADR-044 D2.6); solo relazioni del check-in attive | Encounter CANCELLED, partecipanti ENDED, ACTIVE_CARE del check-in revocata (`CHECK_IN_RECTIFIED`), PRE_VISIT ricreata solo prima di `starts_at+15m`, version++, history `CHECK_IN_RECTIFIED`; occupancy invariata (slot occupato) | `APPOINTMENT_CHECK_IN_RECTIFIED`, `ENCOUNTER_CANCELLED` | no |
| CHECKED_IN→CANCELLED | sistema dentro Encounter ENTERED_IN_ERROR del Doctor responsabile (ADR-037) | solo Encounter PLANNED (prestazione mai avviata) | history con reason dell'invalidazione (nascosta nelle viste Patient/Reception); occupancy inattiva come ogni annullamento | `ENCOUNTER_ENTERED_IN_ERROR` + `APPOINTMENT_CANCELLED` (reason amministrativa `ENCOUNTER_ENTERED_IN_ERROR`, C05.1 ARC-15c) | `APPOINTMENT_CANCELLED`, recipient scope `PATIENT` (C05.1 §7, decisione utente; payload senza motivo clinico; il Doctor autore non è notificato) |
| CHECKED_IN (invariato), chiusura amministrativa | Reception (ADR-043 D3) | Encounter ENTERED_IN_ERROR dopo l'avvio, nessuna chiusura precedente, reason + If-Match | version++, history `ADMINISTRATIVELY_CLOSED`; stato e occupazione invariati (nessuno slot riaperto); DTO derivato `administratively_closed_at` | `APPOINTMENT_ADMINISTRATIVELY_CLOSED` | no |
| CHECKED_IN (invariato) | Encounter IN_PROGRESS ENTERED_IN_ERROR (ADR-037) | prestazione già avviata: non è un annullamento | nessun cambio di stato, occupancy attiva (nessuna nuova disponibilità), history invariata; DTO derivato `clinical_access_invalidated=true` per Reception/Patient | `ENCOUNTER_ENTERED_IN_ERROR` | no |
| BOOKED→NO_SHOW | Reception | `now >= starts_at+15m`, manual confirm | occupancy inactive, relationship revoked, history | `NO_SHOW_MARKED` | no Core |
| CHECKED_IN→FULFILLED | sistema dentro complete Encounter | Encounter IN_PROGRESS valido | history, occupancy resta active come uso storico, FOLLOW_UP | evento Appointment derivato dentro `ENCOUNTER_COMPLETED` | no |

Reschedule non è uno stato: solo BOOKED→BOOKED con version++, history before/after, nuova occupancy e AuditEvent/OutboxEvent `APPOINTMENT_RESCHEDULED`. Dopo l'orario di inizio (C03.1 F15) serve un motivo dedicato a elenco chiuso; nessuna transizione automatica a `NO_SHOW`. `late` è derivato dal check-in e non persistito come stato.

## Encounter

```mermaid
stateDiagram-v2
  [*] --> PLANNED: Appointment CHECKED_IN
  PLANNED --> IN_PROGRESS: start
  PLANNED --> ENTERED_IN_ERROR: invalidazione
  PLANNED --> CANCELLED: rettifica check-in Reception (ADR-044)
  IN_PROGRESS --> COMPLETED: complete
  IN_PROGRESS --> ENTERED_IN_ERROR: invalidazione motivata
```

| Transizione | Actor | Precondition | Side effect atomico | Audit | Outbox |
|---|---|---|---|---|---|
| create PLANNED | sistema/check-in Reception | Appointment BOOKED | link appointment unico tra gli Encounter non `CANCELLED` (ADR-044 D4), participant Doctor, ACTIVE_CARE | `ENCOUNTER_CREATED` | no |
| PLANNED→IN_PROGRESS | Doctor responsabile; Nurse con assegnazione ACTIVE sull'accesso (l'abilitazione esplicita è l'assegnazione stessa, qualsiasi `task_scope`; C06.1 PD-06, nessuna nuova autorizzazione) | assegnazione, relationship efficace del medico responsabile con professionista attivo, verificate con lock nella stessa transazione (C06.1) | `started_at`, version++, history | `ENCOUNTER_STARTED` | no |
| IN_PROGRESS→COMPLETED | Doctor responsabile | dati obbligatori, nessun conflitto version | `completed_at`, Appointment FULFILLED, FOLLOW_UP | `ENCOUNTER_COMPLETED` | no |
| PLANNED→CANCELLED (terminale) | sistema dentro la rettifica del check-in della Reception (ADR-044), mai il Doctor | Encounter PLANNED, `started_at` nullo, nessun partecipante NURSE, nessuna riga clinica, referto o documento (controllo di servizio + trigger `encounter_cancellation_guard`) | `cancelled_at`, `cancellation_reason_code`, version++; non deriva `clinical_access_invalidated` né MB-03; escluso dalle letture cliniche, non dal registro accessi del Paziente né dall'audit | `ENCOUNTER_CANCELLED` | no |
| PLANNED/IN_PROGRESS→ENTERED_IN_ERROR | solo Doctor responsabile con relazione efficace (ADR-037); Nurse e Health Manager esclusi | reason, nessun report FINAL/AMENDED (controllo di servizio `INVALID_STATE_TRANSITION` + trigger) | participant ACTIVE→ENDED, relationship revoked; Appointment CANCELLED solo se l'Encounter non era avviato, altrimenti resta CHECKED_IN con flag derivato; bozze conservate e non modificabili; dati clinici conservati ma esclusi dalle proiezioni correnti | `ENCOUNTER_ENTERED_IN_ERROR` | no |

Il Core crea Encounter esclusivamente da Appointment e `appointment_id` è `NOT NULL`; dalla migration 0024 (ADR-044) l'unicità vale per l'Encounter **vivo** (indice unico parziale `status <> 'CANCELLED'`): una rettifica conserva l'Encounter `CANCELLED` come storico e un nuovo check-in crea un nuovo Encounter, senza riattivare il precedente. Una futura estensione walk-in potrà rendere `appointment_id` nullable soltanto tramite migration e contratto futuri espliciti. `COMPLETED` non torna in progress: correzioni sono nuovi record/amendment con provenance.

## Report

```mermaid
stateDiagram-v2
  [*] --> DRAFT: create
  DRAFT --> FINAL: finalize v1
  FINAL --> AMENDED: finalize nuova versione
  AMENDED --> AMENDED: finalize ulteriore versione
  DRAFT --> ENTERED_IN_ERROR: invalidate
  FINAL --> ENTERED_IN_ERROR: invalidate con reason
  AMENDED --> ENTERED_IN_ERROR: invalidate con reason
```

| Transizione | Actor | Precondition | Side effect atomico | Audit | Outbox Core |
|---|---|---|---|---|---|
| create DRAFT | Doctor dell'Encounter | Encounter IN_PROGRESS/COMPLETED, relationship | Report + draft version, version=1 | `REPORT_DRAFT_CREATED` | no |
| DRAFT→FINAL | Doctor autore/qualificato | contenuto valido, If-Match | versione immutable FINAL, `finalized_at` | `REPORT_FINALIZED` | `REPORT_FINALIZED` |
| FINAL/AMENDED→AMENDED | Doctor autorizzato | reason e base version | nuova ReportVersion, precedente intatta | `REPORT_AMENDED` | `REPORT_AMENDED` |
| *→ENTERED_IN_ERROR | Doctor + governance policy | reason; non cancellazione fisica | stato aggregate invalidato, versioni e current_version preservati | `REPORT_ENTERED_IN_ERROR` | nessun evento prodotto Core aggiuntivo |

`Report.status` è l'unica fonte dello stato corrente dell'aggregate e `current_version_id` punta alla versione clinicamente corrente quando esiste. La ReportVersion `DRAFT` è modificabile con `If-Match`; `FINAL` è la prima versione finalizzata immutabile; `AMENDED` è ogni nuova versione corretta immutabile che lascia intatte le precedenti. Il passaggio a `ENTERED_IN_ERROR` non crea un falso body o marker version: preserva tutte le versioni e l'ultimo riferimento per storico/audit, ma impedisce di presentarlo al Patient come referto clinicamente valido o corrente. La UI mostra l'invalidazione; l'accesso staff autorizzato allo storico resta auditable.

## Lifecycle ausiliari

Practitioner e StaffMember (R01-B): `ACTIVE→INACTIVE→ARCHIVED`; `INACTIVE→ACTIVE` con attivazione esplicita; il ripristino è `ARCHIVED→INACTIVE`. `ACTIVE→ARCHIVED` non è ammesso (`409 INVALID_STATE_TRANSITION`). La disattivazione richiede un motivo in elenco e i conteggi confermati dall'anteprima ([contratto](api-contracts.md#r01--integrità-di-governance-e-perimetro-di-sede)). Nessuna transizione annulla, riassegna o riattiva appuntamenti, visite, relazioni o assegnazioni.

Invitation e PasswordResetToken: `ISSUED→USED` oppure `ISSUED→EXPIRED/REVOKED`; nessun riuso. Lookup digest e `SELECT ... FOR UPDATE` precedono la transizione condizionale: due redemption concorrenti hanno un solo vincitore. Un recovery reissue revoca il reset `ISSUED` precedente; il bootstrap reissue revoca l'Invitation live e conserva lo stesso User `INVITED`. Token e audit vengono committati prima della delivery. Activation imposta password e User ACTIVE ma non crea Session; reset incrementa credential version, revoca Session e non crea una nuova Session.

PatientAccountLink (FASE 8, non FASE 2): `PENDING→ACTIVE→REVOKED`. `PENDING` può avere `user_id=NULL` e non concede accesso; l'attivazione collega lo User e consuma l'Invitation nella stessa transaction; `ACTIVE→REVOKED` revoca le sessioni pertinenti e conserva il record storico. `REVOKED` non torna `PENDING`: una nuova attivazione per lo stesso Patient crea un nuovo link `PENDING`, protetto dagli indici unique parziali sui link live/attivi.

Document: `PENDING_UPLOAD→AVAILABLE→QUARANTINED/ARCHIVED`; solo `AVAILABLE` è scaricabile secondo kind/policy. OutboxEvent: `PENDING→PROCESSING→PROCESSED`, con ritorno a PENDING su lease scaduto e `DEAD_LETTER` dopo soglia; la deduplica impedisce notifiche duplicate.

## C08 — precisazioni

- Practitioner e StaffMember: `ARCHIVED→INACTIVE` e `INACTIVE→ACTIVE` richiedono un motivo in elenco (Q02) e sono due comandi distinti. La riattivazione non riattiva relazioni, appuntamenti o assegnazioni.
- StaffMember con ruolo corrente NURSE o con un'attività infermieristica attiva: la disattivazione richiede anteprima e conteggi confermati (Q08).
- User: `LOCKED→ACTIVE` è registrato come `USER_UNLOCKED`, distinto da `USER_REENABLED`. La disabilitazione revoca gli inviti ancora aperti.
- **Divergenza nota, non modificata:** nel codice `DISABLED` non ha transizioni in uscita, mentre la tabella User prevede `DISABLED→INVITED` e `DISABLED→ACTIVE`. La scelta è una decisione di prodotto aperta.
