# ADR-044 — Reception: rettifica di un check-in registrato per errore (C03.1, F10)

- **Stato:** ACCETTATA per C03.1 dopo revisione specialistica (clinical safety: APPROVE WITH CHANGES R1–R11; security:
  APPROVE WITH CHANGES R1–R7). Tutte le modifiche richieste sono incorporate sotto. La modifica dell'invariante
  «un Encounter per appuntamento» è registrata tra le decisioni di prodotto C03.1 per la conferma dell'utente.
- **Origine:** decisione dell'utente su C03-F10 (2026-12-06): procedura amministrativa di rettifica del check-in, distinta
  dall'invalidazione clinica; ADR-043 D2 lasciava la scelta all'utente.
- **Vincoli dell'utente:** solo Reception autorizzata; Encounter ancora `PLANNED`; nessuna attività clinica avviata; nessuna
  registrazione clinica o documento incompatibile; motivo obbligatorio; verifica dell'identità dell'appuntamento; ritorno a
  `BOOKED`; slot ancora occupato; revoca delle sole relazioni e autorizzazioni derivate dal check-in; storico integro; audit
  dedicato; nuovo check-in senza duplicare o riattivare impropriamente Encounter e relazioni; nessun uso dell'endpoint di
  invalidazione clinica; compatibilità con ADR-037 e ADR-043.
- **Non obiettivi:** nessuna nuova permission; nessuna regola clinica nuova; nessuna modifica all'invalidazione del Doctor
  (ADR-037 D1 resta valida); nessuna modifica delle viste di tracciabilità (registro accessi del Paziente, audit).

## Fatti del modello (verificati sul codice)

- Il check-in (`clinical/service.py` `check_in`) crea un Encounter `PLANNED` con un partecipante `RESPONSIBLE_DOCTOR`, revoca
  la `PRE_VISIT` (motivo `CHECKED_IN`) e crea una relazione `ACTIVE_CARE` (`source=ENCOUNTER`, `encounter_id`, `valid_until`
  nullo); porta l'appuntamento a `CHECKED_IN` (versione +1, storico `CHECKED_IN`, audit `PATIENT_CHECKED_IN`,
  `ENCOUNTER_CREATED`).
- L'occupazione della risorsa resta attiva per `BOOKED`, `CHECKED_IN`, `FULFILLED`: `CHECKED_IN→BOOKED` non libera lo slot.
- Su un Encounter `PLANNED` non è possibile alcuna scrittura clinica legata all'Encounter: osservazioni, allergie, terapie,
  problemi richiedono `IN_PROGRESS`; referti e documenti richiedono `IN_PROGRESS` o `COMPLETED`. È possibile solo
  l'assegnazione di un infermiere da parte del Doctor.
- L'`ACTIVE_CARE` del check-in concede però `dossier.read` a livello di paziente: durante la finestra il medico responsabile
  può leggere il dossier e scrivere o emendare referti su **altri** Encounter `COMPLETED` dello stesso paziente
  (`report_context.py:35-40,55`).
- La `PRE_VISIT` vale fino a `starts_at + 15 min` (soglia di no-show) e il vincolo `ck_care_relationships_range` impone
  `valid_from < valid_until`.
- Ordine dei lock dei comandi clinici: Encounter, poi Appointment. I comandi che bloccano solo l'appuntamento non bloccano
  l'Encounter.

## Decisione

**D1 — Comando.** `POST /appointments/{id}/check-in-rectification`
- corpo `{reason_code, patient_public_id}`; `If-Match` dell'appuntamento obbligatorio (versione + stato rendono un replay
  412/409: nessun `Idempotency-Key`);
- `reason_code` da elenco chiuso (422 altrimenti, mai testo libero, audit-policy): `WRONG_APPOINTMENT_SELECTED`,
  `WRONG_PATIENT_IDENTIFIED`, `PATIENT_NOT_PRESENT`, `DUPLICATE_ARRIVAL_REGISTRATION`;
- solo ruolo attivo `RECEPTION` con `appointment.check_in` (permission esistente, solo Reception); organizzazione e sede
  verificate **prima** di qualsiasi altra lettura (fuori perimetro: 404, anche con `patient_public_id` errato);
