# Audit policy

**CURRENT POST-RC1 IMPLEMENTATION:** [ADR-021](adr/ADR-021-single-role-account-contexts.md).
Producer utente `ROLE_CONTEXT_CHANGED` rimosso in F30; codice ancora leggibile
per eventi HISTORICAL RC1, senza cancellarli/reinterpretarli. `active_role_code`
resta snapshot, non controllo UI. Cambio amministrativo: attore/target, motivo,
target sulla nuova assignment e metadata allowlisted `role_code`, `reason_code`
e `session_count`, insieme alla revoca globale atomica. Il codice è
`USER_ROLE_REASSIGNED`; nessun body clinico, e-mail, token o segreto.

## Scopo e atomicità

AuditEvent è evidenza append-only applicativa. Mutazioni business e relativo audit condividono la stessa transaction: un command senza audit non committa. Letture cliniche sensibili persistono l'evento prima di restituire il contenuto; se la persistenza fallisce, la lettura fallisce. Audit non usa Outbox.

La foundation minimale persistente nasce in FASE 2 per gli eventi Identity ed è write-only dall'API. FASE 12 non ricrea AuditEvent: aggiunge query Auditor, UI, access reporting, retention/lifecycle hardening, security analytics e denial dashboard, oltre a completare i producer delle altre slice.

## Catalogo canonico dei codici Core

