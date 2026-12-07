# ADR-045 — Notifiche in-app per la Reception (C03.1, F26)

- **Stato:** ACCETTATA per C03.1 dopo revisione di sicurezza del progetto (APPROVE WITH CHANGES; N1 bloccante, N2, N3
  incorporati; N4 accettato come BY DESIGN, sotto).
- **Origine:** requisito C03.1 §4 dell'utente: notifiche Reception reali per prenotazione, annullamento e spostamento fatti
  dal Patient e per l'invalidazione clinica che richiede una chiusura amministrativa (ADR-043 D3).
- **Estende:** ADR-014 e [outbox-policy.md](../outbox-policy.md). La lista dei codici Outbox Core resta esaustiva e acquista
  un solo codice nuovo, `APPOINTMENT_CLOSURE_REQUIRED`, e un ambito di destinatari nuovo, `RECEPTION`.
- **Non obiettivi:** nessuna permission nuova (la lettura resta `notification.read`); nessuna e-mail o SMS; nessuna
  informazione clinica; nessuna notifica di chiusure fatte in automatico (le chiusure restano manuali, ADR-043).

## Decisioni

**D1 — Eventi e produttori.**
- Prenotazione, spostamento e annullamento: quando l'attore è il Patient (ruolo attivo `PATIENT`) il comando aggiunge,
  nella stessa transazione, un secondo evento dello stesso tipo e della stessa versione con `recipient_scope=RECEPTION`.
  L'evento `PATIENT_AND_STAFF` già esistente resta invariato.
- Le azioni della Reception non producono eventi `RECEPTION`: chi agisce non riceve notifiche del proprio gesto.
- Invalidazione clinica di una visita avviata (ADR-037, appuntamento che resta `CHECKED_IN`): evento
  `APPOINTMENT_CLOSURE_REQUIRED`, ambito `RECEPTION`. Se la visita non era avviata (appuntamento `CANCELLED`) non c'è
  nulla da chiudere e non si produce alcun evento.
- La rettifica del check-in (ADR-044) non produce eventi.

**D2 — Destinatari (revisione N1, N2).** Il worker distingue prima l'ambito:
- l'ambito `RECEPTION` raggiunge solo utenti Reception, mai il Patient né il Practitioner;
- i destinatari si calcolano quando l'evento viene elaborato, non quando viene prodotto. Un utente riceve la notifica se
  rispetta il predicato di validità del ruolo di `AuthorizationService` (ruolo corrente e attivo, ruolo di catalogo attivo,
  finestra `valid_from`/`valid_until`). Deve inoltre avere un account `ACTIVE`, la stessa organizzazione
  dell'appuntamento e un'assegnazione valida per tutta l'organizzazione o per la sede dell'appuntamento;
- un ruolo revocato tra produzione ed elaborazione non riceve nulla.

**D3 — Contenuto (revisione N3).** Testi fissi amministrativi, senza identità del paziente, prestazione, medico o motivo:

| Tipo | Titolo | Messaggio |
|---|---|---|
| `APPOINTMENT_BOOKED` | Prenotazione dal portale | Un paziente ha prenotato una visita dal portale. |
| `APPOINTMENT_CANCELLED` | Disdetta dal portale | Un paziente ha annullato una visita dal portale. |
| `APPOINTMENT_RESCHEDULED` | Spostamento dal portale | Un paziente ha spostato una visita dal portale. |
| `APPOINTMENT_CLOSURE_REQUIRED` | Visita da chiudere | Una visita avviata richiede la chiusura amministrativa. |

Il collegamento è il solo identificativo pubblico dell'appuntamento. Aprirlo passa dall'autorizzazione ordinaria del
dettaglio: fuori ambito la risposta è 404.

**D4 — Chiusura già avvenuta (revisione N3).** Se l'evento `APPOINTMENT_CLOSURE_REQUIRED` arriva al worker dopo che la
chiusura amministrativa è già stata registrata, o se l'appuntamento non è più `CHECKED_IN`, l'evento viene marcato
`PROCESSED` senza creare notifiche.

**D5 — Idempotenza e ripetizione.** Valgono le regole esistenti:
- unique logico dell'Outbox (che include `recipient_scope`);
- unique di consegna `(source_event_public_id, recipient_user_id, notification_type)`;
- ripetizione con backoff e `DEAD_LETTER` dopo 10 tentativi;
- ordinamento per versione dell'aggregate.

**D6 — Contatore delle non lette.** Il badge della Reception si aggiorna:
- al caricamento di ogni pagina;
- dopo una lettura;
- ogni 60 secondi, solo se la scheda è visibile, con una richiesta `page_size=1`;
- subito, quando la scheda torna visibile.

Il timer si ferma alla navigazione (segnale della rotta). Non c'è push. Lo stesso aggiornamento periodico vale per il badge
di Doctor e Nurse nella testata staff e per la home del Patient (stessa funzione `notificationButton`, `showCount`): sono
letture in background come per la Reception (revisione indipendente C031-R5).

Gli aggiornamenti periodici e al ritorno sulla scheda sono letture in background: inviano `X-Salus-Background: 1` e il server
non prolunga la scadenza per inattività della sessione (revisione di sicurezza SEC-C031-01; senza questa regola la sessione di
una postazione lasciata aperta non scadrebbe mai fino al limite assoluto). L'intestazione può solo accorciare la sessione del
chiamante, mai allungarla; le letture fatte dall'utente prolungano la sessione come prima.

**D7 — Schema.** La migrazione `20261206_0024` estende i quattro CHECK interessati:
- tipo Outbox;
- tipo coerente con l'aggregate;
- `recipient_scope`;
- tipo di notifica.

Il downgrade si rifiuta se esistono eventi `RECEPTION`, eventi di chiusura o notifiche di chiusura.

## N4 — Notifiche conservate dopo un cambio di ruolo o di sede (BY DESIGN)

La casella è legata all'utente (`recipient_user_id`). Dopo un cambio di ruolo o di sede le notifiche già consegnate restano
visibili al destinatario. Non portano dati clinici né identificativi del paziente: solo testo fisso e l'identificativo
pubblico della visita. Aprire il collegamento passa dal controllo ordinario: fuori ambito si ottiene 404, e il diniego è
gestito come ogni accesso fuori ambito. Filtrare la casella per tipo e ruolo corrente resta un'opzione futura, senza
requisito determinato.

## Conseguenze e limiti

- Il volume è limitato dagli slot prenotabili e dalla finestra di 24 ore per le modifiche del Patient.
- Le notifiche non sostituiscono l'agenda: la coda «da chiudere» resta derivata dal server (S6).
- Verifica: `tests_v2/test_c031_reception_notifications.py` (14 test), mutanti F26-M1…M7;
  `tests_v2/frontend_c031_reception.test.mjs` (badge); QA reale Patient → worker → Reception (C03.1 §13).
