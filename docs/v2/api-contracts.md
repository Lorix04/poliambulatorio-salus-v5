# Contratti API V2

## Convenzioni comuni

Base path `/api/v2`. JSON UTF-8, nomi `snake_case`, istanti RFC 3339 aware, ID esterni UUID. Success detail restituisce `data`; list restituisce `items`, `page`, `page_size`, `total`, `links`, con chiavi `previous`/`next` valorizzate o `null`; dal Lotto 4 i link sono relativi (`/api/v2/...?page=&page_size=`), mai costruiti dall'header `Host` (ADR-041 §6). Le route non hanno redirect automatico dello slash finale. Default page 25, massimo 100, ordine stabile con public ID tie-break. Response mutabili includono `version` e un ETag forte opaco legato a tipo, public UUID e versione; `PATCH` e action concorrenti richiedono esattamente quell'`If-Match`. Tag assente produce 428, tag malformed, stale o appartenente a un'altra risorsa produce 412, senza mutation, in coerenza con RFC 9110.

Ogni response HTTP restituisce `X-Request-ID`. Un valore client è accettato solo
se ASCII allowlisted (`A-Z`, `a-z`, cifre, `.`, `_`, `:`, `-`), lungo 1–128 e
senza whitespace/control character; altrimenti la richiesta termina con
`400 INVALID_REQUEST_ID`. Se assente il server genera un UUID. Il valore
normalizzato alimenta AuditEvent e Outbox delle operation che li producono.

Errori usano esclusivamente `{ "code": "...", "message": "...", "details": {} }`. Le mutazioni autenticate richiedono cookie Session, exact Origin policy e `X-CSRF-Token`; quelle anonime Identity sono JSON-only e applicano Origin/Referer/Fetch Metadata fail-closed. `X-Request-ID` viene accettato/creato e restituito, senza valore sensibile. Da FASE 3 i permessi sono combinati con active role, scope, relationship e field visibility.

## Platform FASE 1

| Method/path | Auth | Output | Semantica | Status/errori |
|---|---|---|---|---|
| `GET /health` | pubblico | `status=ALIVE` | sola process liveness, nessuna dipendenza | 200 |
| `GET /ready` | pubblico minimale | stato e tre booleani non sensibili | config valida, PostgreSQL raggiungibile, Alembic current=head | 200 `READY`; 503 `NOT_READY` |
| `GET /api/v2` | pubblico | nome tecnico e versione namespace | prova esclusivamente la foundation versionata | 200 |

`/ready` non espone DSN, eccezioni o versioni. Document storage e worker/outbox
entrano nel probe soltanto nelle fasi 11 e 12.

## Lifecycle governance (FASE 15)