| Area | Codici autorevoli |
|---|---|
| autenticazione/contesto | `LOGIN_SUCCESS`, `LOGIN_FAILED`, `LOGOUT`, `SESSION_REVOKED` |
| identity governance | `USER_CREATED`, `USER_ACTIVATED`, `USER_LOCKED`, `USER_UNLOCKED`, `USER_SUSPENDED`, `USER_DISABLED`, `USER_REENABLED`, `PASSWORD_RESET_REQUESTED`, `PASSWORD_RESET_COMPLETED`, `INVITATION_CREATED`, `INVITATION_USED`, `USER_ROLE_REASSIGNED` |
| letture sensibili | `PATIENT_RECORD_READ`, `DOSSIER_READ`, `REPORT_READ`, `DOCUMENT_DOWNLOAD` |
| Appointment | `APPOINTMENT_CREATED`, `APPOINTMENT_RESCHEDULED`, `APPOINTMENT_CANCELLED`, `PATIENT_CHECKED_IN`, `NO_SHOW_MARKED`, `APPOINTMENT_ADMINISTRATIVELY_CLOSED` (ADR-043), `APPOINTMENT_CHECK_IN_RECTIFIED` (ADR-044, `reason_code` da elenco chiuso) |
| Scheduling | `AVAILABILITY_TEMPLATE_CREATED`, `AVAILABILITY_EXCEPTION_CREATED`, `CLOSURE_DAY_CREATED`, `SCHEDULE_BLOCK_CREATED`, `SCHEDULE_BLOCK_CANCELLED` |
| Encounter | `ENCOUNTER_CREATED`, `ENCOUNTER_STARTED`, `ENCOUNTER_COMPLETED`, `ENCOUNTER_ENTERED_IN_ERROR`, `ENCOUNTER_CANCELLED` (ADR-044, rettifica del check-in) |
| Clinical record (C05, C05.2 ADR-048) | `OBSERVATION_CREATED`, `OBSERVATION_CORRECTED`, `OBSERVATION_ENTERED_IN_ERROR`, `CLINICAL_ASSERTION_CREATED`, `ASSERTION_VERIFIED`, `ASSERTION_REFUTED`, `ASSERTION_CORRECTED`, `ASSERTION_ENTERED_IN_ERROR`, `ASSERTION_RESOLVED` (target Observation, Allergy, Problem o MedicationStatement; metadata soltanto `reason_code` ADR-047 per correzione e invalidazione; il dettaglio clinico resta in `assertion_assessments`) |
| Report | `REPORT_DRAFT_CREATED`, `REPORT_FINALIZED`, `REPORT_AMENDED`, `REPORT_ENTERED_IN_ERROR` |
| authorization | `ACCESS_DENIED` |
| organization/master F4 | `ORGANIZATION_CREATED`, `LOCATION_CREATED`, `ROOM_CREATED`, `SPECIALTY_CREATED`, `HEALTHCARE_SERVICE_CREATED`, `HEALTHCARE_SERVICE_UPDATED`, `STAFF_MEMBER_CREATED`, `PRACTITIONER_CREATED`, `PRACTITIONER_ROLE_CREATED`, `PROFESSIONAL_CREDENTIAL_CREATED`, `PRACTITIONER_SERVICE_CREATED`, `CLINICAL_CODE_CREATED` |
| Patient master F4 | `PATIENT_CREATED`, `PATIENT_UPDATED`, `PATIENT_RECORD_READ` |
| Patient Portal F8 | `PATIENT_ACCOUNT_LINK_CREATED`, `PATIENT_ACCOUNT_LINK_ACTIVATED`, `PATIENT_ACCOUNT_LINK_REVOKED`, `PATIENT_ACCOUNT_LINK_RELINK_ISSUED` e `PATIENT_ACCOUNT_LINK_RELINKED` (C04.2, ADR-046: richiesta della Reception con `reason_code`; riscatto con attore l'account). Dal C04.3 (SEC-C043-01) `PATIENT_ACCOUNT_LINK_REVOKED` con `reason_code` `PATIENT_EMAIL_CHANGED` registra il ritiro automatico di un invito di prima attivazione quando la Reception cambia l'e-mail registrata del paziente (attore la Reception, target il link) |
| Reports/Documents F11 | `REPORT_DRAFT_CREATED`, `REPORT_DRAFT_UPDATED`, `REPORT_FINALIZED`, `REPORT_AMENDED`, `REPORT_ENTERED_IN_ERROR`, `REPORT_READ`, `DOCUMENT_UPLOADED`, `DOCUMENT_DOWNLOAD`, `DOCUMENT_INTEGRITY_FAILED` |
| Audit governance F12 | `AUDIT_QUERY`, `AUDIT_EXPORT_CREATED` |
| CareRelationship (C07: già emessi, ora catalogati) | `CARE_RELATIONSHIP_CREATED`, `CARE_RELATIONSHIP_REVOKED` (metadata soltanto `reason_code`; per la revoca manuale LONGITUDINAL dalla chiusura definitiva C07 uno dei sei codici della lista chiusa, nessun testo libero; i motivi già registrati restano invariati) |
| Partecipanti Encounter (C07: già emessi, ora catalogati) | `ENCOUNTER_PARTICIPANT_ASSIGNED`, `ENCOUNTER_PARTICIPANT_ENDED` |
| Privacy (C07: già emessi, ora catalogati) | `PRIVACY_NOTICE_CREATED`, `PRIVACY_NOTICE_PUBLISHED`, `CONSENT_RECORDED`, `CONSENT_HISTORY_READ`, `PRIVACY_ACCESS_LOG_READ` |
| Lifecycle e documenti (C07: già emessi, ora catalogati) | `RESOURCE_LIFECYCLE_CHANGED`, `DOCUMENT_ARCHIVED`, `DOCUMENT_RESTORED` |

| Disponibilità (C07 DEC-C07-05, nuovi) | `AVAILABILITY_TEMPLATE_DEACTIVATED`, `AVAILABILITY_EXCEPTION_DEACTIVATED`, `CLOSURE_DAY_REVOKED`, `SCHEDULE_BLOCK_CANCELLED` (già riservato, ora emesso). Metadata soltanto `reason_code` (lista chiusa `SCHEDULE_CHANGED`, `RESOURCE_UNAVAILABLE`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION`) ; il numero di appuntamenti rimasti senza copertura è confermato dall'operatore (`expected_conflicts`) ma **non** è registrato nell'audit, perché il vincolo `ck_audit_events_metadata_allowlist` (migrazione 0011/0018) non ammette una nuova chiave senza migrazione (non autorizzata, C08); nessun testo libero, nessun identificativo di paziente. Lo storico della regola è la sequenza di questi eventi: non esiste una tabella di storico (nessuna migrazione). |

Altri eventi realmente necessari ricevono un codice unico in questo catalogo prima dell'implementazione; i documenti non creano sinonimi. Mutazioni Patient/privacy, organization, CareRelationship, document upload/integrity, migration/backup/restore e altre azioni privilegiate restano auditabili, ma i loro codici specifici saranno aggiunti qui nella fase proprietaria prima del relativo writer.

List di summary amministrative non cliniche, health/readiness, metric scrape e lookup di sessione ordinario non richiedono evento per riga. Apertura Patient record sensibile, dossier, report body, document content ed export sono letture sensibili obbligatorie. Un denial è `ACCESS_DENIED` quando riguarda risorsa clinica, azione privilegiata o pattern sospetto, senza confermare l'esistenza della risorsa.

C07 (Health Manager, `permission-matrix.md:108`): una scrittura amministrativa che uscirebbe dal perimetro di sede dell'assegnazione attiva (chiusura senza sede o blocco del solo professionista da parte di un principal limitato a una sede; blocco che indica un professionista; assegnazione di ruolo o prestazione senza sede o in una sede diversa da quella del principal) è rifiutata con 403 e produce `ACCESS_DENIED`/`DENIED` con `permission_code` (`organization.manage` o `staff.manage`), `reason_code=OUT_OF_SCOPE` e il solo identificativo richiesto, in una transazione separata. Le transizioni dell'Encounter richiedono soltanto `encounter.manage`: un Health Manager è rifiutato dal controllo del permesso, con `ACCESS_DENIED`.

C07 Resume (DEC-C07-01, 02, 12): le stesse regole valgono per le operazioni con effetto globale tentate da un Health Manager di sede (creazione di sedi, prestazioni, professionisti, credenziali e codici clinici; stato delle prestazioni; lifecycle di organizzazione, sedi (da C08.1), prestazioni, staff e professionisti; pubblicazione dell'informativa; archiviazione e ripristino dei documenti), per le specialità tentate da qualsiasi Health Manager e per un invito a un ruolo diverso da RECEPTION, DOCTOR o NURSE senza `identity.user.manage`. Il rifiuto produce `ACCESS_DENIED`/`DENIED` con `permission_code` e `reason_code=OUT_OF_SCOPE` prima di qualsiasi scrittura. Le nuove operazioni non registrano testo libero: la creazione di una relazione longitudinale registra soltanto un `reason_code` della lista chiusa.

R01: la disattivazione e l'archiviazione di Practitioner e StaffMember continuano a produrre `RESOURCE_LIFECYCLE_CHANGED` con il solo `reason_code`. I conteggi confermati e quelli ricalcolati non sono registrati, né nell'audit né nei log (l'allowlist dei metadata non ammette nuove chiavi senza migrazione). Un rifiuto `LIFECYCLE_IMPACT_CHANGED` non modifica nulla e non produce un evento di transizione.

Lotto 4 ([ADR-041](adr/ADR-041-database-integrity-privacy-document-security-lotto4.md)): le letture negate di dossier ed Encounter producono `ACCESS_DENIED`/`DENIED` con `permission_code=clinical.dossier.read`, `reason_code=OUT_OF_SCOPE` e il solo identificativo richiesto, in una transazione separata; il registro accessi del Patient non le mostra e non mostra gli accessi ad allegati di versioni mai rilasciate.

C02.1 ([ADR-042](adr/ADR-042-mfa-account-security-c02.md) «C02.1 — E1»): un reset assistito del secondo fattore rifiutato (`POST /admin/users/{id}/mfa/reset`) produce `ACCESS_DENIED`/`DENIED`:
- `permission_code=identity.user.manage` e il solo identificativo richiesto;
- `reason_code` vale `REAUTHENTICATION_REQUIRED` (autenticazione forte dell'amministratore più vecchia di 10 minuti), `SELF_RESET` (proprio account) oppure `OUT_OF_SCOPE`;
- `OUT_OF_SCOPE` copre sia il bersaglio inesistente sia quello fuori perimetro, con lo stesso record;
- il record è scritto in una transazione separata.

## Schema persistente minimale FASE 2

La migration Identity crea esattamente il seguente contratto, senza PostgreSQL ENUM:

| Campo | Tipo e vincolo |
|---|---|
| `id` | `BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY` |
| `public_id` | `UUID NOT NULL UNIQUE`, UUID v4 generato applicativamente |
| `occurred_at` | `TIMESTAMPTZ NOT NULL` |
| `event_code` | `VARCHAR(64) NOT NULL`, validato dall'applicazione contro il catalogo canonico |
| `outcome` | `VARCHAR(16) NOT NULL CHECK (outcome IN ('SUCCESS','FAILURE','DENIED'))` |
| `actor_user_id` | `BIGINT NULL REFERENCES User(id) ON DELETE RESTRICT` |
| `actor_session_id` | `BIGINT NULL REFERENCES Session(id) ON DELETE RESTRICT` |
| `active_role_code` | `VARCHAR(64) NULL`, snapshot testuale intenzionale |
| `target_type` | `VARCHAR(64) NULL` |
| `target_public_id` | `UUID NULL`, snapshot minimizzato e non FK polimorfica |
| `request_id` | `VARCHAR(128) NULL` |
| `source_ip_hash` | `BYTEA NULL`; nessun IP raw |
| `metadata_json` | `JSONB NOT NULL DEFAULT '{}'::jsonb` |
| `schema_version` | `SMALLINT NOT NULL DEFAULT 1` |

`actor_user_id` e `actor_session_id` sono FK interne quando le righe esistono; non vengono sostituite da stringhe `actor_user_public_id`/`session_public_id`. `active_role_code` e la coppia `target_type`/`target_public_id` sono snapshot intenzionali: evitano FK polimorfiche e mantengono leggibile il contesto dell'evento. Session è conservata come record revocato; un futuro lifecycle/purge deve rispettare il `RESTRICT` senza cascade delete.

Nullability applicativa minima:

- `LOGIN_FAILED` anonimo ammette actor User null e richiede Session null; `failure_category` vale `INVALID_CREDENTIALS` per ogni failure elaborata;
- C02.1: nel percorso alternativo, variante codice, `LOGIN_FAILED` porta il motivo interno:
  - `ALT_CODE` se il codice è errato;
  - `ALT_CODE_FACTOR_ACCEPTED` se il codice (TOTP o di recupero) era valido ma è fallito un controllo successivo (password, e-mail, ruolo, contesto). È il segnale che qualcuno possiede il fattore ma non la password.
  - La risposta al client è identica nei due casi;
- `AUTH_THROTTLE_ACTIVATED` (`DENIED`) registra l'attivazione del throttle sulla richiesta che raggiunge la soglia; `AUTH_THROTTLE_SUMMARY` (`DENIED`) riepiloga le richieste già bloccate quando la finestra si chiude (numero, prima/ultima occorrenza, finestra, `bucket_ref`, `blocking_layer`, motivazione). Le singole richieste bloccate non sono auditate una per una (ADR-039 §2). I rifiuti del limite nginx sono righe JSON senza indirizzi nel log operativo del frontend, non eventi di audit;
- `LOGIN_SUCCESS` richiede actor User e Session; la stessa regola per `ROLE_CONTEXT_CHANGED` riguarda solo gli eventi HISTORICAL RC1;
- `LOGOUT` richiede actor User e può riferire la Session che viene revocata.

Non vengono introdotti CHECK DB per-evento: queste regole sono validate dal dominio e dai test. Gli indici FASE 2 sono `UNIQUE(public_id)`, `INDEX(occurred_at)`, `INDEX(event_code, occurred_at)`, `INDEX(actor_user_id, occurred_at)` e `INDEX(actor_session_id)`; indici JSONB/GiN sono rinviati alle query reali FASE 12.

`metadata_json` contiene soltanto valori allowlisted e minimizzati, per esempio `reason_code`, `role_code`, `failure_category` e `delivery_channel_kind`; dal Lotto 3 anche `blocking_layer`, `bucket_ref`, `blocked_count`, `first_blocked_at`, `last_blocked_at`, `window_started_at`, `window_end` (solo eventi del throttle; migrazione `20261129_0018`). Sono vietati: password/hash, cookie/session token, CSRF, invite/reset token, Authorization header, request body, codice fiscale completo, e-mail/telefono non necessari, body clinico, bytes/path assoluto documenti, query SQL e stack trace. `source_ip_hash`, quando necessario, è HMAC-SHA-256 deterministico per finestra e uso dichiarati, con chiave `AUDIT_IP_HMAC_KEY`, domain `salus:audit-ip:v1` e framing non ambiguo; non usa password, non entra nei log e non abilita geolocation o device fingerprinting. La rotazione non riscrive gli eventi storici.

## Append-only e privilegi DB

Da FASE 2 l'utente DB applicativo ha `INSERT` necessario agli eventi Identity e soltanto l'eventuale `SELECT` interno minimo esplicitamente richiesto; non ha `UPDATE`, `DELETE` o `TRUNCATE` e non riceve lettura generale AuditEvent. I grant effettivi vengono testati sul ruolo runtime. FASE 12 introduce ruoli/query con `SELECT` limitato senza allargare i privilegi di mutazione. La normale API non espone mutazioni. Nel prototipo Core AuditEvent è append-only e non ha purge automatico. Una retention reale resta policy deployment/privacy esterna al default della tesi e richiederebbe ruolo DB separato, procedura approvata ed evidence. Trigger/grant possono rifiutare update/delete per il ruolo app; superuser è riservato a migration/operations.

Gli eventi sono persistiti per `(occurred_at, id)`; l'API usa l'ordine deterministico `(occurred_at, public_id)` senza esporre la PK interna. Non si promette non-ripudio crittografico Core. Export JSON Core è sincrono, limitato a 1000 eventi e include manifest SHA-256 e filtri; non crea Document né Outbox. Protezioni avanzate WORM/signature chaining sono ADVANCED.

## Accesso

Auditor con `audit.read` legge metadata secondo scope e non corpo clinico. Scope (C05.2 C052-AUD-01, `app/v2/audit/scope.py`): gli eventi su Allergy, Problem e MedicationStatement seguono, come Observation, la sede immutabile dell'accesso di origine; una voce senza accesso di origine (livello paziente) non dimostra una sede ed è visibile al solo Auditor di organizzazione. Una correzione registra anche `CLINICAL_ASSERTION_CREATED` (metadata vuoti) per la voce sostitutiva, che segue la sede dell'accesso da cui il medico ha agito. Il contratto non cambia: nessun nuovo permesso. Limite noto (C09): un evento di valutazione cross-sede è attribuito alla sede di origine della voce, non alla sede dell'accesso da cui il medico ha agito. SysAdmin con il distinto `audit.read.security` vede solo il catalogo identity/security, non eventi clinici; quel catalogo comprende `ACCESS_DENIED`, quindi anche i rifiuti su schede, accessi clinici, referti e documenti, con il tipo di risorsa e senza contenuto; `audit.export` resta Auditor. Doctor può vedere un sottoinsieme dei propri eventi se utile al workflow futuro. La query AuditEvent produce esattamente un `AUDIT_QUERY`, mai un evento per riga; l'export produce un solo `AUDIT_EXPORT_CREATED` con reason code. Questa esclusione impedisce audit recursion; page size 100 ed export 1000 limitano l'esfiltrazione.

## Test

FASE 2 verifica rollback della mutation Identity quando l'insert audit fallisce, catalogo Identity, actor nullable, forbidden-key scan e privilegi INSERT senza UPDATE/DELETE/TRUNCATE. FASE 12 aggiunge denial masking, lettura report/documento, pagination/ordering, concurrent command, query senza recursion, export hash e assenza di Outbox per audit.

## C02 — eventi del secondo fattore (ADR-042 D9)

| Codice | Esito | Quando | Metadati |
|---|---|---|---|
| `MFA_CHALLENGE_STARTED` | SUCCESS | password corretta su un account con secondo fattore: sessione pendente creata | `reason_code` (CHALLENGE/ENROLLMENT) |
| `MFA_FACTOR_ENROLLED` | SUCCESS | fattore TOTP o passkey attivato | `reason_code` (TOTP/WEBAUTHN), `session_count` (altre sessioni chiuse) |
| `MFA_FACTOR_REVOKED` | SUCCESS | fattore rimosso dal titolare | `reason_code`, `session_count` |
| `MFA_CHALLENGE_SUCCEEDED` | SUCCESS | secondo fattore verificato su sessione CHALLENGE | `reason_code` (metodo) |
| `MFA_CHALLENGE_FAILED` | FAILURE | codice o asserzione non validi | `reason_code` (metodo) |
| `MFA_RECOVERY_CODE_USED` | SUCCESS | codice di recupero consumato; nel percorso alternativo solo ad accesso riuscito (C02.1) | — |
| `MFA_RECOVERY_CODES_REGENERATED` | SUCCESS | nuovi codici generati (i precedenti invalidati) | — |
| `MFA_FACTORS_RESET` | SUCCESS | recupero assistito di un amministratore (C02.1: dopo step-up recente e attestazione della verifica d'identità fuori banda) | `reason_code` (DEVICE_LOST/FACTOR_COMPROMISED), `session_count`, `role_code` del bersaglio (C02.1: distingue il reset di un account privilegiato, es. un altro SYSADMIN) |
| `LOGIN_VERIFIED_ALTERNATIVE` | SUCCESS | accesso con password + fattore forte durante il blocco (ADR-042 D6) | `reason_code` (metodo) |

- `LOGIN_SUCCESS` è scritto solo ad autenticazione completa (dopo il secondo fattore quando richiesto).
- `AUTH_THROTTLE_ACTIVATED` usa `blocking_layer` = `MFA`, `ALTERNATIVE` o `RECOVERY` per i nuovi budget. Le richieste rifiutate da un budget MFA già esaurito sono aggregate nel bucket (`blocked_count`), non auditate una per una.
- `SESSION_REVOKED` riceve due nuovi `reason_code`:
  - `NEW_LOGIN`: un nuovo login chiude la sessione presentata (F9);
  - `STATUS_CHANGE`: cambio di stato amministrativo (F8).

C06.1 (BQ-08): le scritture cliniche del NURSE rifiutate per autorizzazione producono `ACCESS_DENIED`/`DENIED`.
- Riguardano creazione, correzione e annullamento di una rilevazione e la creazione di allergie, problemi e terapie (PD-10).
- `permission_code` vale `clinical.observation.create`, `clinical.observation.correct`, `clinical.observation.enter_in_error` oppure `clinical.assertion.create`.
- `reason_code=OUT_OF_SCOPE` accompagna il 404 mascherato: assegnazione terminata, relazione del medico responsabile non valida, professionista inattivo, accesso o rilevazione non visibili o inesistenti. Il rifiuto di ruolo (403) non ha `reason_code`.
- Il target è il solo identificativo richiesto (`Encounter` o `Observation`), con lo stesso record se il bersaglio esiste o no.
- La transazione è separata, dopo il rollback della scrittura rifiutata; un evento per richiesta; nessun valore o corpo clinico.
- La visibilità per l'Auditor segue `auditor_scope` per target, come per le letture negate (nessun ampliamento).
- Errori di validazione, stato, versione, conflitti operativi e sessioni scadute non sono `ACCESS_DENIED`. Il rifiuto di ruolo su una rilevazione di un altro autore viene valutato prima di versione e stato (revisione C061-SEC-02).
- Esclusi per scelta documentata (revisione C061-SEC-03):
  - il replay rifiutato di una chiave o di un token già consumato;
  - `OPERATION_UNKNOWN`, `OPERATION_EXPIRED`, `OPERATION_CANCELLED`.
- Restano a C09:
  - lo StaffMember inattivo con sessione valida, sui percorsi che passano da `_staff_id` (letture e avvio): 404 non registrato (SEC-04). Per una scrittura clinica del Nurse il rifiuto è già un `ACCESS_DENIED` con `OUT_OF_SCOPE`;
  - la visibilità per l'Auditor del sito dell'attore (SEC-05);
  - la limitazione del volume di eventi (SEC-08).
- I rifiuti delle scritture del Doctor restano invariati fino alla revisione globale dell'audit (C09).

## C08 — eventi e rifiuti amministrativi

- I rifiuti dei comandi su `/admin/users/{id}` (stato, ruolo, sessioni, secondo fattore) sono `ACCESS_DENIED` con il permesso richiesto e `reason_code`:
  - `SELF_TARGET`: comando sul proprio account (`SELF_RESET` per il secondo fattore, invariato);
  - `OUT_OF_SCOPE`: account inesistente o fuori perimetro, oppure assegnazione fuori perimetro.
- I rifiuti del primo legame tra professionista e sede (Q03) sono `ACCESS_DENIED` con `OUT_OF_SCOPE`, uguali per un identificativo estraneo e per uno inesistente.
- `PASSWORD_CHANGED` e `PASSWORD_CHANGE_FAILED` fanno parte degli eventi di sicurezza leggibili con `audit.read.security`.
- Il cambio di ruolo ha come target l'assegnazione (`UserRole`), non l'utente.
- La pulizia dei token operativi è un'operazione tecnica fuori dall'applicazione: lascia un esito con i soli conteggi sullo standard output, non un AuditEvent.
