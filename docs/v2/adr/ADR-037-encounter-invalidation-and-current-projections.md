# ADR-037 — Invalidazione dell'accesso clinico e proiezioni cliniche correnti

Stato: Accepted per il collaudo locale V5, 2026-11-29. Decisioni cliniche e amministrative
approvate esplicitamente dall'utente in C01.2 e C01.2 final (correzioni SEC-01, SEC-05,
DB-29, BE-02, FE-40, FE-41, FE-43).

Supersedes:
- la colonna Actor della riga `PLANNED/IN_PROGRESS→ENTERED_IN_ERROR` in `state-machines.md`
  ("Doctor responsabile + policy; manager per governance");
- l'Actor "qualified Doctor/governance" di `POST /encounters/{id}/entered-in-error`
  in `api-contracts.md`;
- in ADR-036, il ramo di governance del comando entered-in-error (il controllo di sede ora
  passa dalla visibilità del Doctor responsabile).

## Decisioni approvate dall'utente

1. **Invalidazione dell'accesso clinico.** L'invalidazione ordinaria dell'Encounter è
   riservata al Doctor responsabile, con relazione efficace e `encounter.manage`. NURSE e
   HEALTH_MANAGER ricevono `403 FORBIDDEN`, senza effetti.
2. **Bozze.** Le bozze associate a un Encounter invalidato sono conservate. Modifica
   ordinaria, finalizzazione e pubblicazione non sono possibili.
3. **Referti invalidati.**
   - Restano nello storico e sono consultabili solo dai soggetti clinici autorizzati
     (Doctor con relazione; Nurse con task CLINICAL_RECORD su Encounter attivo).
   - Nessun ruolo amministrativo (Reception, Health Manager, Auditor, SysAdmin) ne legge il
     contenuto.
   - Avvertenza approvata: «Documento invalidato. Non deve essere utilizzato per assumere
     decisioni cliniche.»
   - Nessuna rettifica e nessun caricamento di documenti, con rifiuto anche lato server
     (`409 INVALID_STATE_TRANSITION`).
4. **Nuovo referto dopo invalidazione.**
   - È consentito quando l'Encounter è valido (`IN_PROGRESS` o `COMPLETED`), il medico è
     autorizzato e la macchina a stati lo consente.
   - Il nuovo referto ha una propria identità (nuovo `public_id`, `sequence+1`, stesso
     Encounter).
   - Il referto invalidato non viene sovrascritto; il collegamento storico è l'Encounter
     più la sequenza, e l'audit resta conservato.
   - Nessuna autorizzazione è stata ampliata.
5. **Proiezioni correnti.**
   - Escludono i parametri `ENTERED_IN_ERROR`, quelli sostituiti da una correzione e quelli
     provenienti da Encounter invalidati.
   - Lo storico completo resta consultabile, con lo stato di ogni valore, incluso "Da
     accesso invalidato".
   - I dati clinici non vengono cancellati.
6. **Correzione invalidata.**
   - L'originale non viene ripristinato e la catena resta intera.
   - Se non esiste un valore corrente valido, la UI lo dichiara esplicitamente e invita a
     registrare un nuovo valore.
   - Un originale già sostituito non può essere corretto una seconda volta
     (`409 INVALID_STATE_TRANSITION`): la correzione prosegue dal membro corrente della
     catena.
7. **Allergie.**
   - Le allergie registrate in Encounter validi restano confermate e visibili.
   - Una dichiarazione di allergia (presenza o assenza) nota solo da un Encounter invalidato
     resta visibile, ma è marcata "Da verificare". Non è presentata come confermata e non
     alimenta l'allerta clinica confermata.
   - Il modello attuale ammette una sola allergia attiva codificata per paziente e codice
     (`uq_allergies_active_coded_item`) e non offre un'API di verifica. La procedura di
     verifica autorizzata è rinviata (vedi "Rinvii").
   - Le altre asserzioni (problemi, farmaci) espongono `source_encounter_invalidated` come
     informazione.