`POST /api/v2/admin/lifecycle/{resource_type}/{public_id}/{action}` richiede
sessione, CSRF, capability di gestione esistente e `If-Match`. I resource type
Core sono `organizations`, `locations`, `rooms`, `specialties`, `services`,
`patients`, `staff`, `practitioners`; le action sono `activate`, `inactivate`, `archive`,
`restore` e, soltanto per Patient, `mark-deceased`. L'input contiene il
`reason_code` amministrativo e, per la disattivazione di professionisti e staff,
i conteggi confermati (`expected_counts`, [R01](#r01--integrità-di-governance-e-perimetro-di-sede)). Successo `200` con public ID, stato e versione;
`428/412` per precondition mancante/stale, `409 INVALID_STATE_TRANSITION` per
transizione non ammessa e masked `404` per risorsa fuori scope. Non esiste una
route delete/purge Core.

`POST /api/v2/admin/documents/{public_id}/archive|restore` richiede
`document.lifecycle.manage`, scope Organization, motivo e `If-Match`. Archive
preserva i bytes e revoca il download ordinario; restore torna `AVAILABLE`
soltanto dopo verifica size/SHA-256 dei bytes. Un Document in legal hold può
essere archiviato ma non cancellato; il Core non espone cancellazione.

## Auth e contesto — CURRENT POST-RC1 DESIGN CONTRACT

[ADR-021](adr/ADR-021-single-role-account-contexts.md) prevale sul contratto Identity
RC1. F30 implementa il contratto single-role e la snapshot OpenAPI versionata lo
rappresenta. Il contratto RC1 resta recuperabile dal tag `v2.0.0-rc1`.

| Path esistente (prefisso /api/v2) | Contratto implementato F30 |
|---|---|
| POST /auth/login | Credenziali e contesto di ingresso validato server-side; un solo ruolo corrente utilizzabile; nessuna scelta ruolo. Cookie solo dopo verifica di stato, ruolo e compatibilità del contesto. A throttle attivo `429 RATE_LIMITED` generico per ogni richiesta della finestra, password corretta inclusa; anche nginx può rispondere `429` con lo stesso corpo JSON (ADR-039). C04.1 F34: un account PATIENT senza `PatientAccountLink` ACTIVE riceve, solo dopo la verifica della password, `403 PORTAL_ACCESS_UNAVAILABLE` e nessuna sessione; con un secondo fattore attivo il controllo avviene al completamento (`/auth/mfa/verify`, `/auth/login/verified`). Ogni richiesta autenticata e la transazione protetta ricontrollano il collegamento: se non è più ACTIVE la sessione viene revocata (`401 SESSION_REVOKED`). |
| GET /auth/session | Principal minimo, contesto, ruolo passivo, capability del solo ruolo corrente, expiry e CSRF. Nessun elenco di ruoli alternativi. Con MFA soddisfatta e ruolo staff: `workplace {display_name, organization_name, location_name}` (`location_name=null` = tutte le sedi), solo visualizzazione (ADR-043 D5). |
| POST /auth/logout | Revoca current Session e audit nella stessa transazione; clear cookie. |
| POST /auth/password-recovery | Risposta generica, rate limit, token/delivery sicuri invariati. |
| POST /auth/password-reset | Consume single-use, aggiornamento credenziale, revoca sessioni e audit; nessun login automatico. |
| POST /auth/invitations/activate | Attivazione atomica e single-use, nessun login automatico; Patient redemption non riusa alcun User preesistente. |

`POST /auth/login` accetta esattamente `email`, `password` e `account_context`,
dove il contesto è `PATIENT`, `STAFF` o `ADMINISTRATION`; campi extra sono
rifiutati. Le route UI sono `/patient/login`, `/staff/login` e
`/administration/login` e usano lo stesso endpoint Identity.
Il backend determina workspace e capability dall'assegnazione corrente verificata,
mai dal path o da un ruolo inviato dal browser. Contesto incompatibile: deny-by-default,
nessuna sessione per il workspace richiesto e nessuna conversione o escalation.

**HISTORICAL RC1, rimosso dal runtime F30:** `POST /auth/context`,
`user_role_public_id` come selettore di login, `eligible_roles`,
`ROLE_SELECTION_REQUIRED`, ruolo scelto dall'utente e rotazione per switch.
La revoca di tutte le sessioni per reassignment amministrativo sostituisce quel
flusso; nessuna sessione passa alla nuova assegnazione. Lo storico resta leggibile.

Patient invitation redemption: collisione e-mail con QUALSIASI User, incluso
PATIENT, produce `400 INVALID_OR_EXPIRED_TOKEN`, indistinguibile da token non
utilizzabile; niente auto-link,
riuso, conversione o secondo ruolo. Occorre un indirizzo distinto.
`PatientAccountLink` resta un contratto separato. Recovery/reset non sono strumenti
per aggirare la collisione.

Le altre sezioni mantengono i contratti di dominio; le descrizioni high-level non
garantiscono campi o accessi assenti nel runtime. [Catalogo visuale](ui-mockup-catalog.md)
e [gap verificati](ui-redesign-impact-plan.md) indicano le proiezioni ancora necessarie.

## Patient e organizzazione

La superficie FASE 4 usa i path completi `/api/v2/...`; le mutation admin
richiedono rispettivamente `organization.manage`, `catalog.manage` o
`staff.manage`. Le list response seguono il wrapper comune
`items/page/page_size/total/links`. Lo scope deriva soltanto dal UserRole attivo.

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /api/v2/patients` | Reception `patient.read.demographics` in F4 | q/status/sort/page → demographic summaries | Filter and stable order before pagination within the current organization, archives excluded | 200; 403,422 |
| `POST /api/v2/patients` | Reception `patient.create` | demographics → Patient | unique identity + audit same tx; ConsentRecord resta F8 | 201; 409,422 |
| `GET /api/v2/patients/{id}` | Reception scope in F4 | — → demographic DTO; con `patient.portal.invite` anche `portal_access {status: NONE\|INVITED\|INVITATION_EXPIRED\|ACTIVE\|REVOKED, invitation_expires_at, relink_available, relink_pending}` (ADR-043 D4, solo dettaglio; `relink_available`/`relink_pending` ADR-046 D8, C04.2/C04.3) | Organization predicate; sensitive read audit | 200; 404 masked |
| `PATCH /api/v2/patients/{id}` | Reception `patient.update` | contact fields + `If-Match` → Patient; partial update: omitted field unchanged, `null` or blank clears it (BE-02, C01.2) | optimistic version + audit; ETag response; C04.3 SEC-C043-01 (ADR-046): a change of the registered e-mail (normalized key, clearing included) withdraws a pending first-time portal invitation (link PENDING without account and ISSUED invitations → REVOKED, audit `PATIENT_ACCOUNT_LINK_REVOKED` `reason_code` `PATIENT_EMAIL_CHANGED`); a pending relink is untouched | 200; 412 PRECONDITION_FAILED; 428 PRECONDITION_REQUIRED |
| `POST /api/v2/patients/{id}/portal-invitations` (FASE 8) | Reception `patient.portal.invite` | channel, reason → invite summary | primo invito crea link PENDING; re-invito riusa lo stesso PENDING; dopo REVOKED crea un nuovo link storico; IdentityDelivery/audit; con un ricollegamento pendente (ADR-046) 409 | 202; 409 |
| `POST /api/v2/patients/{id}/portal-link/revoke` | Reception `patient.portal.invite` | reason → link summary | link ACTIVE: revoca e chiusura sessioni; link PENDING (invito mai riscattato, ADR-043 D4): link REVOKED e inviti ISSUED revocati; in entrambi i casi i token di reset password ISSUED dell'account sono revocati (C04.2, ADR-046 D5); audit `PATIENT_ACCOUNT_LINK_REVOKED` | 200; 404 senza link PENDING/ACTIVE; 409 se un invito è stato attivato durante la revoca (nessuna modifica, ripetere; C04.2) |
| `POST /api/v2/patients/{id}/portal-link/relink` (C04.2, ADR-046) | Reception `patient.portal.invite` | `reason_code` solo `IDENTITY_VERIFIED_AT_DESK` (422 altrimenti) → `{patient_account_link_public_id, status: PENDING, delivery_succeeded}` | ricollega l'account precedente di QUESTO paziente (ricavato solo dallo storico dei link, mai per e-mail): ACTIVE, stessa e-mail del paziente, mai collegato ad altri pazienti, ruolo PATIENT corrente nell'organizzazione; nuovo link PENDING (o riemissione sullo stesso PENDING), invito `PATIENT_PORTAL_RELINK` 24 h all'e-mail registrata; audit `PATIENT_ACCOUNT_LINK_RELINK_ISSUED` + `INVITATION_CREATED`. Il riscatto (`POST /auth/invitations/activate`) imposta una nuova password (diversa dalla precedente), non apre sessioni (204 senza cookie), mantiene secondo fattore e codici di recupero; audit `INVITATION_USED`, `PASSWORD_RESET_COMPLETED`, `PATIENT_ACCOUNT_LINK_RELINKED`. `GET /patients/{id}` espone `portal_access.relink_available` e (C04.3 R1) `portal_access.relink_pending`: un ricollegamento pendente non più ricollegabile rifiuta reinvio e ricollegamento (409), resta il ritiro | 202; 401; 403; 404 paziente fuori perimetro/non attivo; 409 `INVALID_STATE_TRANSITION` (nessun account precedente, link ACTIVE o primo invito pendente, account non ricollegabile); riscatto: 400 `INVALID_OR_EXPIRED_TOKEN` (token usato/scaduto/revocato o account non più ACTIVE), 409 (condizioni non più valide o stessa password) |
| `GET /api/v2/services` | `catalog.read` | page → active service catalog | Organization-scoped; stable order | 200 |
| `GET /api/v2/locations` | `catalog.read` | page → active locations | Organization/Location-scoped; stable order | 200 |
| `GET /api/v2/practitioners` | `catalog.read` | page → publishable practitioners | active Staff/Practitioner + current assignment + verified current credential | 200 |
| `POST /api/v2/admin/staff-accounts` | `staff.manage` oppure `identity.user.manage` | role/scope/email → invited User | User+UserRole+Invitation atomic; IdentityDelivery post-commit | 201; 403,404,409 |
| `POST /api/v2/admin/users/{id}/roles` | `identity.user_role.manage` | staff role, organization/location, reason, `If-Match` → nuova assignment | chiude current, crea UserRole, incrementa User version, revoca tutte Session e audita nella stessa transazione | 201; 403,404,409,412,428 |
| `POST /api/v2/admin/staff` | Health Manager `staff.manage` | master/link fields → StaffMember | scoped link + audit | 201; 403,404,409 |
| `POST /api/v2/admin/{organizations,locations,rooms}` | Health Manager `organization.manage` | master fields → row | single Organization bootstrap; scope + audit | 201; 403,404,409 |
| `POST /api/v2/admin/{specialties,services,clinical-codes}` | Health Manager `catalog.manage` | catalog fields → row | scope, constraints + audit | 201; 403,404,409,422 |
| `POST /api/v2/admin/{practitioners,practitioner-roles,credentials,practitioner-services}` | Health Manager `staff.manage` | qualification fields → row | scope/range + audit | 201; 403,404,409,422 |

## Availability e appointment

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit/idempotency | Status/errori |
|---|---|---|---|---|
| `GET /availability` | Patient/Reception `appointment.search` | service, location, range, practitioner? → computed slots | max horizon, current snapshot; no mutation | 200; 422 |
| `GET /availability/first` | idem | criteria → slot/null | algoritmo deterministico definito | 200 |
| `GET /governance/availability-rules` | Health Manager `organization.manage` | kind, sede, risorsa e intervallo civile opzionali, paginazione → regole persistite | Organizzazione e sede dalla sessione. Template, eccezioni, chiusure di sola sede e blocchi di sola stanza. Proiezione senza motivo libero. Ordinamento per creazione e chiave univoca. | 200 anche per filtri senza riscontro nel perimetro; 401,403,422 |
| `POST /appointments` | Patient own/Reception `appointment.create` | patient if Reception, slot instant/token, service/practitioner pref. → Appointment | dopo lock: authorization, horizon, service/assignment/credential, availability/exception/closure/block, room compatibility e overlap integralmente rivalidati; appointment/history/occupancy/audit/outbox; **Idempotency-Key required** | 201 replay 201; 403 FORBIDDEN; 409 SLOT_ALREADY_BOOKED/IDEMPOTENCY_CONFLICT/IDEMPOTENCY_REQUEST_IN_PROGRESS/QUALIFICATION_NOT_VALID/RESOURCE_ARCHIVED; 422 VALIDATION_ERROR |
| `GET /appointments` | Patient own/Reception/Health Manager (C07: summary per sede, `permission-matrix.md:95`); permission appointment.create o appointment.manage | filters/page → summaries (+ derived `clinical_access_invalidated`, ADR-037; + derived `administratively_closed_at`, ADR-043, staff roles only). | scoped prima di conteggio e paginazione, ordinamento cronologico stabile | 200; 422 |
| `GET /appointments/{id}` | Patient own/Reception; permission appointment.create o appointment.manage | — → role DTO + ETag (+ derived `clinical_access_invalidated`; `administratively_closed_at` staff roles only, ADR-043; C03.1 F15: `administrative_history` solo staff — sequenza, evento, istante, motivo, orario prima/dopo, `after_start`; nessun autore; motivo nascosto per l'annullamento da invalidazione clinica) | field policy | 200; 404 |
| `POST /appointments/{id}/reschedule` | Patient own ≥24h/Reception | new slot, reason if staff + If-Match → Appointment | BOOKED; atomic occupancy/history/relationship/audit/outbox. C03.1 F15: dopo l'orario di inizio solo con motivo dedicato `LATE_ARRIVAL`, `PATIENT_REQUEST_AFTER_START` o `ORGANIZATIONAL_DELAY`; mai un'assenza automatica | 200; 409; 412; 422 (`RESCHEDULE_REASON_REQUIRED`, `VALIDATION_ERROR`) |
| `POST /appointments/{id}/cancel` | Patient own ≥24h/Reception | reason + If-Match → Appointment | allowed state; release occupancy/relation; audit/outbox | 200; 409 INVALID_STATE_TRANSITION |
| `POST /appointments/{id}/check-in` | Reception | If-Match → Appointment+Encounter summary | BOOKED, giorno locale della visita, paziente ACTIVE (ADR-043 D1); create Encounter/ACTIVE_CARE/history/audit | 200; 409 |
| `POST /appointments/{id}/no-show` | Reception | reason + If-Match → Appointment | BOOKED and now≥start+15m; audit | 200; 409 |
| `POST /appointments/{id}/administrative-closure` | Reception `appointment.manage` | reason (1–64) + If-Match → Appointment | CHECKED_IN con Encounter ENTERED_IN_ERROR, non già chiuso; stato e occupazione invariati; history `ADMINISTRATIVELY_CLOSED`; audit `APPOINTMENT_ADMINISTRATIVELY_CLOSED`; nessun Outbox (ADR-043 D3) | 200; 403, 404, 409, 412, 422, 428 |
| `POST /appointments/{id}/check-in-rectification` | Reception `appointment.check_in` (ADR-044) | `reason_code` ∈ {`WRONG_APPOINTMENT_SELECTED`, `WRONG_PATIENT_IDENTIFIED`, `PATIENT_NOT_PRESENT`, `DUPLICATE_ARRIVAL_REGISTRATION`} + `patient_public_id` (vincolo di destinazione) + If-Match → dettaglio staff Appointment, ETag Appointment; nessun dato o ETag dell'Encounter | CHECKED_IN, stesso giorno locale, Encounter PLANNED mai avviato, nessun infermiere mai assegnato, nessuna riga clinica/referto/documento, nessun referto del paziente dal check-in, nessun documento collegato all'Encounter o a una versione di referto del paziente creato dal check-in (CS-F1, ADR-044 D2.6), solo relazioni del check-in attive; effetti: Encounter CANCELLED, ACTIVE_CARE revocata, PRE_VISIT solo prima di `starts_at+15m`, Appointment BOOKED con slot occupato, history `CHECK_IN_RECTIFIED`; audit `APPOINTMENT_CHECK_IN_RECTIFIED` + `ENCOUNTER_CANCELLED`; nessun Outbox. Organizzazione/sede verificate prima di ogni altro esito | 200; 403, 404, 409 (`INVALID_STATE_TRANSITION`, anche per paziente non coincidente), 412, 422, 428 |

Delivery note F5/F6: gli endpoint availability, create/list/detail,
reschedule/cancel/no-show sono implementati. L'accesso Patient-own resta
fail-closed fino al binding F8; check-in resta F9 perché crea Encounter e
ACTIVE_CARE. Le colonne/event intent Outbox indicati dal contratto sono
realizzati in F12; fino ad allora F6 committa sincronicamente soltanto
AppointmentHistory, ResourceOccupancy e AuditEvent e non dichiara consegna
asincrona.

## Encounter e dossier

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `POST /appointments/{id}/check-in` | Reception `appointment.check_in` | If-Match → Appointment+Encounter, con `late` derivato dall'ultimo evento `CHECKED_IN` della history (`checked_in_at > starts_at + 10m`; dopo una rettifica conta il nuovo check-in, ADR-044) | BOOKED; giorno locale della visita (Europe/Rome) e paziente ACTIVE, altrimenti 409 senza effetti (ADR-043 D1); PLANNED Encounter, ACTIVE_CARE, history and audit in one transaction | 200; 404,409,412,428 |
| `GET /encounters` | Doctor relationship/Nurse participant | page → assigned Encounter summaries | active role + permission + resource scope | 200; 403 |
| `GET /encounters/{id}` | Doctor relationship/Nurse participant | — → field-specific Encounter | relationship + field policy; sensitive read audit | 200; masked 404 |
| `GET /encounters/{id}/participant-options` | Responsible Doctor with `encounter.manage` | page → `staff_public_id`, `display_name` | visible PLANNED/IN_PROGRESS Encounter, active Nurse assignment to the encounter site or organization, already assigned staff excluded | 200; 403/404 |
| `GET /encounters/{id}/participants` | Responsible Doctor with `encounter.manage` | page → active Nurse `public_id`, `display_name`, `task_scope`, `version` | same encounter guard as options; use version for the existing participant `If-Match` | 200; 403/404 |
| `POST /encounter-participants/{id}/end` | responsible Doctor with `encounter.manage` | If-Match version → ended participation | C05: any other role 403 before the lookup; a Doctor who cannot see the encounter gets the same masked 404 as an unknown id (SEC-F5, C05-S3) | 200; 403, masked 404, 409, 412 |
| `POST /encounters/{id}/start` | responsible Doctor; authorized participant | If-Match → Encounter | PLANNED; started/history/audit | 200; 409 |
| `POST /encounters/{id}/complete` | responsible Doctor | completion fields + If-Match → Encounter+Appointment | IN_PROGRESS; fulfill appointment, FOLLOW_UP, audit same tx. C09.1 (C09-Q07): a Nurse who sees the encounter gets 403 with one `ACCESS_DENIED`, after the masked 404 of the perimeter and before version and state | 200; 403, 404, 409, 412, 422 |
| `POST /encounters/{id}/entered-in-error` | responsible Doctor only (ADR-037; Nurse/Health Manager 403) | reason + If-Match → Encounter; C05 (ADR-047): `reason_code` ∈ {`WRONG_PATIENT`, `WRONG_ENCOUNTER`, `DATA_ENTRY_ERROR`, `DUPLICATE_RECORD`} | state/report preconditions (FINAL/AMENDED → 409 `INVALID_STATE_TRANSITION`); participants ended; appointment cancelled only when the encounter never started (otherwise CHECKED_IN kept, `clinical_access_invalidated` derived); audit | 200; 403, 404, 409, 412, 422, 428 |
| `POST /care-relationships/longitudinal` | Health Manager `care_relationship.manage` | Patient, Practitioner, bounded interval, reason → CareRelationship + ETag | manual LONGITUDINAL only; no clinical access for actor | 201; 403,404,422 |
| `POST /care-relationships/{id}/revoke` | Health Manager `care_relationship.manage` | reason + If-Match → CareRelationship + ETag | active manual LONGITUDINAL only; revoke/audit atomically | 200; 404,409,412,428 |
| `GET /patients/{id}/dossier` | Doctor relationship/Nurse active task | field-specific dossier; observations ordered effective_at/recorded_at/id desc and carry `encounter_public_id` (C05; null for a Doctor who cannot see that encounter, RV-SEC C05-S1), `replaces_public_id`, `superseded_by_public_id`, `correction_reason_code`, `is_current`, `encounter_invalidated`; assertions carry `source_encounter_invalidated`, allergies `verification_required` (ADR-037) | no relationship/assignment means masked 404; sensitive audit. Patient Portal read remains out of F10. | 200; 403/404 |
| `POST /encounters/{id}/observations` | Doctor/Nurse participant `observation.create` | code,value,effective_at → Observation | active encounter, allowed type; audit | 201; 403,409,422 |
| `PATCH /observations/{id}` | author/qualified Doctor | correction + If-Match → Observation; C05 (ADR-047): `reason_code` ∈ {`TRANSCRIPTION_ERROR`, `MEASUREMENT_ERROR`, `UNIT_ERROR`} (422 otherwise); `value_type` must equal the corrected observation's (409 `INVALID_STATE_TRANSITION` otherwise, AD-C05-06) | no overwrite final: corrected provenance | 200; 409, 422 |
| `POST /observations/{id}/entered-in-error` | author/qualified Doctor | reason + If-Match → Observation; C05 (ADR-047): `reason_code` ∈ {`WRONG_PATIENT`, `WRONG_ENCOUNTER`, `DATA_ENTRY_ERROR`, `DUPLICATE_RECORD`} | preserve typed value/provenance; audit | 200; 404,409,412,422 |
| `POST /encounters/{id}/allergies` | responsible Doctor only (C06.1 PD-10: a NURSE gets 403 `FORBIDDEN` after request-schema validation and before any key, token or encounter is resolved, one `ACCESS_DENIED`; was also a Nurse `CLINICAL_RECORD` task until C06) | structured allergy assertion → Allergy; C05 SEC-F7: creation status only ACTIVE/RESOLVED (medications ACTIVE/COMPLETED), never ENTERED_IN_ERROR (422) | IN_PROGRESS; tri-state/code constraints; audit without body | 201; 403,404,409,422 |
| `POST /encounters/{id}/medications` | responsible Doctor only (C06.1 PD-10, as allergies) | structured medication assertion → MedicationStatement | IN_PROGRESS; code/value constraints; audit without body | 201; 403,404,409,422 |
| `POST /encounters/{id}/problems` | responsible Doctor only (C06.1 PD-10, as allergies) | structured problem assertion → Problem | IN_PROGRESS; code/value constraints; audit without body | 201; 403,404,409,422 |

## Report e documenti

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /reports` | Patient own released/Doctor relationship | page, page_size, optional encounter_public_id and status → metadata page | encounter filter is applied to the already authorized query; no body | 200; 403. Lotto 2 (ADR-038): stesso predicato del dettaglio prima di conteggio/paginazione; NURSE solo con task `CLINICAL_RECORD`; bozze e referti mai rilasciati solo all'autore |
| `POST /encounters/{id}/reports` | Doctor relationship `report.manage` | type,body → DRAFT | active/completed encounter; audit. C05 SEC-F1 (ADR-047): every report write (create, draft, finalize, amendment, entered-in-error) and every upload to an Encounter or ReportVersion needs a valid relationship bound to **that** encounter (ACTIVE_CARE, or FOLLOW_UP inside its 30-day window); another relationship with the patient (LONGITUDINAL, a later visit) keeps continuity reads only → masked 404 | 201; 404, 409 |
| `PATCH /reports/{id}/draft` | author/qualified Doctor | body + If-Match → DRAFT | current DRAFT only; version++/audit | 200; 409 REPORT_ALREADY_FINAL |
| `POST /reports/{id}/finalize` | author/qualified Doctor | If-Match → FINAL version | validation; immutable version/audit/outbox | 200; 409/422 |
| `POST /reports/{id}/amendments` | qualified Doctor | reason,body,base_version → AMENDED; C05 (ADR-047): `reason_code` ∈ {`CLINICAL_CORRECTION`, `ADDENDUM`, `TRANSCRIPTION_ERROR`} | base final; new version, audit/outbox; encounter-bound relationship (SEC-F1) | 201; 404, 409, 422 |
| `GET /reports/{id}` | Patient own released/Doctor relationship | version? → authorized body/metadata | sensitive read audit; ENTERED_IN_ERROR non è presentato al Patient come corrente né scaricabile come referto valido; staff historical access separato/auditato | 200; 404. Lotto 2 (ADR-038): bozza o referto mai rilasciato → 404 per chi non è autore (anche con relazione longitudinale); versioni DRAFT mai a non autori; capability del Doctor filtrate per sede della relazione; diniego auditato `ACCESS_DENIED` |
| `POST /reports/{id}/entered-in-error` | qualified Doctor/governance | reason + If-Match → invalidation summary; C05 (ADR-047): same closed list as encounter invalidation | preserve versions/current_version for history; no synthetic body; audit; encounter-bound relationship (SEC-F1) | 200; 403,404 masked,409,422 |
| `POST /documents` | authorized uploader | multipart + target public ID + kind/category → Document | stato iniziale `PENDING_UPLOAD`, poi `AVAILABLE` solo dopo store/hash/finalizzazione metadata; kind CLINICAL/ADMINISTRATIVE validato; max10MiB/type/content/hash | 201; 413,415,422 |
| `GET /documents/{id}/content` | own/relationship/task | — → authenticated stream | current authorization, AVAILABLE, audit before stream | 200; 404,409. Lotto 2 (ADR-038): allegato di referto `ENTERED_IN_ERROR` → 409 `DOCUMENT_SOURCE_INVALIDATED` salvo `?acknowledge_invalidated=true` (consultazione storica, solo staff autorizzato, auditata); decisione sotto lock `FOR SHARE` del referto prima della visibilità; diniego auditato Lotto 4 (ADR-041): la stessa regola vale per gli allegati collegati direttamente a un Encounter `ENTERED_IN_ERROR`; un documento ha un solo collegamento attivo. |

## Proiezioni UI F32

| Method/path | Auth/role/permission | Output minimizzato | Confine |
|---|---|---|---|
| `GET /api/v2/governance/organization`, `/locations`, `/rooms`, `/services` | Health Manager, permission specifica | master data scoped e paginati | nessun dato clinico |
| `GET /api/v2/governance/practitioners` | Health Manager `staff.read` | staff, credenziali, ruoli e servizi; `archived=true` per i soli archiviati | organizzazione, oppure (R01, F24) soli professionisti pertinenti alla sede con proiezione minima per un Health Manager di sede; l'Auditor mantiene la lettura precedente |
| `GET /api/v2/governance/privacy-notices` | Health Manager `privacy.notice.manage` | storico versioni e stato | body della sola informativa |
| `GET /api/v2/governance/care-relationships` | Health Manager `care_relationship.manage` | metadati di relazione | nessun dossier/referto/osservazione |
| `GET /api/v2/admin/provisioning-options` | identity manager | organizzazioni/sedi consentite con nome e codice amministrativo, ruoli staff | esclude PATIENT e SYSADMIN; nessun grant implicito |
| `GET /api/v2/admin/users/{id}/sessions` | SYSADMIN `identity.session.manage` | pagina di session metadata minimizzati | target scope; nessun token/hash/CSRF/IP |

Le proiezioni sono read-only e non sostituiscono i command lifecycle canonici.
Il loro scopo è evitare join browser tra risorse sensibili e impedire che le UI
F32 ricostruiscano scope o patient context da identificativi indipendenti.

## Privacy Core

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `POST /api/v2/privacy/notices` | Health Manager `privacy.notice.manage` | version code, title, body → DRAFT notice + ETag | organization ACTIVE; `PRIVACY_NOTICE_CREATED` | 201; 403,404,409,422 |
| `POST /api/v2/privacy/notices/{id}/publish` | Health Manager `privacy.notice.manage` | If-Match → PUBLISHED notice + ETag | retires the prior published version in the same transaction; published content remains immutable; `PRIVACY_NOTICE_PUBLISHED` | 200; 404,409,412,428 |
| `GET /api/v2/privacy/notices/current` | authenticated, organization scoped | — → current published notice or null | deterministic newest publication; no secret/clinical data | 200; 403 |
| `POST /api/v2/patients/{id}/consents` | Reception `privacy.consent.collect` | notice, purpose, decision, channel, correction reference/reason → consent event | active Patient in organization and published notice; append-only; `CONSENT_RECORDED`. C03.1 F34: canale solo `IN_PERSON` o `PHONE` (`PORTAL` → 422); contratto di correzione invariato: ogni record si corregge una volta (seconda correzione → 409 `RESOURCE_CONFLICT` da `uq_consent_single_correction`); lo stato corrente mette la correzione al posto del record corretto | 201; masked 404,409,422 |
| `GET /api/v2/patients/{id}/consents` | Reception `privacy.consent.collect` (C03.1 F34) | — → `current` (ultimo record per finalità registrata), `history` (paginata lato server con `history_page` 1–100000 e `history_page_size` 1–100, default 25; più recenti prima, con `superseded`), `history_total`, `history_page`, `history_page_size` (C04 PD-11; lo stato `current` è calcolato su tutti i record, non sulla pagina) | Patient dell'organizzazione; nessun operatore; finalità senza record non elencate (nessun catalogo); un `CONSENT_HISTORY_READ` per lettura | 200; 403, 404, 422 |
| `GET /api/v2/patients/me/consents` | Patient `privacy.read.own` | page → own consent history; each row carries `current` and `superseded` (C04 D9), computed over the whole history, never over one page | Patient derived server-side from ACTIVE account link; `CONSENT_HISTORY_READ` | 200; 404,422 |
| `GET /api/v2/patients/me/access-log` | Patient `privacy.read.own` | page → occurred_at, event_code, actor_role, own (bool, C04.2) only | own Patient/Encounter/Report/Document access events; no actor identity, request ID, IP hash or metadata; `PRIVACY_ACCESS_LOG_READ` | 200; 404,422 |

Consent correction creates a new `CORRECTED` event with `supersedes_id`; grant and
withdrawal are independent evidence events. There is no universal mutable consent
flag and no clinical export in Core.

## Audit e notification

| Method/path | Auth/role/permission | Input → output | Precondition/side effect/audit | Status/errori |
|---|---|---|---|---|
| `GET /api/v2/audit-events` | Auditor `audit.read` / SysAdmin `audit.read.security` | actor/event/resource/time/outcome/request/page → metadata | no clinical body; exactly one `AUDIT_QUERY`; C09: righe e totale della stessa lettura, `as_of` (istante della lettura; ogni pagina, la prima compresa, si ferma a questo istante, e inviato come `occurred_to` dà alle pagine successive lo stesso limite. Un evento già datato ma confermato dopo la prima lettura può comparire in una pagina successiva: la stabilità vale per gli eventi già confermati), proiezione per lettore (`audit-policy.md`, C09) | 200; 403,422 |
| `POST /api/v2/audit-exports` | Auditor `audit.export` | bounded filters, reason → JSON result/manifest | max 1000; one `AUDIT_EXPORT_CREATED`; no Outbox/Document; C09: il manifesto dichiara `limit`, `total_matching`, `truncated`; il rifiuto senza `audit.export` è registrato | 200; 403,422 |
| `GET /api/v2/notifications` | own session + `notification.read` | state/q/sort/page → own inbox | recipient scope, max page 100; filter and order precede pagination | 200; 403,422 |
| `POST /api/v2/notifications/read-all` | own session + CSRF + notification.read | updated count | atomic unread-to-read per recipient; leaves archived/read rows unchanged | 200; 401,403 |
| `POST /api/v2/notifications/{id}/read` | own session + `notification.read` | If-Match → Notification | own-only unread/read optimistic transition | 200; 404,412,428 |

## Contract testing

OpenAPI è generato e versionato come artifact CI. Test verificano schema request/response/error, security requirements, public ID, pagination/ordering, ETag, status code e assenza di campi vietati per ruolo. Cambi incompatibili richiedono nuovo version path o piano di compatibilità; aggiungere un campo sensibile non è considerato backward-compatible senza policy review.

L'artifact canonico è `docs/v2/openapi-v2.json`; si rigenera con
`.venv-v2\Scripts\python.exe scripts\export_v2_openapi.py` dopo aver fornito una
configurazione V2 valida. Il test contract confronta semanticamente lo schema
generato con l'artifact e fallisce sul drift.

Per direct-object sensibili (`Patient`, `Encounter`, `Report`, `Document`), assenza e invisibilità producono entrambe `404 RESOURCE_NOT_FOUND`. `403 FORBIDDEN` è riservato a capability nota negata o azione vietata su una risorsa già legittimamente visibile. I contract test verificano la matrice di [permission-matrix.md](permission-matrix.md), inclusi tempi/body indistinguibili nei limiti misurabili.

## SALUS-V5 — Candidate change in isolated QA ZIP (not deployed)

- `GET /api/v2/appointments/agenda?local_date=YYYY-MM-DD&page=1&page_size=100`: read-only Reception-only projection; requires authenticated `appointment.manage` and active role `RECEPTION`. Paged stable appointment order. Organization and assigned location are enforced by the established `AppointmentService.list` scope before additional joins. The response uses canonical `items`, `total`, `page`, `page_size`, `links` and returns appointment summary fields (including the derived `clinical_access_invalidated` and, from C03 / ADR-043 D3, `administratively_closed_at`) plus `service_public_id`, `practitioner_public_id`, `location_public_id`, `room_name`, `late` and `patient` limited to `first_name`, `last_name`, `date_of_birth`. No email, telephone, address, fiscal code, or clinical record. Return errors through the V2 envelope. Empty page returns `items: []`. Includes cancelled appointments as the existing list does; role scope governs visibility. C03.1 S6: instead of `local_date`, an inclusive Europe/Rome range `date_from`+`date_to` (both required, `date_to >= date_from`, `date_to - date_from` at most 366 days, i.e. up to 367 calendar days inclusive (the dashboard counter asks today-366 … today); never together with `local_date`; neither → 422); `closure_state=TO_CLOSE` returns only `CHECKED_IN` visits with an `ENTERED_IN_ERROR` Encounter and no `ADMINISTRATIVELY_CLOSED` event (queue of administrative closures, today and backlog); `location_public_id` narrows the authorized scope, never widens it (404 for a site unknown in the organization). All predicates apply before count and pagination; order is chronological and stable.
- `GET /api/v2/governance/services`: adds optional `q` (case-insensitive service name substring), `specialty` (exact displayed specialty name) and `status` (`ACTIVE` or `INACTIVE`). Filters run before pagination/count and retain the `catalog.manage` permission + organization constraint.

**Release gate:** The static OpenAPI snapshot is updated for review; it must be regenerated and compared with the actual FastAPI OpenAPI document in a configured environment before release. The isolated tests use fake SQL sessions and do not confirm live DB migrations, security headers, timing or transport.

## C02 — secondo fattore e accesso verificato (ADR-042)

Tutti i POST richiedono JSON, Origin fidato e CSRF di sessione. Fanno eccezione i due endpoint anonimi `login/verified*`, che usano Origin e JSON come il login. I corpi usano `extra="forbid"`.

| Metodo e percorso | Sessione | Corpo | Risposta |
|---|---|---|---|
| `POST /api/v2/auth/login` | — | invariato | `data` di sessione con `mfa_state` (`SATISFIED`/`CHALLENGE`/`ENROLLMENT`) e `mfa_methods`; `capabilities` vuoto finché non è SATISFIED |
| `POST /api/v2/auth/mfa/totp/enroll` | ENROLLMENT o SATISFIED (step-up) | `{label?}` | 201 `{factor_public_id, secret, otpauth_uri, qr_svg_data_uri}` |
| `POST /api/v2/auth/mfa/totp/confirm` | ENROLLMENT o SATISFIED (step-up) | `{factor_public_id, code}` | `{session, recovery_codes[]}`; i codici solo alla prima attivazione; da ENROLLMENT: nuovo cookie e nuovo `session.csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/webauthn/registration/options` | ENROLLMENT o SATISFIED (step-up) | `{}` | `{public_key}` (PublicKeyCredentialCreationOptions JSON) |
| `POST /api/v2/auth/mfa/webauthn/registration/verify` | ENROLLMENT o SATISFIED (step-up) | `{credential, label?}` | `{session, recovery_codes[]}`; da ENROLLMENT: nuovo cookie e nuovo `session.csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/webauthn/authentication/options` | CHALLENGE | `{}` | `{public_key}` (PublicKeyCredentialRequestOptions JSON) |
| `POST /api/v2/auth/mfa/webauthn/authentication/verify` | CHALLENGE | `{credential}` | sessione SATISFIED con nuovo cookie e nuovo `csrf_token` (C02.1) |
| `POST /api/v2/auth/mfa/verify` | CHALLENGE | `{method: TOTP\|RECOVERY_CODE, code}` | sessione SATISFIED con nuovo cookie e nuovo `csrf_token` (C02.1) |
| `GET /api/v2/auth/mfa/factors` | SATISFIED | — | `{factors[], recovery_codes_remaining, required, webauthn_available}`; nessun segreto o chiave |
| `DELETE /api/v2/auth/mfa/factors/{id}` | SATISFIED (step-up) | — | elenco aggiornato; 409 `MFA_LAST_FACTOR` per l'ultimo fattore dello staff |
| `POST /api/v2/auth/mfa/recovery-codes` | SATISFIED (step-up) | `{}` | 201 `{recovery_codes[]}` |
| `POST /api/v2/auth/login/verified/options` | anonimo | `{}` | `{challenge_id, public_key}` (challenge individuabile) |
| `POST /api/v2/auth/login/verified` | anonimo | `{email, password, account_context, method, challenge_id+credential \| code}` | sessione SATISFIED; 422 se manca il fattore; un codice di recupero si consuma solo ad accesso riuscito (C02.1) |
| `POST /api/v2/admin/users/{id}/mfa/reset` | SATISFIED, `identity.user.manage`, autenticazione forte negli ultimi 10 minuti (C02.1) | `{reason_code: DEVICE_LOST\|FACTOR_COMPROMISED, identity_verified: true}` | 204; 403 `REAUTHENTICATION_REQUIRED` se l'autenticazione forte è più vecchia di 10 minuti (prima di cercare l'account); 403 sul proprio account; 404 se l'account non esiste o è fuori perimetro; 422 se manca il motivo o l'attestazione non è `true`. I rifiuti per sessione non recente, proprio account e account inesistente o fuori perimetro sono auditati come `ACCESS_DENIED` con `reason_code` (C02.1); il 403 per permesso mancante è auditato dal controllo di autorizzazione; i rifiuti CSRF e di origine seguono la regola comune degli altri endpoint |

## C04.1 — Sicurezza account: password e sessioni proprie (F09, tutti i 7 ruoli)

Endpoint del proprio account: l'account è quello autenticato, nessun identificativo di account nel corpo o nel percorso, quindi nessuna capability (come i fattori MFA). Solo sessioni applicative (SATISFIED); le sessioni pendenti ricevono `401 MFA_REQUIRED`. I POST e il DELETE richiedono Origin fidato e CSRF; i corpi usano `extra="forbid"`.

| Metodo e percorso | Corpo | Risposta |
|---|---|---|
| `POST /api/v2/auth/password/change` | `{current_password, new_password}` | 200 `data` di sessione con un nuovo `csrf_token` e un nuovo cookie (rotazione della sessione corrente; il vecchio cookie e il vecchio CSRF sono rifiutati). Tutte le altre sessioni dell'account terminano; i token di reimpostazione ISSUED vengono revocati; `credential_version` +1. Errori: 422 `VALIDATION_ERROR` (policy della password), 422 `CURRENT_PASSWORD_INVALID` (password attuale errata, contata in un budget per account di 5 tentativi in 15 minuti), 429 `RATE_LIMITED` al quinto errore (la sessione che ha tentato termina), 409 `INVALID_STATE_TRANSITION` (nuova password uguale all'attuale), 403 `REAUTHENTICATION_REQUIRED` (autenticazione forte più vecchia di 10 minuti), 403 `INVALID_CSRF`/`INVALID_ORIGIN`. Audit `PASSWORD_CHANGED`, `PASSWORD_CHANGE_FAILED`, `SESSION_REVOKED` (`reason_code` `PASSWORD_CHANGED`, `session_count`), mai la password |
| `GET /api/v2/auth/sessions` | — | `{items[{public_id, created_at, last_seen_at, idle_expires_at, absolute_expires_at, current, mfa_pending}]}`: solo le sessioni vive dell'account. Nessun token, CSRF, indirizzo IP o dispositivo (Salus non li conserva) |
| `DELETE /api/v2/auth/sessions/{public_id}` | — | 204; 404 se la sessione non esiste, è già terminata o appartiene a un altro account (indistinguibili); 409 `INVALID_STATE_TRANSITION` per la sessione corrente (si chiude con il logout). Audit `SESSION_REVOKED` `OWNER_REVOKED` |
| `POST /api/v2/auth/sessions/revoke-others` | — | 200 `{revoked_count}`; la sessione corrente resta. Audit `SESSION_REVOKED` `OWNER_REVOKED_OTHERS` con `session_count` |

