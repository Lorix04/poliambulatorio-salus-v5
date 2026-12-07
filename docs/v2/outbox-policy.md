# Transactional Outbox policy

## Confine Core

Outbox è usato solo per side effect asincroni che possono avvenire dopo il commit:

| Codice Outbox Core | Consumer Core | Risultato |
|---|---|---|
| `APPOINTMENT_BOOKED` | notification worker | notifica in-app a Patient e staff pertinente |
| `APPOINTMENT_RESCHEDULED` | notification worker | notifica in-app con orario/servizio non clinico |
| `APPOINTMENT_CANCELLED` | notification worker | notifica in-app |
| `APPOINTMENT_CLOSURE_REQUIRED` | notification worker | notifica in-app alla Reception della sede: visita avviata e invalidata da chiudere (ADR-045) |
| `REPORT_FINALIZED` | notification worker | notifica in-app Patient “referto disponibile” |
| `REPORT_AMENDED` | notification worker | notifica in-app Patient “referto aggiornato” |

Questa lista è esaustiva per le Notification di prodotto Core. AuditEvent, AppointmentHistory, ReportVersion, stato business, audit export, purge generico e security incident workflow restano fuori. E-mail/SMS di prodotto sono ADVANCED.

Invitation e PasswordReset appartengono a Identity e usano un'interfaccia separata `IdentityDelivery`; per demo/test il sink controllato rende il token raw disponibile soltanto al test harness o operatore autorizzato. Token raw non sono in DB, Outbox o log. `IdentityDelivery` non è obbligata a usare l'Outbox Core.

## Scrittura e payload

Il command inserisce OutboxEvent nella stessa transaction dell'aggregate. Payload versionato contiene event ID/type, aggregate type/public ID/version, occurred_at, recipient public IDs o dati minimi per ricalcolarli; non contiene corpo clinico, token in chiaro, document bytes o PII non necessaria. Unique `(aggregate_type, aggregate_public_id, aggregate_version, event_type, recipient_scope)` impedisce produzione duplicata.

## Worker

Il worker usa polling con `FOR UPDATE SKIP LOCKED`, lease `processing_until`, batch limit e backoff con jitter. Stati: PENDING, PROCESSING, PROCESSED, DEAD_LETTER. Un lease scaduto rende l'evento nuovamente eleggibile. Ogni handler è idempotente.

Per notifiche, unique `(source_event_public_id, recipient_user_id, notification_type)` rende il retry innocuo. Il worker marca PROCESSED nella stessa transaction che crea Notification. Notification conserva uno snapshot/public event ID dell'origine e non richiede una FK distruttiva verso una riga Outbox mantenuta indefinitamente.

## Failure semantics

- rollback business: nessun OutboxEvent visibile, nessun side effect;
- crash dopo business commit: evento PENDING, worker recupera;
- crash dopo Notification insert ma prima ack: unique dedupe, retry non duplica;
- payload permanentemente invalido: DEAD_LETTER dopo 10 tentativi, alert e remediation manuale; non rollback del business già committato;
- ordering: per aggregate si elabora `aggregate_version` crescente; eventi di aggregate diversi possono essere paralleli.

Lag, tentativi, dead letter e throughput sono metriche operative senza payload. Readiness non fallisce per un singolo retry, ma diventa degradata oltre le soglie in [operations-plan.md](operations-plan.md).

Il Core non implementa purge automatico di OutboxEvent o Notification. Una futura retention deve prima definire riferimenti non distruttivi, policy privacy e test di deduplica/restore.

La revision F12 `20260913_0011` materializza questa policy. Il codice applicativo
produce gli eventi soltanto tramite `ProductOutbox`; una CHECK DB limita tipo e
chiavi payload. Il worker è separatamente invocabile, ordina il claim per
`created_at,id`, impedisce il sorpasso di versioni precedenti dello stesso
aggregate e usa transazioni indipendenti per ogni delivery. I messaggi IN_APP
sono template non clinici; i destinatari sono ricalcolati dal binding Patient
attivo e, per Appointment, dallo StaffMember collegato al Practitioner.

C03.1 ([ADR-045](adr/ADR-045-reception-notifications.md)): `recipient_scope` vale `PATIENT`, `PATIENT_AND_STAFF` o
`RECEPTION`. Gli eventi `RECEPTION` nascono solo da azioni del Patient (prenotazione, spostamento, annullamento) e
dall'invalidazione di una visita avviata. Il worker li consegna solo alla Reception della stessa organizzazione e sede (o
senza sede), con ruolo valido e account attivo al momento dell'elaborazione, mai al Patient o al Practitioner.
