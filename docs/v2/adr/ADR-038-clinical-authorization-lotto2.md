# ADR-038 — Autorizzazioni cliniche del Lotto 2: bozze, perimetro Nurse, lista referti, allegati invalidati

- **Stato:** accettato per il Lotto 2 (baseline locale `3fc743f`). Il commit del Lotto 2 richiede un'approvazione separata.
- **Contesto:**
  - finding SEC-02 e SEC-04 (C01.1), MB-14 e MB-15 (C01.2), isolamento multisede F-A;
  - regole già documentate: `permission-matrix.md` (Nurse «C assegnato e task», corpo del referto «solo se task esplicito»), `care-relationship-policy.md` (letture sensibili consentite **e negate** auditate; liste filtrate nel backend), `api-contracts.md`.
- **Principio:** il server è l'unica fonte di autorizzazione. Le liste usano lo stesso predicato del dettaglio, applicato prima di conteggio e paginazione. Nessuna nuova permission.

## Decisioni

### 1. Bozze (SEC-02)
- Una bozza (`DRAFT`), e un referto invalidato senza alcuna versione mai rilasciata (`FINAL`/`AMENDED`), appartengono all'autore.
- Né una relazione assistenziale (anche `LONGITUDINAL`) né un incarico Nurse ne aprono la lettura, gli allegati o le modifiche a un altro clinico: la risposta è `404` mascherato.
- Il dettaglio di un referto rilasciato, letto da chi non ne è autore, non include versioni `DRAFT`.
- I referti rilasciati restano consultabili secondo le autorizzazioni cliniche esistenti (relazione efficace, nel perimetro di sede), fino a revoca o scadenza.
- Non esistono eccezioni collaborative: andrebbero introdotte come policy esplicita e testata.

### 2. Perimetro Nurse (SEC-04)
- Un incarico attivo non concede più `dossier.read`.
- Su un Encounter `PLANNED`/`IN_PROGRESS` con partecipazione `ACTIVE` il NURSE riceve:
  - le osservazioni **solo degli Encounter assegnati**;
  - le **allergie** del paziente (avviso clinico, decisione 4 di ADR-037);
  - con `CLINICAL_RECORD`, anche **problemi e terapie correnti** (solo `ACTIVE`; lo storico resta al Doctor), necessari al task di registrazione (`api-contracts.md`).
- `VITAL_SIGNS` non riceve problemi e terapie.
- Assegnazione terminata, Encounter concluso o invalidato, nessuna assegnazione: `404`.
- Il dossier longitudinale del Doctor non cambia.
- Il frontend descrive lo stato vuoto come «Nessuna rilevazione registrata in questo accesso.».

### 3. Lista referti (MB-14)
- `GET /reports` usa per il NURSE solo gli Encounter con incarico `CLINICAL_RECORD`, lo stesso predicato del dettaglio e del download.
- Bozze e referti mai rilasciati sono esclusi per chiunque non ne sia autore.
- Il filtro si applica prima di conteggio, paginazione e filtri, quindi un NURSE `VITAL_SIGNS` riceve `total = 0`.
- La sezione «Documenti dei referti» legge tutte le pagine (`collectAllPages`), senza troncare la lista.

### 4. Allegati di referti invalidati (MB-15)
- `GET /documents/{id}/content` decide lato server, **nella stessa transazione** che serve i byte, con un lock `FOR SHARE` sulle righe dei referti collegati. Un'invalidazione concorrente (`FOR UPDATE` sul referto) attende, e viceversa.
- Se il referto è `ENTERED_IN_ERROR`:
  - l'apertura ordinaria è rifiutata con `409 DOCUMENT_SOURCE_INVALIDATED`, auditata come `DOCUMENT_DOWNLOAD` con esito `DENIED` e `reason_code=SOURCE_INVALIDATED`;
  - la consultazione storica consapevole (`?acknowledge_invalidated=true`) è servita e auditata con `reason_code=HISTORICAL_ACKNOWLEDGED`.
- La conferma non allarga le autorizzazioni: chi non può leggere il documento riceve comunque `404`.
- Il lock `FOR SHARE` sui referti collegati è preso **prima** del controllo di visibilità: autorizzazione, stato di invalidazione e byte serviti appartengono allo stesso stato (revisione di sicurezza, F3).
- Il Patient non può mai usare la conferma: il parametro viene ignorato e riceve sempre `404` per un referto invalidato.
- Nel frontend, Doctor e Nurse inviano la conferma solo dalla vista o dal gruppo del referto invalidato, che mostrano già l'avvertenza approvata.
- Se un'apertura ordinaria viene rifiutata (pagina obsoleta), la vista si ricarica e mostra l'avvertenza; nessun documento viene aperto.
- Con questa decisione si chiudono il limite D1 (finestra tra ricontrollo e download) di ADR-037 e MB-15.

### 5. Sede della relazione (F-A)
- Il dettaglio referto applica alle capability del Doctor lo stesso filtro di sede della relazione (`relationship_scope`) usato dal dossier.
- Una relazione fissata alla sede B non apre i referti visibili da un'assegnazione sulla sede A.

### 6. Audit dei dinieghi (B6)
- Le letture sensibili negate di referto e documento (`404` mascherato) producono `ACCESS_DENIED` con esito `DENIED` e `metadata={permission_code, reason_code=OUT_OF_SCOPE}`, in una transazione separata.
- Gli eventi non contengono corpo clinico né credenziali. La risposta non distingue tra risorsa inesistente e negata.
- Il registro accessi del paziente mostra solo gli accessi riusciti (`outcome = SUCCESS`) e nessun evento su referti mai rilasciati.

### 7. Portale paziente
- Un referto mai rilasciato (bozza, o invalidato mentre era bozza) non compare al paziente: né nella lista, né nel dettaglio, né nel registro accessi.

## Conseguenze
- **API:** parametro opzionale `acknowledge_invalidated` (snapshot OpenAPI aggiornato) e nuovo codice `DOCUMENT_SOURCE_INVALIDATED` (`error-catalog.md`).
- **Test:** `tests_v2/test_l2_clinical_authorization.py`, `tests_v2/test_l2_isolation_matrix.py`, `tests_v2/test_l2_review_fixes.py`, `tests_v2/frontend_l2_authorization.test.mjs`.
- **Limiti noti** (backlog del Lotto 2):
  - la lista referti del Doctor resta limitata agli Encounter di cui è responsabile; i referti rilasciati di altri autori si consultano tramite il dettaglio, con relazione efficace;
  - la lettura del dossier negata non è ancora auditata;
  - `ACCESS_DENIED` usa `OUT_OF_SCOPE` anche per versioni o documenti non disponibili; non esiste un limite di frequenza dei dinieghi;
  - la tabella dei collegamenti dei documenti ammette più collegamenti attivi per documento (rischio latente);
  - gli allegati collegati a un Encounter invalidato non hanno la guardia della consultazione storica;
  - il dossier NURSE è per paziente: più incarichi sullo stesso paziente si sommano;
  - per un operatore multisede vale la regola del dossier (relazione di qualsiasi sede dell'organizzazione): da confermare;
  - il pannello Nurse legge il dettaglio completo di ogni referto per elencarne gli allegati (`REPORT_READ` al caricamento).