**Sessione revocata durante la richiesta (C04.1, review C041-S3/S4).** Se la sessione corrente viene revocata dopo l'autenticazione della richiesta e prima che l'operazione la blocchi (per esempio dalla Reception che revoca il collegamento al portale), `POST /auth/password/change`, `DELETE /auth/sessions/{public_id}` e `POST /auth/sessions/revoke-others` rispondono 401 `SESSION_REVOKED` senza modifiche, non 409. Ordine dei lock: utente → sessione corrente → altre sessioni in ordine di id; la revoca del collegamento al portale blocca prima l'account (utente → inviti → collegamento → sessioni in ordine di id). Se dopo il cambio della password (già confermato) la sessione ruotata non è più utilizzabile perché nel frattempo il collegamento al portale è stato revocato, la risposta è 401: la nuova password resta valida, ma l'accesso del Paziente segue la regola F34 (review C041-F2-6).

**Rotazione (C02.1, ADR-042 «C02.1 — E2»).** La risposta che completa una sessione pendente imposta il nuovo cookie di sessione e restituisce il nuovo `csrf_token`; il cookie e il CSRF pendenti sono rifiutati da quel momento (401 con il vecchio cookie, 403 `INVALID_CSRF` con il vecchio CSRF). Il rifiuto vale anche per una richiesta, logout compreso, autenticata con il cookie pendente prima del completamento e servita dopo: 401. Il client deve adottare la sessione restituita.