- `patient_public_id` è un **vincolo di destinazione** (protegge da schermata obsoleta o clic sulla riga sbagliata), non
  una verifica d'identità: se non coincide → 409 senza effetti. La verifica d'identità resta dell'operatore nell'interfaccia
  (D8). Il valore non entra nei metadati di audit.

**D2 — Precondizioni** (una qualsiasi violata: `409 INVALID_STATE_TRANSITION`, nessun effetto), verificate **dopo** i lock:
1. appuntamento `CHECKED_IN`, versione uguale a `If-Match` (altrimenti 412);
2. stesso giorno locale Europe/Rome dell'inizio della visita (un secondo check-in è comunque ammesso solo quel giorno,
   ADR-043 D1; nei giorni successivi resta il percorso del Doctor, ADR-037);
3. esattamente un Encounter non `CANCELLED` dell'appuntamento, `PLANNED`, `started_at` nullo, versione 1;
4. nessun partecipante `NURSE`, attivo o concluso;
5. nessuna riga in `observations`, `allergies`, `medication_statements`, `problems`, `reports`, `document_links` collegata
   all'Encounter (difesa in profondità; anche trigger DB, D6);
6. nessun referto del paziente (qualsiasi Encounter) creato o modificato dal momento del check-in (`reports.patient_id`,
   `updated_at >= encounters.created_at`): un'attività clinica resa possibile dal check-in blocca la rettifica (revisione
   clinica R2; criterio conservativo: un falso positivo lascia solo il percorso del Doctor); con lo stesso criterio, nessun
   documento clinico creato dal momento del check-in e collegato a un Encounter o a una ReportVersion del paziente (un
   caricamento non modifica `reports.updated_at`; revisione clinica CS-F1);
7. nessuna altra relazione `ACTIVE` legata all'appuntamento oltre a quelle del check-in (altrimenti il vincolo
   `uq_care_relationships_live_appointment_scope` genererebbe un 500).

Le letture del dossier durante la finestra **non** bloccano la rettifica: sono auditate, attribuibili e visibili al Paziente
nel registro accessi (domanda aperta all'utente se debbano essere segnalate).

**D3 — Effetti** (una transazione; lock Encounter → Appointment; ricerche senza lock solo per id, righe ricaricate con
`populate_existing`):
- Encounter → nuovo stato terminale `CANCELLED` (FHIR: «terminato prima di iniziare»), `cancelled_at`,
  `cancellation_reason_code`, versione +1; partecipanti attivi `ENDED`. Le colonne di `ENTERED_IN_ERROR` non sono riusate;
- relazioni: revoca delle sole righe `ACTIVE` con `encounter_id` dell'Encounter e `source=ENCOUNTER` (motivo
  `CHECK_IN_RECTIFIED`);
- `PRE_VISIT` ricreata **solo se** `now < starts_at + 15 min`, con `valid_until = starts_at + 15 min` (mai estesa). Dopo la
  soglia nessuna `PRE_VISIT`: l'appuntamento `BOOKED` è idoneo al no-show o a un nuovo check-in nello stesso giorno;
- appuntamento `CHECKED_IN → BOOKED`, versione +1; storico `CHECK_IN_RECTIFIED` con motivo e istantanee prima/dopo; slot
  invariato;
- audit `APPOINTMENT_CHECK_IN_RECTIFIED` (Appointment) ed `ENCOUNTER_CANCELLED` (Encounter), più quelli già esistenti delle
  relazioni; nessun evento Outbox, nessuna notifica;
- la risposta è il DTO staff dell'appuntamento con il nuovo ETag; nessun dato o ETag dell'Encounter.

**D4 — Nuovo check-in.** Ammesso con le regole di ADR-043 D1. Il check-in cerca un Encounter **non** `CANCELLED`; ne crea
uno nuovo `PLANNED` e una nuova `ACTIVE_CARE`; l'Encounter `CANCELLED` resta come storico. Indice unico parziale (un solo
Encounter non `CANCELLED` per appuntamento) come presidio. Ritardo (dettaglio e agenda) dall'ultimo evento `CHECKED_IN` per
`sequence`.