8. **Parametri preliminari.** Sono sempre distinti in modo visibile ("Preliminare").
9. **Appuntamento dopo invalidazione** (decisione C01.2 final, che sostituisce
   l'annullamento automatico).
   - **Encounter mai avviato (`PLANNED`):** l'appuntamento passa a `CANCELLED`. È il
     comportamento preesistente, un annullamento prima dell'erogazione coerente con la
     transizione documentata `CHECKED_IN→CANCELLED`.
   - **Encounter avviato (`IN_PROGRESS`):** l'appuntamento resta `CHECKED_IN`. L'occupazione
     resta attiva, quindi nessuna nuova disponibilità e nessuna doppia prenotazione, e la
     cronologia amministrativa resta invariata.
   - Il DTO espone il flag derivato `clinical_access_invalidated`, così Reception e Patient
     vedono, rispettivamente, «Accesso clinico invalidato» (staff) e «Registrazione della visita invalidata» (Patient, decisione 3 finale), mai un normale check-in. Il flag è valorizzato solo per appuntamenti `CHECKED_IN`.
   - Nessun nuovo stato è stato introdotto.
   - Distinzioni con gli altri esiti:
     - annullamento = `CANCELLED`, prima dell'erogazione;
     - no-show = `NO_SHOW`, da `BOOKED`;
     - completamento = `FULFILLED`, tramite completamento dell'Encounter;
     - interruzione della prestazione: non modellata, nessuno stato dedicato (vedi "Rinvii");
     - invalidazione dell'accesso clinico = l'Encounter passa a `ENTERED_IN_ERROR` con
       l'appuntamento come sopra.

## Decisioni tecniche conseguenti (Lead)

- **Fine partecipazioni.** I partecipanti `ACTIVE` passano a `ENDED` nella stessa
  transazione dell'invalidazione. La visibilità del NURSE (encounter, dossier, referti)
  richiede un Encounter `PLANNED` o `IN_PROGRESS`.
- **Referti `FINAL`/`AMENDED`.** Bloccano l'invalidazione nel servizio. La migrazione
  `20261129_0017` riafferma il trigger `encounter_report_guard` e chiude le partecipazioni
  rimaste `ACTIVE` su Encounter terminali.
- **Ordine dei lock.** È sempre Encounter → partecipanti, anche in `end_participation`: il
  deadlock è stato riprodotto e poi eliminato.
- **DTO delle osservazioni.** Espongono `replaces_public_id`, `superseded_by_public_id`,
  `correction_reason_code`, `encounter_invalidated` e `is_current`, con ordinamento
  deterministico (`effective_at`, `recorded_at`, `id` discendenti).
- **PATCH paziente.** È parziale. Un PATCH vuoto non modifica nulla e non incrementa la
  versione.

## Rinvii (non implementati, nessun cambio di contratto non necessario)

- **Verifica autorizzata di un'allergia "Da verificare".** Serve un'API o una transizione
  dedicata, eventualmente la revisione di `uq_allergies_active_coded_item`. Lotto successivo.
- **Interruzione della prestazione come esito distinto.** Richiederebbe un nuovo stato o
  un'azione dedicata, con impatto su agenda, reportistica e portale; non necessaria per
  questo lotto.
- **Collegamento esplicito "sostituisce" tra referti.** Oggi il legame passa da Encounter e
  sequenza; un campo dedicato richiederebbe una modifica di schema.

## Decisioni di prodotto finali (utente, C01.2 final visual & product decisions)

1. **Valore definitivo mancante.** Un valore `PRELIMINARY` non sostituisce un valore definitivo
   mancante. L'avviso «Nessun valore definitivo corrente…» resta finché non esiste un valore
   successivo `FINAL` o `CORRECTED`.
2. **Quattro stati delle allergie.**
   - Allergia confermata: `PRESENT`, attiva, da fonte valida.
   - Allergia da verificare: nota solo da un accesso invalidato.
   - Nessuna allergia nota: `KNOWN_ABSENT`, da fonte valida.
   - Informazione non disponibile: `UNKNOWN` oppure nessuna dichiarazione valida.

   "Allergia documentata" compare solo per un'allergia confermata.
3. **Testi per ruolo.**
   - Staff: «Accesso clinico invalidato».
   - Patient: «Registrazione della visita invalidata», con la spiegazione «… non costituisce
     documentazione clinica valida. Per informazioni contatta la struttura sanitaria.»
4. **Allergie per il NURSE.** Il NURSE consulta in sola lettura le allergie del paziente
   nell'assegnazione attiva. Il dossier è già limitato al paziente assegnato (SEC-04, perimetro per encounter, resta aperto per il Lotto 2): nessuna nuova capability e
   nessuna autorizzazione di conferma o invalidazione.
5. **Allegati di referti invalidati.** *(Parzialmente superato da ADR-038 §3, §4 e §6: download ordinario 409, consultazione storica esplicita, lista NURSE filtrata, dinieghi auditati.)*
   - Restano nello storico, con l'avvertenza di invalidità.
   - Sono scaricabili solo dai soggetti clinici autorizzati. Verifica con download diretto sullo
     stack QA: Doctor 200; Nurse con CLINICAL_RECORD su Encounter attivo 200; Patient 404;
     Reception 404; Health Manager, Auditor e SysAdmin 403.
   - I download riusciti sono auditati (`DOCUMENT_DOWNLOAD`); i dinieghi no (osservazione I-2).
   - Il contenuto scaricato non porta un marcatore di invalidità: l'avvertenza è nella UI.
   - MB-09 (chiusura C01.2): il NURSE con `CLINICAL_RECORD` vede, nell'attività assegnata, la
     sezione «Documenti dei referti». Per ogni referto non in bozza mostra gli allegati delle
     versioni non in bozza. I referti validi compaiono prima; quelli invalidati portano il badge
     «Invalidato», l'avvertenza approvata sopra le righe e il pulsante «Apri documento
     invalidato» collegato all'avvertenza (`aria-describedby`).
   - Nessuna nuova API o autorizzazione: la sezione usa `GET /reports?encounter_public_id`,
     `GET /reports/{id}` e `GET /documents/{id}/content`, già limitati lato server. La sezione
     non compare per `VITAL_SIGNS` (il dettaglio referto risponderebbe 404).
   - Stato cambiato dopo il caricamento: prima di aprire un allegato mostrato come valido, la UI
     rilegge lo stato dalla lista (senza corpo e senza audit). Se il referto risulta invalidato
     nel frattempo, o non è più visibile, la sezione viene ridisegnata con l'avvertenza e il
     documento non viene aperto.
   - Limiti noti:
     - il controllo avviene al clic, non in modo atomico con il download: resta una finestra di
       circa un round trip. Chiuderla richiederebbe un controllo di stato lato server nel
       download, fuori dal perimetro minimo;
     - l'apertura usa `noopener`, quindi un blocco della nuova scheda da parte del browser non è
       rilevabile dal codice.
   - Audit:
     - `REPORT_READ` (ruolo NURSE) è scritto per ogni referto non in bozza **al caricamento della
       sezione**, anche se l'infermiere non apre alcun allegato (misurato sullo stack QA);
     - ogni apertura produce `DOCUMENT_DOWNLOAD`;
     - l'invalidità resta ricavabile dallo stato terminale del referto; non è stato aggiunto un
       campo ai metadati di audit (allowlist privacy invariata);
     - una proiezione dei soli allegati, senza corpo né `REPORT_READ`, richiederebbe un nuovo
       contratto ed è fuori dal perimetro minimo.
   - Visibilità della lista: `GET /reports?encounter_public_id` non filtra `task_scope`. Un NURSE
     `VITAL_SIGNS` riceve quindi 200 con tipo, stato e data dei referti, mentre dettaglio e download
     rispondono 404 (misurato sullo stack QA). Il comportamento è preesistente e registrato in MB-14.
   - La vista Doctor del referto ha lo stesso limite di stato non aggiornato dopo il caricamento
     (preesistente): registrato in MB-15.
   - Un referto in bozza invalidato conserva versioni `DRAFT`: i suoi allegati non sono mostrati
     al NURSE (scelta prudente).
   - Nuovi caricamenti: 409.

## Attività obbligatorie registrate (rinviate alle fasi di ruolo, tracciate in `C01_2_MANDATORY_BACKLOG`)

- Procedura autorizzata di verifica delle allergie dubbie (fase Doctor).
- Gestione del conflitto 409 sullo stesso allergene (fase Doctor; contratto e messaggio dedicato).
- Percorso amministrativo conclusivo per gli appuntamenti con Encounter invalidato (fase
  Reception; oggi resta `CHECKED_IN` senza transizione terminale ed è conteggiato tra le visite
  "già gestite").
- Analisi del test F44.3 e della gestione dei fusi orari (fase SysAdmin/Administration;
  preesistente alla baseline).

## Conseguenze

- Non esiste un'invalidazione di governance ordinaria.
- I test di regressione si trovano in `tests_v2/test_c012_*.py` e in
  `tests_v2/frontend_c012_clinical_projections.test.mjs`, `frontend_c012_review_fixes.test.mjs`,
  `frontend_c012_product_decisions.test.mjs`.
- Una dichiarazione `KNOWN_ABSENT` codificata è un'assenza specifica, non un generale «Nessuna
  allergia nota».
- **Q-F05 (approvata dall'utente).** L'avviso «Nessun valore definitivo corrente…» compare
  anche quando un valore definitivo viene invalidato direttamente e resta soltanto un valore
  preliminare: qualsiasi osservazione `ENTERED_IN_ERROR` di un parametro, diretta o di
  correzione, senza un valore successivo `FINAL`/`CORRECTED`.
  - Limite noto: lo stato precedente all'invalidazione non è persistito, quindi anche un
    preliminare invalidato produce l'avviso (scelta prudente).
  - Test: `frontend_c012_product_decisions.test.mjs` (Q-F05).
- **Allegati invalidati consultati dal NURSE (MB-09).** *(Download diretto e limiti D1/D4: superati da ADR-038 §4.)* Accesso server-side invariato: dettaglio
  referto e download 200 solo con CLINICAL_RECORD su Encounter attivo; 404 per VITAL_SIGNS, nurse
  non assegnato, altra sede o organizzazione, partecipazione terminata (la lista: vedi MB-14). L'interfaccia NURSE mostra l'avvertenza
  approvata prima dell'apertura. Test: `frontend_c012_mb09_nurse_documents.test.mjs`,
  `test_c012_nurse_invalidated_attachments.py`.