**Errori** (`error-catalog.md`):
- 401 `MFA_REQUIRED`, `MFA_CODE_INVALID`;
- 403 `REAUTHENTICATION_REQUIRED`;
- 409 `MFA_LAST_FACTOR`, `INVALID_STATE_TRANSITION` (metodo non disponibile o stato errato);
- 400 `INVALID_OR_EXPIRED_TOKEN` (challenge scaduta o consumata);
- 429 `RATE_LIMITED`.

## C04.1 — Portale Paziente: completezza (F49, F60, F32, F61, F28, F07, F08, F70)

| Metodo e percorso | Modifica | Contratto |
|---|---|---|
| `GET /api/v2/patients/me/access-log` | F49: parametro `actor` = `staff` (predefinito), `own`, `all`; valore diverso → 422 | Il filtro si applica prima di conteggio e paginazione: `staff` gli accessi degli operatori, `own` le consultazioni del paziente («Tu»), `all` entrambi. Nulla viene rimosso dall'audit interno. F37: un accesso a un documento resta elencato dopo la revoca del collegamento al paziente, salvo che il documento sia ora collegato in modo ACTIVE a un'altra destinazione. C04.2 (C041-F2-2): «Tu» (`own: true`) è deciso dal server per identità: attore = l'account autenticato, ruolo PATIENT, evento dentro una finestra di collegamento di quell'account a QUESTO paziente (`activated_at` ≤ istante < `revoked_at`); mai dal solo ruolo, dall'e-mail, dal nome o dal link attuale. Un evento PATIENT non proprio (altro account, account precedente, fuori finestra, attore assente) e un evento senza ruolo non sono mai elencati né contati. Gli accessi degli operatori a un documento che ha avuto un collegamento fuori da questo paziente non sono elencati (i collegamenti dei documenti non hanno storico: scelta prudente) |
| `GET /api/v2/reports/{id}` (PATIENT) | F60 + F49: campi aggiuntivi `service_name` (prestazione prenotata: encounter → appointment → service; omesso se non risolvibile) e `patient{first_name, last_name, date_of_birth}` | Letti nella stessa transazione e coperti dal suo `REPORT_READ`: la pagina del referto non chiama più `GET /patients/me` (che scriveva un `PATIENT_RECORD_READ` «Tu» a ogni apertura). Le letture del personale sono invariate |
| `GET /api/v2/reports` (PATIENT) | F60: `service_name` per riga, con una sola query per pagina | Nessuna identità nella lista |
| `GET /api/v2/appointments` | F32: campi aggiuntivi `service_public_id`, `practitioner_public_id`, `location_public_id` (gli stessi del dettaglio), una sola query per pagina | Il Portale risolve i nomi dal catalogo già caricato: nessun `GET /appointments/{id}` per riga. Nessun `room_public_id` per il paziente |
| `GET /api/v2/availability/locations?service_public_id=` | F61, nuovo; capability `appointment.search` | `{items[{public_id, name}]}`: le sedi ACTIVE (nel perimetro del chiamante) che offrono un servizio ACTIVE: assegnazione attiva del professionista valida in sede, modello di disponibilità attivo, stanza compatibile attiva. 404 per servizio sconosciuto o non ACTIVE |
| `GET /api/v2/availability/first` | F61: `location_public_id` ora facoltativo | Con la sede: invariato. Senza sede: ricerca sulle sedi che offrono il servizio, a finestre di `FIRST_SEARCH_WINDOW_DAYS` = 14 giorni in ordine di data, entro `FIRST_SEARCH_HORIZON_DAYS` = 60 (`date_to - date_from` < 60, altrimenti 409 `INVALID_STATE_TRANSITION`); costo massimo 5 finestre × sedi chiamate a `compute_slots(limit=1)`. Risposta `{data: slot|null, search{date_from, date_to, horizon_days}}`. Lo slot è una proposta: la prenotazione ricontrolla tutto (atomicità, idempotenza, stanza assegnata dal server) |
| `GET /api/v2/services/{id}` | F28 | Per il PATIENT un servizio non ACTIVE è 404 (il catalogo prenotabile contiene solo servizi ACTIVE); il personale è invariato |
| `GET /api/v2/rooms`, `GET /api/v2/clinical-codes` | F07 | 403 `FORBIDDEN` per il PATIENT (cataloghi del personale; la stanza è assegnata dal server). `GET /availability` e `/availability/first` non restituiscono `room_public_id` al PATIENT |
| `GET /api/v2/clinical-codes` (campo `unit_codes`) | C11-QA Q-19 | ogni voce riporta `unit_codes`: le unità accettate dalla definizione di osservazione `ACTIVE` dell'organizzazione del principal (elenco ordinato, vuoto se non c'è definizione). È metadato di catalogo, nessun dato del paziente; il modulo Infermiere invia il codice esatto (ADR-048 §6) |
| `POST /api/v2/appointments/{id}/cancel`, `/reschedule` (PATIENT) | F08 | `reason_code` controllato: solo `PATIENT_REQUEST`; altrimenti 422 `REASON_NOT_ALLOWED`. I motivi del personale seguono le proprie regole (C03.1 F15) |
| `GET /api/v2/appointments/{id}` (PATIENT); stessa rappresentazione nelle risposte PATIENT di `POST /appointments` (creazione e replay), `/reschedule`, `/cancel` | C10.2, D-C101-01 opzione B (decisione del titolare) | Campo aggiuntivo `patient_change_window`: `null` se lo stato non è `BOOKED`, altrimenti `{open, closes_at, evaluated_at}`. `open` è calcolato dal server con la stessa regola dei comandi (`app/v2/appointments/service.py` `patient_change_open`: aperta finché `starts_at − now ≥ 24 h`, istanti UTC, nessun arrotondamento né tolleranza, 24 h esatte incluse); `closes_at` = `starts_at − 24 h` effettive, espresso in UTC (`patient_change_closes_at`); `evaluated_at` = orologio del server alla lettura. L'ETag resta legato alla sola versione: una nuova lettura dopo la soglia restituisce il nuovo `open` con ETag e `version` invariati. Il campo non compare per i ruoli del personale né cambia autorizzazione, persistenza o semantica di `If-Match`. Il Portale decide i comandi solo da questo campo (mai dall'orologio del browser); se manca o non è valido mostra «Aggiorna» e il rinvio alla segreteria. I comandi ricontrollano la regola: 409 `BOOKING_WINDOW_CLOSED` dentro le 24 h, 412 secondo il contratto attuale |
| Tutte (PATIENT) | F70 | Un ruolo PATIENT con sede memorizzata (riga legacy) resta invariato nei dati, ma il `Principal` di runtime non porta la sede: nessun percorso filtrato per sede si applica al paziente (ADR-021, C04 D3) |

