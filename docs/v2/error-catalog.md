# Error catalog V2

Delta V5 / ADR-036: `CARE_LOCATION_REQUIRED` (HTTP 422) richiede una sede
autorizzata esplicita quando nessuna sede è risolvibile dal contesto corrente.
Non viene creato un grant globale implicito.

`ROLE_SELECTION_REQUIRED` è un codice **HISTORICAL RC1**, rimosso dal runtime e
dalla snapshot OpenAPI corrente in F30. Le evidenze RC1 restano recuperabili dal tag.
Collisione Patient redemption con qualsiasi User: errore di dominio non enumerativo,
nessun riuso/link/conversione; usa il medesimo `400 INVALID_OR_EXPIRED_TOKEN`
delle altre redemption non utilizzabili, senza rivelare la collisione.

## Envelope

```json
{
  "code": "SLOT_ALREADY_BOOKED",
  "message": "Lo slot non è più disponibile.",
  "details": {
    "retryable": true
  }
}
```

`message` è sicuro e localizzabile; `details` contiene solo dati strutturati ammessi per quel code. Stack, SQL, path storage, token, e-mail di altri utenti e corpo clinico sono vietati. Validation details usano nomi campo API e reason code, non valori sensibili.

## Catalogo Core

| Code | HTTP | Quando | Details consentiti / retry |
|---|---:|---|---|
| `UNAUTHENTICATED` | 401 | credenziali login non valide/non eleggibili o Session assente/invalida, compreso il token pendente ritirato dalla rotazione al completamento del secondo fattore (C02.1) | body generico; non distingue unknown/wrong/LOCKED/SUSPENDED/DISABLED |
| `INVALID_CSRF` | 403 | token CSRF assente/non valido | nessun dettaglio; non retry automatico |
| `INVALID_ORIGIN` | 403 | Origin/Referer/Fetch Metadata non ammesso o assente quando richiesto | nessun origin atteso nel body |
| `FORBIDDEN` | 403 | capability nota negata o azione vietata su record già visibile | `required_capability` solo se non rivela risorsa |
| `RESOURCE_NOT_FOUND` | 404 | direct-object Patient/Encounter/Report/Document assente o invisibile; da C09.1 anche appuntamento fuori perimetro e account di un'altra organizzazione nella creazione del personale (stessa risposta di un identificativo inesistente) | `resource_type`; non distinguere denied |
| `VALIDATION_ERROR` | 422 | input semanticamente/formalmente invalido | `fields[] {name, reason}` |
| `INVALID_STATE_TRANSITION` | 409 | transizione fuori FSM. C04.2 (ADR-046): anche ricollegamento non applicabile (nessun account precedente, link vivo, account non ricollegabile, invito di prima attivazione in sospeso) e riscatto di un ricollegamento con la password precedente o su un link non più ricollegabile (il riscatto non distingue i due casi); revoca che trova un account attivato dopo la sua lettura iniziale (nessuna modifica, ripetere) | `resource_state`, `requested_action` se visibili |
| `SLOT_ALREADY_BOOKED` | 409 | exclusion/rivalidazione fallita | `retryable:true`, search link opzionale |
| `IDEMPOTENCY_CONFLICT` | 409 | stessa key, fingerprint diverso. C05.1 FE-50: vale anche per i create clinici del Doctor e per l'upload (stessa chiave con contenuto o destinazione diversi) | nessun hash/payload |
| `IDEMPOTENCY_REQUEST_IN_PROGRESS` | 409 | stesso command ancora in corso | `retry_after_seconds`; header Retry-After |
| `OPERATION_UNKNOWN` | 409 | C05.2-final (ADR-049): chiave `op_` che non è un token vivo di questo account (falsificata, di un altro utente, eliminata dopo la conservazione). Mai una prima esecuzione | nessun dettaglio del token |
| `OPERATION_EXPIRED` | 409 | C05.2-final (ADR-049): token non usato oltre `usable_until` (12 h): non esegue più | nessun dato; emettere un nuovo token dopo la riconciliazione |
| `OPERATION_CANCELLED` | 409 | C05.2-final (ADR-049): scrittura con un token annullato: una copia tardiva non scrive (annullare un token non `ISSUED` dà invece `INVALID_STATE_TRANSITION`) | nessun dato |
| `OPERATION_PENDING` | 409 | C06 (ADR-049 Rev2): emissione rifiutata perché questo account ha già un token non chiuso per la stessa operazione e lo stesso bersaglio (emesso e ancora usabile, oppure consumato e non preso d'atto). Nessun token emesso | `details.operation_ids`: identificativi opachi dei token da riconciliare (stato, poi presa d'atto o annullamento); nessun dato clinico, nessuna chiave |
| `CONCURRENT_MODIFICATION` | 409 | ETag/version non corrente | `current_version` solo se leggibile; refetch |
| `PRECONDITION_FAILED` | 412 | `If-Match` malformed, stale o riferito ad altra risorsa | nessun tag corrente; refetch autorizzato |
| `PRECONDITION_REQUIRED` | 428 | mutation versionata senza `If-Match` | nessun dettaglio |
| `REPORT_ALREADY_FINAL` | 409 | update in-place di final/amended | `report_state`; usare amendment |
| `RESOURCE_ARCHIVED` | 409 | azione su entità archiviata | `resource_type`; nessun restore implicito |
| `RESOURCE_CONFLICT` | 409 | vincolo unique/FK/check confligge con dati correnti | nessun nome constraint o dato esistente |
| `SESSION_EXPIRED` | 401 | idle o absolute expiry raggiunta | nessun dettaglio temporale sensibile |
| `SESSION_REVOKED` | 401 | Session revocata | risposta generica di nuova autenticazione |
| `INVALID_OR_EXPIRED_TOKEN` | 400 | invito/reset invalido/usato/scaduto | nessuna distinzione |
| `MFA_REQUIRED` | 401 | sessione con sola password (CHALLENGE/ENROLLMENT) su un'API applicativa (C02, ADR-042 D4) | nessun dettaglio; il client torna al passo del secondo fattore |
| `MFA_CODE_INVALID` | 401 | codice TOTP o di recupero non accettato, asserzione/registrazione WebAuthn non valida | nessun dettaglio; conta nel budget MFA (5 / 15 min, poi 429 e sessione pendente revocata) |
| `MFA_LAST_FACTOR` | 409 | rimozione dell'unico fattore attivo di un account staff | nessun dettaglio; aggiungere prima un altro fattore |
| `REAUTHENTICATION_REQUIRED` | 403 | modifica dei fattori o rigenerazione dei codici oltre 10 minuti dall'ultima autenticazione forte; C02.1: reset assistito del secondo fattore di un altro account (`POST /admin/users/{id}/mfa/reset`) con un'autenticazione forte dell'amministratore più vecchia di 10 minuti, verificato prima di cercare l'account | nessun dettaglio (né sull'account bersaglio); nuovo accesso (step-up), poi ritorno alla pagina di provenienza in allow-list |
| `INVALID_REQUEST_ID` | 400 | correlation ID non conforme all'allowlist ASCII/limite 128 | nessun echo del valore rifiutato |
| `METHOD_NOT_ALLOWED` | 405 | verbo HTTP non previsto dalla route | nessun dettaglio interno |
| `QUALIFICATION_NOT_VALID` | 409 | practitioner/service/credential non valida | public service/practitioner solo a staff autorizzato |
| `BOOKING_WINDOW_CLOSED` | 409 | cancel/reschedule patient <24h | `cutoff_at` aware |
| `RESCHEDULE_REASON_REQUIRED` | 422 | C03.1 F15: spostamento di una visita `BOOKED` dopo l'orario di inizio senza motivo dedicato (`LATE_ARRIVAL`, `PATIENT_REQUEST_AFTER_START`, `ORGANIZATIONAL_DELAY`) | nessuno; ripetere con un motivo dedicato |
| `VALIDATION_ERROR` (motivi clinici chiusi) | 422 | C05 / ADR-047: `reason_code` fuori dalla lista chiusa per invalidazione di Encounter, Observation e Referto (`WRONG_PATIENT`, `WRONG_ENCOUNTER`, `DATA_ENTRY_ERROR`, `DUPLICATE_RECORD`), correzione di Observation (`TRANSCRIPTION_ERROR`, `MEASUREMENT_ERROR`, `UNIT_ERROR`) o amendment del Referto (`CLINICAL_CORRECTION`, `ADDENDUM`, `TRANSCRIPTION_ERROR`); verificato dopo l'autenticazione e prima dei controlli di autorizzazione sulla risorsa | `fields[] {name, reason}`; mai il testo inviato |
| `REASON_NOT_ALLOWED` | 422 | C04.1 F08: annullamento o spostamento dal Portale Paziente con un `reason_code` diverso da `PATIENT_REQUEST` | nessuno; il Portale invia sempre `PATIENT_REQUEST` |
| `REASON_NOT_ALLOWED` (asserzioni) | 422 | C05.2 / ADR-048: metodo di verifica, esito o motivo fuori dalle liste chiuse rilevato dal servizio, oppure data di risoluzione futura o anteriore all'inizio | nessuno |
| `INVALID_STATE_TRANSITION` (asserzioni) | 409 | C05.2 / ADR-048: verifica, correzione, annullamento o risoluzione non ammessi dallo stato corrente (es. già verificata, `SUPERSEDED`, allergia da accesso invalidato da verificare prima di correggerla) | nessuno; rileggere il dossier |
| `VALIDATION_ERROR` (catalogo) | 422 | C05.2 / ADR-048 §6: osservazione o tipo di referto rifiutati dal catalogo dell'organizzazione (definizione INACTIVE, `value_type` o unità non ammessi da una definizione ACTIVE) | nessuno |
| `CARE_RELATIONSHIP_CONFLICT` | 409 | C07 DEC-C07-15: `POST /care-relationships/longitudinal` per paziente e professionista che hanno già una relazione manuale LONGITUDINAL `ACTIVE`, efficace o futura, che si sovrappone al periodo richiesto nello stesso perimetro (stessa sede o relazione senza sede); verificato dopo un lock transazionale per organizzazione, paziente e professionista | nessuno: né l'identificativo né il periodo della relazione esistente |
| `PRIVACY_NOTICE_CURRENT_CHANGED` | 409 | C07 DEC-C07-16: `POST /privacy/notices/{id}/publish` con `expected_current_public_id` diverso dalla versione in vigore al momento della pubblicazione (pubblicazione concorrente o conferma su dati non aggiornati), anche quando lo rileva il vincolo unico `uq_privacy_notice_one_published`; nulla è pubblicato | nessuno; rileggere la versione in vigore e confermare di nuovo |
| `VALIDATION_ERROR` (relazione longitudinale) | 422 | C07 DEC-C07-03: `valid_until` non futura, intervallo vuoto, invertito o superiore a 365 giorni, oppure `reason_code` fuori dalla lista chiusa di creazione (`CONTINUITY_OF_CARE`, `REFERRAL`, `COVERAGE`, `ADMINISTRATIVE_CORRECTION`) | `fields[] {name, reason}` per gli errori del corpo; mai il testo inviato |
| `VALIDATION_ERROR` (decorrenza della relazione) | 422 | C07 chiusura definitiva: `activation` assente o diversa da `NOW`/`SCHEDULED`; `valid_from` presente con `NOW` o assente con `SCHEDULED`; `valid_from` senza fuso orario; inizio `SCHEDULED` non strettamente futuro secondo l'orologio del server (anche dopo l'attesa del lock); un inizio passato non è mai convertito in `NOW` | `fields[] {name, reason}` per gli errori del corpo; mai il testo inviato |
| `VALIDATION_ERROR` / `REASON_NOT_ALLOWED` (revoca della relazione) | 422 | C07 chiusura definitiva: `reason_code` della revoca manuale LONGITUDINAL fuori dalla lista `END_OF_CARE`, `PATIENT_REQUEST`, `PRACTITIONER_UNAVAILABLE`, `CREATED_IN_ERROR`, `DUPLICATE_RELATIONSHIP`, `ADMINISTRATIVE_CORRECTION` (`VALIDATION_ERROR` dal corpo; `REASON_NOT_ALLOWED` dal controllo ripetuto nel servizio) | `fields[]` solo per il corpo; mai il testo inviato |
| `LIFECYCLE_IMPACT_CHANGED` | 409 | R01-C: disattivazione di un Practitioner o StaffMember con `expected_counts` diversi da quelli ricalcolati dopo i lock (in aumento o in diminuzione), oppure StaffMember diventato Practitioner mentre la richiesta attendeva i lock; nulla è modificato | nessuno; rileggere l'anteprima, confrontare e confermare di nuovo, mai reinviare automaticamente |
| `LOCK_WAIT_TIMEOUT` | 409 | C08, Q05 (nel R01 solo quattro scritture): una scrittura autenticata V2 ha atteso oltre 5 secondi un singolo lock di un'altra operazione (SQLSTATE `55P03`), oppure due amministratori agiscono l'uno sull'account dell'altro e PostgreSQL annulla una delle due transazioni (`40P01`, solo per i comandi su `/admin/users`). È restituito solo dopo il rollback della transazione: questa richiesta non ha registrato nulla; l'operazione che teneva il lock può invece concludersi dopo. Ogni altro deadlock, `statement_timeout`, connessione persa e un'attesa scaduta dopo che la richiesta ha già confermato una scrittura restano `500` con esito incerto; un'attesa sulla stessa chiave di idempotenza resta `IDEMPOTENCY_REQUEST_IN_PROGRESS` | nessuno; nessun reinvio automatico, solo un nuovo tentativo esplicito |
| `VALIDATION_ERROR` (conteggi del lifecycle) | 422 | R01-C: `expected_counts` assente dove è obbligatorio, incompleto, con chiavi estranee, valori negativi o non interi, oppure inviato a un'operazione che non lo prevede | nessuno (`details` vuoto) |
| `INVALID_STATE_TRANSITION` (archiviazione di professionisti e staff) | 409 | R01-B: `archive` da `ACTIVE`; prima serve la disattivazione | nessuno |
| `REASON_NOT_ALLOWED` (archiviazione di professionisti e staff) | 422 | R01-B: `reason_code` fuori da `LEFT_ORGANIZATION`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION` | nessuno |
| `REASON_NOT_ALLOWED` (ripristino e riattivazione di professionisti e staff) | 422 | C08, Q02: `restore` fuori da `ARCHIVED_IN_ERROR`, `RETURN_TO_ORGANIZATION`, `ADMINISTRATIVE_CORRECTION`; `activate` fuori da `RETURN_TO_SERVICE`, `SUSPENSION_ENDED`, `ADMINISTRATIVE_CORRECTION` | nessuno |
| `REASON_NOT_ALLOWED` (disattivazione del professionista) | 422 | C07 chiusura definitiva I7: `POST /admin/lifecycle/practitioners/{id}/inactivate` con `reason_code` fuori da `LEFT_ORGANIZATION`, `TEMPORARY_SUSPENSION`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION`; verificato dopo il controllo di perimetro. R01-B: vale anche per uno StaffMember collegato a un Practitioner, e da C08 (Q08) per quello di un Nurse, verificato dopo il `404` e prima dei lock | nessuno |
| `INVALID_STATE_TRANSITION` (relazione longitudinale) | 409 | C07 DEC-C07-03: professionista o StaffMember non `ACTIVE`, oppure professionista senza assegnazione DOCTOR corrente | nessuno |
| `INVALID_STATE_TRANSITION` (archiviazione documento) | 409 | C07 DEC-C07-12: archiviazione di un documento `CLINICAL` o con un collegamento attivo a un Encounter o a una versione di referto | nessuno |
| `AVAILABILITY_RULE_CONFLICTS_CHANGED` | 409 | C07 DEC-C07-05: disattivazione di una regola di disponibilità con `expected_conflicts` diverso dal numero ricalcolato sotto i lock di agenda (una prenotazione, un annullamento o un'altra regola sono cambiati dopo l'anteprima); nulla è modificato | nessuno; rileggere l'anteprima |
| `AVAILABILITY_RULE_OVERLAP` | 409 | C07 RV03-05: nuovo template che si sovrappone a un template `ACTIVE` dello stesso professionista, sede e giorno della settimana, con validità sovrapposta e stessa prestazione (o uno dei due per tutte le prestazioni); le righe esistenti non sono toccate | nessuno: né l'identificativo né l'orario del template esistente |
| `DOCUMENT_NOT_AVAILABLE` | 409 | `PENDING_UPLOAD`/`QUARANTINED`/`ARCHIVED` | stato solo se autorizzato |
| `DOCUMENT_SOURCE_INVALIDATED` | 409 | apertura ordinaria di un allegato il cui referto, o dal Lotto 4 l'Encounter collegato direttamente, è `ENTERED_IN_ERROR` (ADR-038 §4, ADR-041 §3); si ripete solo come consultazione storica con `?acknowledge_invalidated=true` | nessuno; mai al Patient (che riceve 404) |
| `PAYLOAD_TOO_LARGE` | 413 | upload >10MiB | `max_bytes` |
| `UNSUPPORTED_MEDIA_TYPE` | 415 | MIME/estensione/content non ammessi | `allowed_types` |
| `CURRENT_PASSWORD_INVALID` | 422 | C04.1 F09: password attuale errata nel cambio password del proprio account; contata nel budget per account (5 in 15 minuti, poi `RATE_LIMITED` e fine della sessione) | nessuno |
| `PORTAL_ACCESS_UNAVAILABLE` | 403 | C04.1 F34 (ADR-003, IDN-INV-01): account PATIENT con credenziali (e secondo fattore, se presente) verificate ma senza `PatientAccountLink` ACTIVE; nessuna sessione applicativa. Mai prima della verifica della password (una password errata resta `UNAUTHENTICATED`); il bucket del throttle non viene né incrementato né azzerato. Una sessione già aperta il cui collegamento non è più ACTIVE riceve invece `SESSION_REVOKED` (motivo di audit `PATIENT_LINK_NOT_ACTIVE`) | nessuno |
| `RATE_LIMITED` | 429 | soglia sicurezza (throttle login ADR-039; anche dal limite nginx sul login, stesso corpo JSON); C08 OT-01: limite facoltativo di emissione dei token operativi per utente, disattivato se non configurato | `retry_after_seconds`, Retry-After (oggi non emessi: `details` vuoto) |
| `NOT_READY` | 503 | una capability installata richiesta dalla readiness non è disponibile | soli booleani `configuration`, `postgresql`, `alembic`; nessuna eccezione/DSN |
| `DEPENDENCY_UNAVAILABLE` | 503 | DB/storage/worker essential unavailable | `retryable`, request ID; niente endpoint interno |
| `INTERNAL_ERROR` | 500 | errore non classificato | solo request ID |

## Mapping e consistenza

Constraint name PostgreSQL, eccezioni dominio e policy denial sono mappati centralmente. Il router non costruisce errori ad hoc. Errori FastAPI/Pydantic sono convertiti in `VALIDATION_ERROR`. Una risposta 5xx produce logging strutturato redatto e correlation ID; l'utente non vede eccezioni.

OpenAPI contiene enum code per endpoint e contract test impedisce il ritorno del formato V1 `{"detail": ...}` sotto `/api/v2`.

C06.1 (PD-10): `POST /encounters/{id}/allergies|problems|medications` da parte di un NURSE risponde `FORBIDDEN` (403) senza dettagli, dopo la sola validazione dello schema della richiesta e prima di risolvere chiave, token o accesso. La risposta è la stessa per un accesso esistente, estraneo o inesistente: nessun oracolo di esistenza. La UI del Nurse non offre queste azioni.