**D5 — Contenimento del nuovo stato.** Filtro esplicito `status <> 'CANCELLED'` nella risoluzione del contesto referti/
documenti, nella visibilità Doctor e Nurse e negli elenchi clinici; un Encounter `CANCELLED` non deriva
`clinical_access_invalidated` né MB-03. **Non** filtrati: registro accessi del Paziente (`privacy/service.py`) e perimetro
audit (`audit/scope.py`): le letture fatte durante il check-in errato restano visibili. Un Doctor con una schermata aperta
riceve 404 (`RESOURCE_NOT_FOUND`) con `ACCESS_DENIED` auditato sulla lettura; l'interfaccia mostra «Questo accesso non è più
disponibile» e toglie dallo schermo i dati del paziente (revisione clinica R9/CS-F3).

**D6 — Migrazione 0024.** `ck_encounters_status` + `CANCELLED`; colonne `cancelled_at`, `cancellation_reason_code` con vincolo
di coerenza; `uq_encounters_appointment` → indice unico parziale `WHERE status <> 'CANCELLED'`;
`ck_appointment_history_event` + `CHECK_IN_RECTIFIED`; trigger che rifiuta il passaggio a `CANCELLED` da uno stato diverso da
`PLANNED`, con `started_at`, o con referti o righe cliniche collegate. Downgrade rifiutato se esistono Encounter `CANCELLED` o
eventi `CHECK_IN_RECTIFIED`.

**D7 — Dopo la rettifica.** L'appuntamento è un normale `BOOKED`: annullamento, spostamento e no-show seguono le regole
esistenti. Questo non equivale all'alternativa respinta «annullamento eccezionale del check-in»: lo storico conserva due
passi distinti e attribuiti (rettifica con motivo, poi il comando successivo con il suo motivo), e lo slot si libera solo
con un annullamento esplicito.

**D8 — Interfaccia.** Prima della conferma il dialogo mostra nome e cognome, data di nascita, orario, professionista,
prestazione, ora del check-in e le conseguenze (il medico perde l'accesso derivato dal check-in, lo slot resta occupato,
l'appuntamento torna «Prenotato», idoneo all'assenza se oltre i 15 minuti); motivo da elenco chiuso; azione distinta e non
predefinita.

## Alternative considerate

| Alternativa | Problema |
|---|---|
| Riutilizzare lo stesso Encounter `PLANNED` al nuovo check-in | Encounter «sospeso» su un appuntamento `BOOKED`; riattivazione di partecipanti e relazioni, esclusa dall'utente; il professionista può cambiare con uno spostamento |
| Cancellare l'Encounter `PLANNED` | Perdita di storia (audit `ENCOUNTER_CREATED` orfano); ADR-037 non cancella mai righe cliniche |
| Portare l'Encounter in `ENTERED_IN_ERROR` | È l'invalidazione clinica (ADR-037): deriverebbe `clinical_access_invalidated` e MB-03 e userebbe la semantica riservata al Doctor |
| Annullamento eccezionale (`CHECKED_IN→CANCELLED`) | Non scelto dall'utente: libererebbe lo slot e chiuderebbe la visita in un solo passo |

## Limiti noti

- La finestra tra check-in e rettifica concede al medico responsabile la lettura del dossier: è auditata e resta visibile.
- Una scrittura di referto su un altro Encounter in corso **nello stesso istante** della rettifica (transazioni concorrenti
  in READ COMMITTED) può non essere vista dalla precondizione 6; il referto resta comunque attribuito e auditato.
- Preesistente: un Encounter mai avviato mantiene un'`ACTIVE_CARE` senza scadenza finché non interviene il Doctor (R11).

## Concorrenza (test a due transazioni)

Rettifica contro: avvio della visita, invalidazione del Doctor e assegnazione infermiere (in entrambi gli ordini), seconda
rettifica, annullamento e nuovo check-in. Atteso: una sola delle due operazioni riesce; l'altra riceve 409/412 o 404, senza
stati misti. Spostamento, assenza e chiusura amministrativa contro la rettifica non hanno un test di corsa dedicato
(revisione indipendente C031-R6): passano dallo stesso lock della riga Appointment e dal controllo di versione `If-Match`,
ma la prova resta nel backlog (C031-BL-R6).