## C05.1 — Doctor: idempotenza, filtri della worklist, liste referti, annullamento da invalidazione

| Metodo e percorso | Modifica | Contratto |
|---|---|---|
| `POST /encounters/{id}/observations`, `/allergies`, `/medications`, `/problems`, `POST /encounters/{id}/participants`, `POST /encounters/{id}/reports`, `POST /documents` | FE-50: header **facoltativo** `Idempotency-Key` (16–128 caratteri `[A-Za-z0-9_-]`, altrimenti 422) | Senza header: comportamento invariato. Con header: una chiave per operazione logica (il client la genera per il contenuto inviato e la riusa solo per ritentare lo stesso contenuto). Fingerprint = operazione + organizzazione + utente + risorsa di destinazione + corpo canonico (per l'upload: kind, category, nome, MIME dichiarato e SHA-256 dei byte). Stessa chiave e stesso fingerprint: la risposta è il risultato del primo comando (stesso status, header `Idempotency-Replayed: true`, risorsa letta ora), mai una seconda riga o un secondo audit; il replay è **ri-autorizzato** come una lettura (chi non vede più la risorsa riceve il 404 mascherato). Stessa chiave e fingerprint diverso: 409 `IDEMPOTENCY_CONFLICT`, nulla scritto. Il record (tabella `idempotency_records` delle prenotazioni, migrazione 0025) è scritto nella stessa transazione della riga clinica e non contiene dati clinici (chiave, hash, tipo e public id della risorsa). Conservazione 24 h; la pulizia dei record clinici scaduti è un'operazione del proprietario dello schema (`purge_expired_idempotency_records`), le righe di prenotazione non sono toccate. Runbook (review DB M-1/C051-S4): nessun job la invoca ancora; finché il proprietario non la esegue i record restano (solo metadati) e continuano a deduplicare; esecuzione manuale come ruolo proprietario, mai come ruolo runtime; voce nel backlog obbligatorio. Ordine dei controlli (review C051-S3): la chiave è verificata per prima, quindi una chiave riusata con corpo diverso riceve 409 anche su una risorsa non visibile; non è un oracolo di esistenza (record per utente, destinazione inclusa nel fingerprint). `IDEMPOTENCY_REQUEST_IN_PROGRESS` (409) è trattato dalla UI come esito incerto: la chiave è conservata (review CS-C051-05). Nessun retry automatico lato client: la UI propone di ritentare con la stessa chiave solo quando l'esito è incerto (5xx, rete, risposta 2xx illeggibile) |
| `GET /encounters` | FE-69: filtri facoltativi `local_date` (giorno di calendario nel fuso dell'organizzazione, Europe/Rome; finestra `[00:00, 24:00)` locale sull'inizio dell'appuntamento), `status` ripetibile (`PLANNED`, `IN_PROGRESS`, `COMPLETED`, `ENTERED_IN_ERROR`), `location_public_id` (solo sedi dell'organizzazione del chiamante), `order` = `created` (predefinito, invariato) / `starts_at` / `-starts_at` | Filtri e ordinamento si applicano alla query già autorizzata, prima di conteggio e paginazione; ordinamento stabile (`starts_at`, `public_id`). Senza parametri la risposta è identica a prima. `local_date` è accettata tra 1900-01-01 e 2999-12-31, altrimenti 422 `VALIDATION_ERROR` (review C051-S1: prima le date limite producevano 500) |
| `GET /reports` (DOCTOR, NURSE) | CS-10 / L2-BL-01: per riga `patient{public_id, first_name, last_name, date_of_birth}`, `author{display_name, is_self}`, `version_no` (versione corrente) | Una sola query aggiuntiva per pagina (nessuna lettura per riga). Visibilità invariata (Lotto 2 / MB-14): le bozze restano del solo autore e un collega non vede referti di episodi non suoi, nemmeno con una relazione LONGITUDINAL (ADR-047). Il PATIENT non riceve questi campi |
| `POST /encounters/{id}/entered-in-error` (accesso mai avviato) | ARC-15c: quando l'invalidazione annulla l'appuntamento `CHECKED_IN` | Nella stessa transazione: audit `APPOINTMENT_CANCELLED` con motivo amministrativo `ENCOUNTER_ENTERED_IN_ERROR` (mai il motivo clinico) ed evento outbox `APPOINTMENT_CANCELLED` per il solo Paziente. Un comando ripetuto è rifiutato prima (404 mascherato / If-Match), quindi nessun doppio evento |

## C05.2 — Doctor: ciclo di vita delle asserzioni cliniche (ADR-048, CS-02/MB-01)

Validazione clinica professionale **non avvenuta**: le regole sotto sono le decisioni di prodotto approvate (12 decisioni C05.2), non un protocollo clinico.

| Metodo e percorso | Contratto |
|---|---|
| `POST /encounters/{acting}/assertions/{kind}/{id}/verification` | A — verifica. `kind` = `allergies` / `problems` / `medications` (altro: 404). Corpo chiuso `{method_code: CLINICAL_HISTORY_REVIEW\|PATIENT_CONFIRMATION\|DOCUMENT_REVIEW, outcome: CONFIRMED\|REFUTED}`, nessun testo libero (campi extra: 422). Solo `ACTIVE` + `UNCONFIRMED` (allergia: solo `PRESENT`), altrimenti 409 `INVALID_STATE_TRANSITION`. `REFUTED` ≠ `ENTERED_IN_ERROR`: l'asserzione resta in storia, esce dalle viste correnti (`is_current=false`) |
| `POST …/correction` | B — correzione per errore di trascrizione. Corpo `{reason_code: TRANSCRIPTION_ERROR, clinical_code_public_id?, …campi del tipo}`: allergie `assertion`, `note`; problemi `onset_at`, `note` (+ codice obbligatorio); terapie `dosage_text`, `started_at` (+ codice obbligatorio). Un campo di un altro tipo: 422 `VALIDATION_ERROR` (mai scartato in silenzio). **Semantica di sostituzione**: la nuova riga contiene esattamente i campi inviati (un campo omesso è vuoto). L'originale diventa `SUPERSEDED` e resta in storia; la sostituta (`replaces_public_id`) parte `UNCONFIRMED`. Un'allergia da accesso invalidato non ancora verificata va prima verificata (409) |
| `POST …/entered-in-error` | C — annullamento. `reason_code` nella lista chiusa ADR-047 (`WRONG_PATIENT`, `WRONG_ENCOUNTER`, `DATA_ENTRY_ERROR`, `DUPLICATE_RECORD`), altrimenti 422 |
| `POST …/resolution` | D — risoluzione. `{effective_at}` non futura e non anteriore all'inizio (`onset_at`/`started_at`), altrimenti 422 `REASON_NOT_ALLOWED`. Problema/allergia → `RESOLVED`, terapia → `COMPLETED` (con `resolved_at`/`ended_at`) |

Regole comuni:
- Solo ruolo attivo DOCTOR (altri ruoli: 403; nessuna modifica RBAC) con relazione `ACTIVE_CARE` sull'accesso agente `IN_PROGRESS` dello stesso paziente. Il bersaglio può provenire da qualunque accesso del paziente, anche invalidato, che non viene mai scritto. Altro paziente, altra organizzazione, relazione revocata o scaduta: 404 mascherato.
- `If-Match` forte obbligatorio `"allergy|problem|medication:<public_id>:<version>"` (assente 428, altro tipo o versione superata 412). Risposta `{data:{target, replacement}}` con `ETag` del bersaglio.
- **Al più una volta**: nessun `Idempotency-Key`. Un nuovo tentativo dopo una risposta persa riceve 412. La UI rilegge allora la `history` e distingue il proprio esito già registrato da una modifica altrui.
- DTO delle asserzioni (dossier e risposte): `verification_status`, `is_current`, `replaces_public_id`, `superseded_by_public_id`, `recorder{display_name}` (provenienza) e `history[]` (`operation`, `method_code`, `reason_code`, stato e verifica da/a, `effective_at`, `recorded_at`, `actor{display_name}`, `replacement_public_id`). La provenienza resta distinta dalla verifica.
- Audit `ASSERTION_VERIFIED` / `ASSERTION_REFUTED` / `ASSERTION_CORRECTED` / `ASSERTION_ENTERED_IN_ERROR` / `ASSERTION_RESOLVED`, con metadati nella allowlist esistente (solo `reason_code`). Il dettaglio è nella tabella append-only `assertion_assessments`.

### C05.2 — Cataloghi controllati (D-15, ADR-048 §6)
- `POST /encounters/{id}/observations`, `PATCH /observations/{id}` (correzione) e `POST /encounters/{id}/reports` sono validati **solo** quando l'organizzazione del chiamante ha una definizione per quel codice: definizione `ACTIVE` → `value_type` uguale e, se elencate, unità esattamente tra quelle della definizione (codici UCUM, nessuna conversione, nessun intervallo o soglia); definizione o tipo di referto `INACTIVE` → 422 `VALIDATION_ERROR`. Senza definizione il comportamento resta quello precedente; i dati esistenti non vengono toccati.
- Il ruolo runtime ha solo SELECT sui cataloghi. Il contenuto è gestito dal proprietario dello schema; `scripts/seed_c052_catalogs_qa.py` è un seed **solo QA/demo** con guardie: APP_ENV=test, database `salus_test_*`, marcatore `SALUS_QA_CATALOG_SEED=1`. D-15 **non** è risolto: il contenuto clinico è in attesa di validazione (M12).

## C05.2-final — Token di operazione lato server e riconciliazione (ADR-049)

| Metodo e percorso | Contratto |
|---|---|
| `POST /operations` | Emette un token per UN create logico. Corpo chiuso `{operation, target_type, target_public_id}`: `operation` ∈ `clinical.participant.assign`, `clinical.observation.create`, `clinical.allergy.create`, `clinical.problem.create`, `clinical.medication.create`, `report.create` (`target_type=Encounter`), `document.upload` (`target_type=ReportVersion` o `Encounter`, i due tipi di bersaglio dell'unico endpoint di caricamento `POST /documents`); operazione o tipo di bersaglio sconosciuti, o campi in più: 422 `VALIDATION_ERROR` (corpo chiuso); operazione nota con un tipo di bersaglio che non accetta: 422 `REASON_NOT_ALLOWED`. Ruolo attivo DOCTOR (tutte le operazioni) o NURSE (solo `clinical.observation.create`, C06 Rev2), con il permesso già esistente dell'operazione (altrimenti 403; nessuna modifica RBAC). Rev2: se questo account ha già un token non chiuso per la stessa operazione e lo stesso bersaglio, 409 `OPERATION_PENDING` con `details.operation_ids` e nessun token emesso (emissione atomica con lock consultivo PostgreSQL per account, operazione e bersaglio). Il bersaglio non è verificato qui (nessun oracolo di esistenza). 201 `{data:{operation_id, key, operation, target_type, target_public_id, status:NOT_EXECUTED, created_at, usable_until}}`: `key` è mostrata una sola volta, il server ne conserva solo il digest |
| `GET /operations?target_public_id=` | Token non chiusi di QUESTO account su quel bersaglio (non annullati, non presi d'atto, entro la conservazione). Sola lettura, nessun audit. Pagina `{items}` con `status` ∈ `NOT_EXECUTED`, `IN_PROGRESS`, `COMPLETED` (`result_resource_type`, `result_public_id` solo se il bersaglio è ancora visibile; la visibilità del risultato non è ricontrollata qui: è un identificativo opaco senza contenuto clinico e ogni sua lettura passa per la propria autorizzazione), `NOT_RECONCILABLE`, `EXPIRED` |
| `GET /operations/{operation_id}` | Stato di un token proprio (altrui o inesistente: 404). Valori come sopra più `CANCELLED`. Una lettura dalla STESSA sessione di una scrittura in corso attende la fine di quella scrittura |
| `POST /operations/{operation_id}/cancel` | Solo `ISSUED`: diventa `CANCELLED` (definitivo); altrimenti 409 `INVALID_STATE_TRANSITION`. Attende una scrittura in corso sullo stesso token |
| `POST /operations/{operation_id}/acknowledge` | Presa d'atto di un esito chiuso (`COMPLETED`, `NOT_RECONCILABLE`, `EXPIRED`); un token ancora eseguibile: 409 (va annullato). Idempotente |

Uso del token nei sette create: header `Idempotency-Key: op_…`. Il server risolve sempre la chiave nella tabella `operation_tokens` sotto `FOR UPDATE` della riga del chiamante: sconosciuta `OPERATION_UNKNOWN`; annullata `OPERATION_CANCELLED`; scaduta `OPERATION_EXPIRED`; altra operazione, bersaglio o contenuto `IDEMPOTENCY_CONFLICT`; consumata con lo stesso contenuto: replay (`Idempotency-Replayed: true`). Il consumo avviene nella stessa transazione della riga clinica e del suo evento di audit. L'autorizzazione è sempre ricontrollata: il token da solo non dà accesso. Le chiavi client esistenti (prenotazione) restano invariate; dal C06 il Nurse usa un token per ogni parametro registrato (la chiave resta facoltativa lato server).

DTO delle asserzioni (C05.2-final, EXT-C052-01): `clinical_code_public_id`; `history[].target_version` (versione prodotta dall'operazione) e `history[].actor.is_self` (l'autore è il lettore). Servono alla UI per riconciliare un esito incerto confrontando i dati, mai per inferire l'autore dal nome. I lettori del solo avviso (Nurse) restano senza storia e senza nomi.

## C06.1 — Nurse: creazione delle dichiarazioni, audit dei rifiuti, avvio dell'accesso

- **PD-10 (decisione utente 2026-12-12).**
  - `POST /encounters/{id}/allergies|problems|medications` sono riservati al ruolo attivo DOCTOR, in attesa di una politica clinica esplicitamente validata.
  - Un NURSE riceve 403 `FORBIDDEN` con o senza `Idempotency-Key`, con chiave legacy o con token operativo. La risposta arriva dopo la sola validazione dello schema della richiesta (un corpo malformato riceve 422, che non dipende dall'accesso) e prima di qualsiasi risoluzione di chiave, token o accesso: stessa risposta per un accesso esistente, estraneo o inesistente.
  - Un token `clinical.observation.create` inviato per errore resta `ISSUED` ed è ancora utilizzabile per la rilevazione.
  - Il Nurse conserva `observation.create` per i parametri: nessuna modifica RBAC, nessuna registrazione precedente invalidata.
- **BQ-08 (audit-policy.md:38).** Una scrittura clinica del NURSE rifiutata per autorizzazione produce un `ACCESS_DENIED`/`DENIED`:
  - riguarda creazione, correzione e annullamento di rilevazione e la creazione di dichiarazioni;
  - è scritto in una transazione separata dopo il rollback della scrittura;
  - c'è un evento per richiesta;
  - contiene solo `permission_code` (`clinical.observation.create`, `clinical.observation.correct`, `clinical.observation.enter_in_error`, `clinical.assertion.create`) e `reason_code=OUT_OF_SCOPE` per il 404 mascherato (assente per il 403 di ruolo);
  - il bersaglio è l'identificativo richiesto, accesso o rilevazione;
  - nessun valore o corpo clinico.
  - Non sono rifiuti autorizzativi, quindi nessun evento: errori di validazione (codice ignoto, 422), stato (409), versione (412), conflitti operativi (`OPERATION_PENDING`, `IDEMPOTENCY_CONFLICT`) e sessione assente o scaduta (401).
  - Il rifiuto di ruolo sulla rilevazione di un altro autore (403) viene valutato prima dei controlli di versione e stato (revisione C061-SEC-02). Un If-Match superato o una rilevazione già annullata non nascondono quindi il rifiuto, che resta registrato.
  - Restano esclusi per scelta documentata (revisione C061-SEC-03), quindi nessun evento:
    - il replay di una chiave o di un token già consumato rifiutato dalla ri-autorizzazione del replay (404 mascherato);
    - `OPERATION_UNKNOWN`, `OPERATION_EXPIRED`, `OPERATION_CANCELLED`, risolti prima dell'autorizzazione e limitati all'utente che possiede il token.
  - I rifiuti del Doctor, quelli di una valutazione (`assess`) e dell'avvio dell'accesso sono registrati da C09 (`audit-policy.md`, C09).
- **PD-06.** `POST /encounters/{id}/start` da parte di un NURSE richiede l'assegnazione ACTIVE (qualsiasi `task_scope`) e la relazione di cura valida del medico responsabile con professionista attivo (C06-AUTH-01, PD-02a).
  - La verifica avviene nella stessa transazione, con l'ordine di lock delle scritture Nurse: accesso, relazioni FOR SHARE, professionista FOR SHARE.
  - Una revoca o disattivazione concorrente attende l'avvio oppure lo vede (404 mascherato).
  - Dopo i lock la visibilità completa viene ricontrollata con una nuova istruzione: assegnazione ACTIVE, relazione, stato e sede (revisione C061-SEC-01). Anche la fine dell'assegnazione in corso (`end_participation`) vince sull'avvio in attesa.
  - Nessuna nuova autorizzazione.

## C07 — Health Manager: perimetro di sede e allineamenti

- **Perimetro di sede delle scritture amministrative** (`permission-matrix.md:108`). Un principal limitato a una sede (assegnazione con `location_id`) riceve `403 FORBIDDEN`, con `ACCESS_DENIED` (`reason_code=OUT_OF_SCOPE`), quando:
  - `POST /api/v2/admin/closure-days` omette `location_public_id` (la chiusura varrebbe per l'intera organizzazione);
  - `POST /api/v2/admin/schedule-blocks` omette `room_public_id` oppure indica `practitioner_public_id`: occupazione e calcolo degli slot legano il blocco al professionista senza sede, quindi varrebbe in ogni sede anche con una stanza della propria sede (RV02-01); un principal limitato a una sede blocca soltanto stanze della propria sede (come già fa l'interfaccia «Blocco di una stanza»). Un blocco senza professionista né stanza resta `409 INVALID_STATE_TRANSITION` per ogni principal;
  - `POST /api/v2/admin/practitioner-roles` o `/practitioner-services` omette la sede o indica un'altra sede (per `/practitioner-services` il caso «altra sede» passa da `201` a `403`: prima non esisteva alcun controllo di sede).
  Un principal dell'intera organizzazione mantiene il comportamento precedente. Per `closure-days` e `schedule-blocks` una sede o stanza di un'altra sede indicata esplicitamente resta `404`; da C09 il rifiuto è registrato come `ACCESS_DENIED` (sezione C09 sotto).
- **Transizioni dell'Encounter** (`/encounters/{id}/start|complete|entered-in-error`): permesso richiesto soltanto `encounter.manage`. Il Health Manager riceve `403` dal controllo del permesso, con `ACCESS_DENIED` (`permission-matrix.md:61`), per qualsiasi identificativo e anche senza If-Match (prima: 404/409 mascherati per start e complete, 428 senza If-Match).
- **`POST /care-relationships/longitudinal`**: intervallo vuoto, invertito o superiore a 365 giorni → `422 VALIDATION_ERROR` (prima `409 INVALID_STATE_TRANSITION`); il limite di 365 giorni è quello di `care-relationship-policy.md:41` (365 giorni esatti sono accettati). La validazione del corpo precede il controllo del permesso, come per ogni altro campo.
- **F41 (difetto preesistente, corretto).** Un errore di dominio con codice `VALIDATION_ERROR` sollevato dal servizio (per esempio il catalogo clinico) produceva `500` per un messaggio pubblico mancante; ora risponde `422 VALIDATION_ERROR`. Un test verifica che ogni codice di errore di dominio abbia un messaggio pubblico.

### C07 Resume — decisioni DEC-C07-01…17

- **DEC-C07-01: perimetro di sede.** Un principal limitato a una sede riceve `403 FORBIDDEN`, con `ACCESS_DENIED` (`reason_code=OUT_OF_SCOPE`, transazione separata, prima della transazione di business), per le operazioni con effetti fuori dalla sua sede:
  - `POST /admin/locations`, `/admin/services`, `/admin/practitioners`, `/admin/credentials`, `/admin/clinical-codes`;
  - `PATCH /admin/services/{id}/status`;
  - `POST /admin/lifecycle/{organizations|services|staff|practitioners}/{id}/{action}`, e da C08.1 `locations`;
  - `POST /privacy/notices/{id}/publish`;
  - `POST /admin/documents/{id}/archive|restore`.
  `POST /admin/specialties` e il lifecycle `specialties` sono rifiutati a ogni Health Manager (catalogo globale, rinviato al C08). Restano invariate: creazione di staff e account staff nella propria sede, stanze della propria sede, ruoli e prestazioni del professionista nella propria sede. Un principal dell'intera organizzazione mantiene il comportamento precedente.
- **DEC-C07-02: inviti.** `POST /admin/staff-accounts` da parte di un principal senza `identity.user.manage` accetta soltanto i ruoli `RECEPTION`, `DOCTOR` e `NURSE`. `HEALTH_MANAGER` e `AUDITOR` restano al percorso SysAdmin (`identity.user.manage`). Un altro ruolo dà `403` con `ACCESS_DENIED` (`permission_code=identity.user.manage`).
- **DEC-C07-03/14/15: `POST /care-relationships/longitudinal`.**
  - `reason_code` deve appartenere alla lista chiusa `CONTINUITY_OF_CARE`, `REFERRAL`, `COVERAGE`, `ADMINISTRATIVE_CORRECTION`, altrimenti `422`. I motivi di revoca restano separati.
  - `valid_until` deve essere futura (`422`).
  - Il paziente deve essere `ACTIVE`, altrimenti `404` mascherato.
  - Professionista e StaffMember devono essere `ACTIVE`, con un'assegnazione DOCTOR corrente, altrimenti `409 INVALID_STATE_TRANSITION`.
  - Dopo un lock transazionale per organizzazione, paziente e professionista, una relazione manuale LONGITUDINAL `ACTIVE` sovrapposta nello stesso perimetro dà `409 CARE_RELATIONSHIP_CONFLICT`.
  - Nessuna tolleranza di retrodatazione è stata aggiunta. Il contratto temporale di `valid_from` (`activation` `NOW`/`SCHEDULED`) è definito nella sezione «C07 — chiusura tecnica definitiva».
  - Dal frontend la creazione non è più offerta (DEC-C07-04, nessun identificativo paziente digitato a mano). Revoca e consultazione restano.
- **DEC-C07-16: `POST /privacy/notices/{id}/publish`.**
  - Il corpo richiede `expected_current_public_id` (UUID o `null`, campo obbligatorio, campi extra rifiutati).
  - Sotto lock per organizzazione la versione in vigore deve coincidere con quella attesa, altrimenti `409 PRIVACY_NOTICE_CURRENT_CHANGED`. Vale anche quando la violazione è rilevata dal vincolo unico. Il gestore globale `IntegrityError` → `RESOURCE_CONFLICT` non è stato modificato.
  - L'interfaccia chiede `GET /privacy/notices/current` prima di aprire la conferma e invia l'identificativo ricevuto; se la lettura fallisce non apre la conferma.
- **DEC-C07-12: `POST /admin/documents/{id}/archive`.** Un documento `CLINICAL`, o con un collegamento attivo a un Encounter o a una versione di referto, dà `409 INVALID_STATE_TRANSITION`. I documenti amministrativi seguono il perimetro dell'organizzazione.
- **DEC-C07-17: aggregati, soli conteggi, ruolo con il permesso indicato, perimetro organizzazione/sede.**
  - `GET /governance/appointment-counts?local_date=YYYY-MM-DD` richiede `appointment.manage` e restituisce `{"data":{"local_date","counts":{BOOKED,CHECKED_IN,FULFILLED,CANCELLED,NO_SHOW},"total"}}`: giorno civile nel fuso orario dell’organizzazione (`organization_timezone`, Europe/Rome nella configurazione QA).
  - `GET /governance/care-relationship-counts` richiede `care_relationship.manage` e restituisce `{"data":{"horizon_days":30,"longitudinal_expiring"}}`: relazioni LONGITUDINAL `ACTIVE` che terminano entro 30 giorni secondo l'orologio del server, senza conseguenze automatiche (INT-04).
  - Nessun identificativo di paziente. `401`, `403`; `422` per una data non valida.
- **DEC-C07-11.** La Reception conserva annullamento e spostamento (`appointment.manage`). La ricerca (`GET /appointments`) richiede `appointment.create` o `appointment.manage`. La consultazione clinica resta fuori dal perimetro di Reception e Health Manager.
- **INT-05.** La validazione del corpo (`422`) precede i controlli di permesso e di perimetro, come per ogni endpoint FastAPI del progetto.
- **DEC-C07-05: disattivazione delle regole di disponibilità** (`kind` = `template` | `exception` | `closure` | `block`, permesso `organization.manage`).
  - `GET /governance/availability-rules/{kind}/{id}/impact` restituisce `{"data":{"kind","public_id","status","version","conflicts"}}` con `ETag "availability-{kind}:{id}:{version}"` e `Cache-Control: no-store`. `conflicts` conta gli appuntamenti futuri `BOOKED`/`CHECKED_IN` coperti dalla regola e non coperti senza di essa (soltanto per template ed eccezioni ADD; chiusure, blocchi ed eccezioni REMOVE liberano tempo e valgono 0). Nessun identificativo di paziente.
  - `POST /governance/availability-rules/{kind}/{id}/deactivate` richiede `If-Match` (assente `428`, superato `412`) e il corpo `{"reason_code","expected_conflicts"}` (campi extra rifiutati). `reason_code` appartiene alla lista chiusa `SCHEDULE_CHANGED`, `RESOURCE_UNAVAILABLE`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION` (`422`).
  - Sotto i lock esclusivi di scheduling (gli stessi che la prenotazione prende in condivisione) il conteggio è ricalcolato: se differisce da `expected_conflicts` la risposta è `409 AVAILABILITY_RULE_CONFLICTS_CHANGED` e nulla cambia; una regola non più attiva dà `409 INVALID_STATE_TRANSITION`.
  - Esito senza migrazione: template ed eccezioni → `INACTIVE`, chiusure → `REVOKED`, blocchi → `CANCELLED` (l'occupazione del blocco si libera). Nessun appuntamento viene annullato o spostato. Lo storico è la sequenza degli eventi di audit.
  - Perimetro: un principal di sede non disattiva le regole a livello di organizzazione (`403` + `ACCESS_DENIED`); le regole di altre sedi sono `404`.
  - **RV03-05:** `POST` di un template che si sovrappone a un template `ACTIVE` dello stesso professionista e della stessa sede (stesso giorno, orari e periodi intersecanti, stessa prestazione o almeno uno dei due senza prestazione) dà `409 AVAILABILITY_RULE_OVERLAP`. Un template disattivato non blocca.
- **DEC-C07-06: `GET /admin/lifecycle/{practitioners|staff}/{id}/impact`** (permesso `staff.manage`, soltanto principal dell'intera organizzazione: un principal di sede riceve `403` + `ACCESS_DENIED`; risorsa sconosciuta o di altra organizzazione `404`).
  - Restituisce `{"data":{"resource_type","public_id","status","version","counts":{"future_appointments","open_encounters","active_care_relationships","nurse_assignments","own_participations"}}}` con l'`ETag` atteso dalla transizione (`"practitioner:{id}:{version}"` o `"staff:{id}:{version}"`). Soli conteggi, nessun nome né identificativo di paziente; l'anteprima non scrive nulla.
  - La transizione `POST /admin/lifecycle/.../inactivate` (dal R01 con i conteggi confermati, vedi sotto) non modifica appuntamenti, visite, relazioni di cura o assegnazioni (nessuna riassegnazione automatica, DEC-C07-07).
- **DEC-C07-10: filtro di sede reale per gli aggregati.** `GET /governance/appointment-counts` e `GET /governance/care-relationship-counts` accettano `location_public_id` (UUID, facoltativo). Il filtro può soltanto restringere: per un principal dell'organizzazione limita il conteggio a quella sede; per un principal di sede la propria sede equivale all'assenza di filtro e ogni altra sede dà `404`; una sede sconosciuta o di un'altra organizzazione dà `404`. Per le relazioni vale la stessa regola di sede di `relationship_scope`. Sottoinsiemi arbitrari di sedi: C08.

### C07 — chiusura tecnica definitiva (2026-12-14)

- **F42: operazioni del Nurse derivate dall'assegnazione.** Lettura e scrittura del Nurse tramite un'assegnazione richiedono, oltre alle condizioni PD-02a, che il professionista responsabile dell'Encounter sia `ACTIVE` e che il suo StaffMember sia `ACTIVE`. Altrimenti `404` mascherato (nessuna differenza con una risorsa inesistente). Vale anche per i token di operazione già emessi (ADR-049): una scrittura con un token emesso prima della disattivazione è rifiutata. Ordine dei lock nella scrittura: Encounter `FOR UPDATE` → relazioni `FOR SHARE` → Practitioner `FOR SHARE` → StaffMember `FOR SHARE`. Nessuna cancellazione o riassegnazione automatica; la riattivazione dello StaffMember ripristina l'accesso solo se tutte le altre condizioni PD-02a valgono ancora.
- **`POST /care-relationships/longitudinal`: decorrenza esplicita (modifica incompatibile del corpo).**
  - Campo obbligatorio `activation` ∈ {`NOW`, `SCHEDULED`}.
  - `NOW`: `valid_from` deve essere assente; l'inizio è l'istante del server preso dopo il lock transazionale (l'orologio del client non conta).
  - `SCHEDULED`: `valid_from` obbligatorio, con fuso orario esplicito (un datetime senza offset dà `422`), strettamente futuro rispetto all'orologio del server, ricontrollato dopo l'attesa del lock. Un inizio passato non viene mai convertito in `NOW`: `422 VALIDATION_ERROR`.
  - `valid_until` obbligatorio, futuro e successivo all'inizio; durata massima 365 giorni esatti (durata assoluta, anche attraverso il cambio dell'ora legale). Intervallo semiaperto `[valid_from, valid_until)`.
  - Persistenza in UTC; nessuna migrazione, nessuna riga storica modificata. Errori: `422 VALIDATION_ERROR` (incoerenza tra `activation` e `valid_from`, inizio non futuro, intervallo non valido).
- **`POST /care-relationships/{id}/revoke`: motivo da lista chiusa.** Corpo `{"reason_code"}` (campi extra rifiutati) con `reason_code` ∈ {`END_OF_CARE`, `PATIENT_REQUEST`, `PRACTITIONER_UNAVAILABLE`, `CREATED_IN_ERROR`, `DUPLICATE_RELATIONSHIP`, `ADMINISTRATIVE_CORRECTION`}; altrimenti `422 VALIDATION_ERROR` (controllo ripetuto nel servizio: `422 REASON_NOT_ALLOWED`). Si applica solo alla revoca manuale delle relazioni LONGITUDINAL; le revoche automatiche mantengono i propri codici interni. I motivi già registrati restano leggibili e invariati.
- **I7: `POST /admin/lifecycle/practitioners/{id}/inactivate`.** `reason_code` ∈ {`LEFT_ORGANIZATION`, `TEMPORARY_SUSPENSION`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION`}, altrimenti `422 REASON_NOT_ALLOWED`. Il controllo avviene dopo quello di perimetro (un principal di sede riceve prima `403`). Le transizioni delle altre risorse mantengono il contratto precedente. Attivazione e ripristino: superato da C08 (liste chiuse Q02).
- **EXT-C07-05: aggregati della Panoramica.**
  - `GET /governance/credential-counts` richiede `staff.read` e restituisce `{"data":{"local_date","horizon_days":30,"counts":{"expired","expiring","not_in_force","unverified","without"},"total"}}` sui professionisti dell'organizzazione. «In vigore» è la stessa regola della prenotazione (`credential_is_bookable`: stato `VALID`, verificata, giorno civile compreso tra inizio e fine); le categorie sono quelle già mostrate, verificate contro una tabella di casi condivisa con il frontend. Nessun nome, codice o numero di credenziale.
  - `GET /governance/structure-counts` richiede `organization.read` e restituisce una chiave per ogni elenco che il principal può già leggere: `locations` e `rooms` (`organization.read`, limitati alla sede per un principal di sede), `services` (`catalog.manage`), `practitioners` (`staff.read`).
- **EXT-C07-08:** `GET /governance/care-relationship-counts` conta solo relazioni già iniziate (`valid_from` ≤ adesso).

## R01 — Integrità di governance e perimetro di sede

Nessuna migrazione, nessun nuovo grant, nessun nuovo tipo di evento di audit.

- **Transizioni di `practitioners` e `staff` (REV-F2).** Il percorso è `ACTIVE → INACTIVE → ARCHIVED`. `archive` da `ACTIVE` è rifiutato con `409 INVALID_STATE_TRANSITION`; `restore` porta a `INACTIVE` e serve poi un `activate` esplicito. Le altre risorse mantengono le proprie transizioni.
- **Motivi.**
  - Disattivazione di un Practitioner, e di uno StaffMember collegato a un Practitioner: `LEFT_ORGANIZATION`, `TEMPORARY_SUSPENSION`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION`.
  - Archiviazione di un Practitioner o di uno StaffMember: `LEFT_ORGANIZATION`, `CREATED_IN_ERROR`, `ADMINISTRATIVE_CORRECTION`.
  - Fuori elenco: `422 REASON_NOT_ALLOWED`. La disattivazione di uno StaffMember senza Practitioner mantiene il contratto `^[A-Z0-9_]+$`, salvo il Nurse (C08, Q08). Attivazione e ripristino: superato da C08 (liste chiuse Q02).
- **`expected_counts` (EXT-C07-06).** Corpo di `inactivate`:

  ```json
  {"reason_code": "TEMPORARY_SUSPENSION",
   "expected_counts": {"future_appointments": 3, "open_encounters": 1, "active_care_relationships": 2,
                       "nurse_assignments": 1, "own_participations": 0}}
  ```

  - I cinque valori sono quelli di `GET …/impact`: tutti obbligatori, interi non negativi, senza altre chiavi; altrimenti `422 VALIDATION_ERROR`.
  - Sono obbligatori per un Practitioner e per uno StaffMember collegato a un Practitioner; facoltativi, ma verificati se presenti, per uno StaffMember non collegato (da C08 obbligatori anche per un Nurse, Q08); rifiutati con `422 VALIDATION_ERROR` per ogni altra operazione.
  - Il server ricalcola i conteggi dopo i lock, con l'orologio corrente. Qualsiasi differenza, in aumento o in diminuzione, dà `409 LIFECYCLE_IMPACT_CHANGED` e non modifica nulla. Lo stesso codice vale se il collegamento a un Practitioner compare mentre la disattivazione dello StaffMember attende i lock; se il collegamento esiste già alla richiesta, valgono subito motivi e conteggi dello StaffMember collegato. Anche il solo passare del tempo può cambiare un conteggio (fine di una visita o di una relazione).
  - `If-Match` resta obbligatorio. I conteggi non entrano nei log né nell'audit.
  - **Limiti accettati:** due insiemi diversi di attività con gli stessi cinque conteggi non sono distinguibili; le scritture che soltanto riducono un conteggio (annullamento, chiusura, revoca) non sono serializzate con il lifecycle e possono essere confermate subito dopo il ricalcolo.
  - Non esiste alcun parametro che forzi o ignori il controllo.
- **Ordine dei rifiuti:** `403` permesso, `428` `If-Match` assente, `403` perimetro, `422` motivo o conteggi, `404`, `412` versione, `409` stato, `409 LIFECYCLE_IMPACT_CHANGED`. Solo per la disattivazione di uno StaffMember collegato a un Practitioner motivo e conteggi sono verificati dopo il `404`, perché il collegamento è un dato della risorsa; i motivi di archiviazione sono verificati prima per qualsiasi identificativo. Se il collegamento compare durante l'attesa dei lock, il `409 LIFECYCLE_IMPACT_CHANGED` segue il `412`. `403`, `404` e `422` non acquisiscono lock. Un `If-Match` malformato o di un'altra risorsa è `412` prima di questi controlli. La validazione di forma del corpo precede tutto (INT-05).
- **`POST /care-relationships/longitudinal` (R02-2).** Paziente, professionista, StaffMember, sede e assegnazione DOCTOR sono riverificati nella transazione dopo i lock condivisi con il lifecycle. Se la disattivazione è confermata per prima, la creazione è rifiutata (`409 INVALID_STATE_TRANSITION`, o `404` per paziente o sede); se la creazione è confermata per prima, la disattivazione la trova nei conteggi. Il contratto HTTP è invariato.
- **`POST /encounters/{id}/participants`.** Practitioner responsabile, il suo StaffMember, lo StaffMember e il ruolo corrente del Nurse sono riverificati sotto lock condivisi e con l'orologio successivo all'attesa; una disattivazione o un cambio di ruolo concorrente dà `404` mascherato, altrimenti la disattivazione conta l'assegnazione. Nessuna regola nuova.
- **Attesa limitata dei lock (Q05, alternativa B). Superato da C08: il limite vale per ogni scrittura autenticata V2, vedi [C08](#c08--perimetro-di-sede-attese-e-comandi-amministrativi).**
  - Vale per `POST /admin/lifecycle/{risorsa}/{id}/{azione}`, `POST /care-relationships/longitudinal`, `POST /encounters/{id}/participants` e `POST /admin/practitioners`. Le altre scritture attendevano senza limite (fino a C08).
  - Il limite è 5 secondi per **ogni** lock advisory o di riga atteso nella transazione, controllo di autorizzazione compreso (`lock_timeout` locale alla transazione: nessuna impostazione globale di PostgreSQL, del ruolo o del pool). Superato il limite: rollback, poi `409 LOCK_WAIT_TIMEOUT`; nessuna riga, nessun evento di successo, nessun reinvio automatico. La stessa richiesta, ripetuta esplicitamente dopo il rilascio, segue tutti i controlli.
  - Non è un limite della richiesta: attese su più lock si sommano e possono superare i 15 secondi dopo i quali il client interrompe la lettura. In quel caso il client mostra un esito non confermato, come per ogni risposta persa. La lettura della sessione, in una transazione precedente, non aveva il limite (da C08 lo ha).
  - Operation token (ADR-049): dopo `LOCK_WAIT_TIMEOUT` il token resta `NOT_EXECUTED` e riutilizzabile. Se l'attesa riguarda il token o la chiave di idempotenza, chi li tiene può essere la stessa operazione in corso: la risposta è `409 IDEMPOTENCY_REQUEST_IN_PROGRESS`, esito incerto da riconciliare.
- **`GET /governance/practitioners` per l'Health Manager di sede (F24).** Da C09.1 (decisione C09-Q02) vale anche per l'Auditor di sede, con la stessa proiezione minima. L'Auditor di organizzazione mantiene la lettura precedente (con in più `valid_from` in `roles[]` e `services[]`), esclusi gli archiviati dall'elenco ordinario; i numeri di iscrizione e di credenziale che riceve restano una decisione aperta (registro C09.1). F24 riduce i dati letti: non è un confine di autorizzazione per le scritture.
  - Contiene i professionisti con almeno un legame vivo, in vigore o futuro, con la sede: `PractitionerRole` della sede o dell'intera organizzazione, `PractitionerService` della sede, template di disponibilità non concluso, eccezione `ADD` non passata, assegnazione DOCTOR della sede o dell'intera organizzazione. Legami scaduti, revocati o storici e relazioni di cura non danno appartenenza.
  - Campi: `public_id`, `display_name`, `employee_code`, `status`, `staff_status`, `credentials[] {status, verified, valid_until}`, `roles[]` e `services[]` vivi della sede o senza sede (con `valid_from`, anche futuro), `membership` (`CURRENT` | `FUTURE`), `membership_from` (primo giorno, solo se `FUTURE`), `also_at_other_sites` (booleano: legame in vigore con un'altra sede, senza indicarla). Nessun numero di iscrizione o di credenziale, nessun ente, nessun identificativo dello staff.
  - Un principal dell'intera organizzazione mantiene la proiezione completa, con in più `valid_from` in `roles[]` e `services[]`.
  - Gli archiviati (Practitioner o StaffMember) sono esclusi; `archived=true` elenca soltanto loro, nello stesso perimetro.
  - `total`, paginazione, `credential-counts` e la chiave `practitioners` di `structure-counts` usano lo stesso perimetro; un professionista con più legami conta una volta.

## C08 — Perimetro di sede, attese e comandi amministrativi

Nessuna migrazione, nessun nuovo permesso. I percorsi esistenti restano invariati salvo quanto segue.

- **Elenchi per l'Health Manager di sede (Q04).** `GET /staff` e `GET /practitioners` restituiscono solo le persone pertinenti alla sede. Il filtro precede totale e paginazione. Una persona è pertinente se:
  - è un professionista con un legame vivo, secondo la regola di `GET /governance/practitioners`;
  - oppure, solo per lo staff, il suo account ha un'assegnazione di ruolo in vigore nella sede o nell'intera organizzazione.

  L'Health Manager di organizzazione, l'Auditor e la Reception mantengono la lettura precedente.

  `GET /staff?archived=true` elenca soltanto le persone archiviate, nello stesso perimetro (per l'Health Manager di sede: i professionisti archiviati ancora legati alla sede). Senza parametro gli archiviati restano esclusi.

  Le regole di disponibilità e le relazioni di cura della sede sono lo storico della sede: continuano a nominare anche chi non vi lavora più.
- **Primo legame tra professionista e sede (Q03).** `POST /admin/practitioner-roles`, `/admin/practitioner-services`, `/admin/availability-templates` e `/admin/availability-exceptions` rispondono `404 RESOURCE_NOT_FOUND` all'Health Manager di sede se il professionista non è già pertinente. La risposta è la stessa di un identificativo inesistente e il rifiuto è registrato come `ACCESS_DENIED` con `OUT_OF_SCOPE`. Il controllo è ripetuto sotto il lock del professionista: se l'ultimo legame termina durante l'attesa, la scrittura è rifiutata.
- **Stesso 404 (BL-04).** `POST /admin/practitioners` con uno StaffMember di un'altra organizzazione, e `POST /care-relationships/longitudinal` dell'Health Manager di sede con un professionista non pertinente, non distinguono più la risorsa da una inesistente. Un professionista della sede non idoneo resta `409 INVALID_STATE_TRANSITION`.
- **Attesa limitata dei lock (Q05).**
  - Il limite di 5 secondi per ogni lock vale per tutte le scritture autenticate V2, compreso il controllo della sessione che le precede. Sono escluse: accesso, uscita, registrazione e verifica del secondo fattore, recupero password, attivazione degli inviti e throttling; letture; worker outbox; strumenti offline.
  - Dopo la prima scrittura confermata della richiesta il limite non è più applicato: un'eventuale attesa successiva (ad esempio la rilettura del dettaglio di una prenotazione) dura quanto il lock.
  - `409 LOCK_WAIT_TIMEOUT` è restituito soltanto se la transazione è stata annullata e la richiesta non aveva già confermato altre scritture. Nessun reinvio automatico.
  - Il limite non riguarda la durata complessiva: più attese si sommano. Non sono introdotti un limite per istruzione o per richiesta né impostazioni globali di PostgreSQL.
  - `409 IDEMPOTENCY_REQUEST_IN_PROGRESS` resta la risposta quando l'attesa riguarda la stessa chiave.
- **Motivi del ripristino e della riattivazione (Q02)** di Practitioner e StaffMember, altrimenti `422 REASON_NOT_ALLOWED`:
  - `restore`: `ARCHIVED_IN_ERROR`, `RETURN_TO_ORGANIZATION`, `ADMINISTRATIVE_CORRECTION`. Porta sempre a `INACTIVE`.
  - `activate`: `RETURN_TO_SERVICE`, `SUSPENSION_ENDED`, `ADMINISTRATIVE_CORRECTION`. È un passo separato.
- **Disattivazione di un Nurse (Q08).** Per uno StaffMember il cui account ha il ruolo corrente NURSE, o con un'attività infermieristica ancora attiva, motivo in elenco e cinque conteggi sono obbligatori, come per lo StaffMember collegato a un professionista. Per l'altro personale restano facoltativi. Valgono gli stessi limiti accettati dei conteggi.
- **Account (SysAdmin).**
  - `GET /admin/users/{id}` aggiunge, per chi ha `identity.user.manage`, `invitation: {status, expires_at} | null`: l'ultimo invito dello staff, senza segreto né autore.
  - I corpi dei comandi che ne hanno uno sono chiusi (campi sconosciuti: 422). Il motivo del cambio di stato è un codice `^[A-Z][A-Z0-9_]*$`. Lo stesso formato vale per `POST /patients/{id}/portal-invitations` e `/portal-link/revoke`: un testo libero è `422 VALIDATION_ERROR`.
  - La disabilitazione revoca gli inviti aperti. I rifiuti su sé stessi o fuori perimetro sono registrati come `ACCESS_DENIED`.
- **Emissione dei token operativi (OT-01).** Con `OPERATION_TOKENS_MAX_OPEN` o `OPERATION_TOKENS_MAX_PER_HOUR` configurati, `POST /operations` può rispondere `429 RATE_LIMITED`. Senza configurazione non c'è limite. Nello stack QA le soglie sono 50 token ancora utilizzabili e 300 emissioni nell'ultima ora (C08.1); quelle di produzione sono una decisione aperta. Il limite non riguarda esecuzione, ripetizione, stato, conferma e annullamento.

## C08.1 — Chiusura tecnica

Nessuna migrazione, nessun nuovo permesso, nessuna nuova rotta.

- **Ciclo di vita delle sedi (C08-Q10).** `POST /admin/lifecycle/locations/{id}/{azione}` spetta all'Health Manager di organizzazione, per ogni azione. L'Health Manager di sede riceve `403 FORBIDDEN` anche sulla propria sede; il rifiuto è registrato come `ACCESS_DENIED` (`reason_code=OUT_OF_SCOPE`). Come per ogni comando del ciclo di vita, un `If-Match` assente o malformato è rifiutato prima (`428`, `412`), senza registrazione e senza dire se la risorsa esiste. Le stanze della propria sede restano sue.
- **Profilo del paziente (C08-Q12).** Due `PATCH` simultanei del proprio profilo con lo stesso `If-Match`: uno riesce, l'altro riceve `412 PRECONDITION_FAILED` e non scrive nulla. Prima uno dei due poteva ricevere `500`. Un salvataggio contemporaneo alla revoca del portale o al nuovo collegamento è ordinato con essi: o precede ed è valido, o è rifiutato. La revoca di un invito appena attivato risponde `409 INVALID_STATE_TRANSITION`.
- **Cambi di ruolo durante una scrittura (EXT-C08-01).** Le scritture dell’Health Manager di sede su un professionista già pertinente (incarichi, prestazioni, regole ed eccezioni di disponibilità), la disattivazione del personale e l'assegnazione di un Nurse trattengono l'account della persona (`users`, poi `user_roles`) per tutta la transazione: un'altra riassegnazione attende. Vale lo stesso limite di 5 secondi per lock.

## C09 — risposte cambiate dalla regola unica dei rifiuti

Un identificativo estraneo e uno inesistente ricevono la stessa risposta e lo stesso `ACCESS_DENIED` (`audit-policy.md`, C09). Rispetto a C08.1 cambiano:

| Chi | Richiesta | Prima | Da C09 |
|---|---|---|---|
| Health Manager di organizzazione | organizzazione di un'altra organizzazione in `POST /admin/locations`, `/admin/services`, `/admin/clinical-codes`, `/admin/staff`; `PATCH /admin/services/{id}/status` su una prestazione estranea | 403 | 404 |
| Health Manager di organizzazione | sede di un'altra organizzazione in `POST /admin/rooms` | 403 | 404 |
| Health Manager di sede | organizzazione estranea in `POST /admin/staff` | 403 | 404 |
| Health Manager di sede | sede inesistente, estranea o di un'altra sede in `POST /admin/rooms`, `/admin/staff`, `/admin/practitioner-roles`, `/admin/practitioner-services` | 404 | 403 |
| Health Manager | `POST /admin/clinical-codes` per la propria organizzazione non `ACTIVE` | 201 | 404 (come `POST /admin/services`) |
| Reception | `POST /patients` con l'organizzazione di un'altra struttura | 403 senza evento | 403 con `ACCESS_DENIED` |
| Health Manager di sede | stanza di un'altra sede in `POST /admin/closure-days` | 404 senza evento | 404 con `ACCESS_DENIED` |
| Auditor o altro ruolo con `identity.user.read` | `GET /admin/users?q=` o `?role_code=` senza `identity.user.manage` | 403 senza evento | 403 con `ACCESS_DENIED` |

`GET /api/v2/audit-events`: ogni pagina si ferma all'istante `as_of` dichiarato (prima la sola pagina 1 non era limitata).

## C09.1 — risposte cambiate (decisioni C09-Q07, C09-Q08, C09-Q09)

| Chi | Richiesta | Prima | Da C09.1 |
|---|---|---|---|
| Nurse | `POST /encounters/{id}/complete` su un accesso visibile in corso | 409 `INVALID_STATE_TRANSITION` senza evento | 403 `FORBIDDEN` con un `ACCESS_DENIED` (`encounter.manage`, nessun `reason_code`) |
| Doctor responsabile | `POST /encounters/{id}/participants` su un accesso concluso | 403 `FORBIDDEN` senza evento | 409 `INVALID_STATE_TRANSITION` senza evento |
| Health Manager | `POST /admin/staff` con `user_public_id` di un account di un'altra organizzazione | 409 `INVALID_STATE_TRANSITION` | 404 con `ACCESS_DENIED` (target `User`, `staff.manage`, `OUT_OF_SCOPE`), uguale a un account inesistente |
| Health Manager | `POST /admin/staff` con `user_public_id` inesistente | 404 senza evento | 404 con `ACCESS_DENIED` (stesso evento dell'account estraneo: le due risposte non si distinguono) |
| Reception, Health Manager, Patient | `GET /appointments/{id}`, `POST /appointments/{id}/reschedule`, `/cancel`, `/no-show`, `/administrative-closure` su un appuntamento di un'altra sede, di un'altra organizzazione o di un altro paziente, oppure su un identificativo inesistente | 404 senza evento | 404 con `ACCESS_DENIED` (target `Appointment` con l'identificativo richiesto, `OUT_OF_SCOPE`); ogni richiesta, anche ripetuta, registra un evento (volume: decisione C09-Q06 aperta) |
| Reception | `POST /appointments/{id}/check-in`, `/check-in-rectification` fuori perimetro o su un identificativo inesistente | 404 senza evento | 404 con `ACCESS_DENIED` (`appointment.check_in`, `OUT_OF_SCOPE`) |

- `permission_code` degli appuntamenti è il grant usato: `appointment.create` per il Patient; per il personale `appointment.manage` (lettura, spostamento, annullamento, chiusura amministrativa) o `appointment.check_in` (assenza, check-in, rettifica).
- Un account della propria organizzazione con un ruolo diverso da quello richiesto resta 409 `INVALID_STATE_TRANSITION`, senza evento: è uno stato.
- Fuori ambito: la prenotazione `POST /appointments` per un paziente estraneo o di un altro account resta com'è (403/404 senza evento); il bersaglio è il paziente, non un appuntamento.
